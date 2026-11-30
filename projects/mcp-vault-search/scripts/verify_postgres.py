"""Verify the imported synthetic corpus and exercise synchronization in a rolled-back schema."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import sql
from sentence_transformers import SentenceTransformer

from mcp_vault_search.postgres_sync import sync_vault
from mcp_vault_search.semantic import MODEL_NAME, MODEL_REVISION, build_index, semantic_search
from scripts.verify_docker_mcp import QUERY, TARGET


PROJECT = Path(__file__).resolve().parents[1]
CORPUS = PROJECT / "examples" / "vault"


def verify_corpus(db, model) -> dict:
    notes = db.execute(
        "SELECT path, content, content_sha256, model_name, model_revision FROM vault_notes ORDER BY path"
    ).fetchall()
    originals = {p.name: p.read_bytes() for p in CORPUS.glob("*.md")}
    assert len(notes) == 12 and {row[0] for row in notes} == originals.keys()
    for path, content, digest, name, revision in notes:
        data = originals[path]
        assert (content.encode(), digest, name, revision) == (
            data, hashlib.sha256(data).hexdigest(), MODEL_NAME, MODEL_REVISION,
        ), path

    rows = db.execute(
        "SELECT path, ordinal, line_start, line_end, content, vector_dims(embedding), embedding::text "
        "FROM vault_chunks ORDER BY path, ordinal"
    ).fetchall()
    index = build_index(CORPUS, model)
    assert len(rows) == len(index)
    max_tokens = max(len(model.tokenizer.encode(chunk.text)) for chunk in index)
    assert max_tokens <= model.max_seq_length
    for row, chunk in zip(rows, index, strict=True):
        path, _, first, last, content, dims, vector = row
        assert (path, first, last, content, dims) == (chunk.path, chunk.start_line, chunk.end_line, chunk.text, 384)
        assert max(abs(a - b) for a, b in zip(json.loads(vector), chunk.vector, strict=True)) < 1e-5
    vector = model.encode([QUERY], normalize_embeddings=True)[0].tolist()
    top = db.execute(
        "SELECT path, line_start, line_end, 1 - (embedding <=> %s::vector) AS score "
        "FROM vault_chunks ORDER BY score DESC, path, ordinal LIMIT 5", (json.dumps(vector),),
    ).fetchall()
    expected = semantic_search(index, QUERY, model, CORPUS)
    for (path, first, last, score), hit in zip(top, expected, strict=True):
        assert (path, first, last, round(score, 4)) == (hit["path"], hit["line_start"], hit["line_end"], hit["score"])
    assert top[0][0] == TARGET
    fingerprint = hashlib.sha256(json.dumps([notes, rows], ensure_ascii=False).encode()).hexdigest()
    return {"notes": len(notes), "chunks": len(rows), "dimensions": 384, "rows_sha256": fingerprint,
            "max_chunk_tokens": max_tokens, "top_path": top[0][0],
            "lines": list(top[0][1:3]), "score": round(top[0][3], 4)}


def verify_updates(db, model, root: Path) -> None:
    shutil.copytree(CORPUS, root)
    # All DDL and data changes disappear even if a check fails.
    with db.transaction(force_rollback=True):
        schema = sql.Identifier("verify_" + uuid4().hex)
        db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        db.execute(sql.SQL("SET LOCAL search_path TO {}, public").format(schema))
        db.execute((PROJECT / "sql" / "001_notes.sql").read_text(encoding="utf-8"))
        assert sync_vault(db, root, model) == {"written": 12, "unchanged": 0, "removed": 0}
        assert sync_vault(db, root, model) == {"written": 0, "unchanged": 12, "removed": 0}

        edited = "Nueva versión de la copia\r\n"
        (root / TARGET).write_bytes(edited.encode())
        (root / "mcp.md").unlink()
        (root / "empty.md").touch()
        invalid = root / "zzz-invalid.md"
        invalid.write_bytes(b"\xff")
        try:
            sync_vault(db, root, model)
        except UnicodeDecodeError:
            pass
        else:
            raise AssertionError("Invalid UTF-8 must abort the import")
        assert db.execute("SELECT content FROM vault_notes WHERE path = %s", (TARGET,)).fetchone()[0] != edited
        assert db.execute("SELECT count(*) FROM vault_notes WHERE path = 'mcp.md'").fetchone() == (1,)
        invalid.unlink()
        assert sync_vault(db, root, model) == {"written": 2, "unchanged": 10, "removed": 1}
        assert db.execute("SELECT content FROM vault_notes WHERE path = %s", (TARGET,)).fetchone() == (edited,)
        assert db.execute("SELECT content FROM vault_chunks WHERE path = %s", (TARGET,)).fetchall() == [(edited,)]
        assert db.execute("SELECT path FROM vault_chunks WHERE path IN ('mcp.md', 'empty.md')").fetchall() == []
        assert db.execute("SELECT content FROM vault_notes WHERE path = 'empty.md'").fetchone() == ("",)
        assert db.execute("SELECT path FROM vault_notes WHERE path = 'mcp.md'").fetchall() == []
        empty_root = root.parent / "empty-vault"
        empty_root.mkdir()
        try:
            sync_vault(db, empty_root, model)
        except ValueError as exc:
            assert "--allow-empty" in str(exc)
        else:
            raise AssertionError("An empty mount must not erase the last snapshot implicitly")
        assert sync_vault(db, empty_root, model, allow_empty=True)["removed"] == 12
        assert db.execute("SELECT count(*) FROM vault_chunks").fetchone() == (0,)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-only", action="store_true", help="Only verify previously committed rows")
    args = parser.parse_args()
    model = SentenceTransformer(MODEL_NAME, revision=MODEL_REVISION, device="cpu")
    with psycopg.connect(autocommit=True) as db:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            result = verify_corpus(db, model)
        if not args.corpus_only:
            with TemporaryDirectory() as temp:
                verify_updates(db, model, Path(temp) / "vault")
            result["update_checks"] = [
                "repeat", "edit", "remove", "add_empty_note", "rollback_invalid_utf8", "empty_vault",
            ]
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
