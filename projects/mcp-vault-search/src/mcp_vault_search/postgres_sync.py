"""Synchronize one explicitly selected vault into a dedicated PostgreSQL database."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import psycopg

from .semantic import (
    MODEL_NAME, MODEL_REVISION, Embedder, _compute_content_hash, content_chunks, encode_chunks,
)
from .vault import _note_path, markdown_files, vault_root


def sync_vault(
    connection: psycopg.Connection, root: Path, embedder: Embedder, *, allow_empty: bool = False,
) -> dict[str, int]:
    """Commit an entire import together. An unreadable note or bad vector rolls it back."""
    root = vault_root(root)
    written = 0
    unchanged = 0
    with connection.transaction(), connection.cursor() as cursor:
        # Serialize importers before reading their input. Readers can still use the last commit.
        cursor.execute("LOCK TABLE vault_notes IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute("SELECT path, content_sha256, model_name, model_revision FROM vault_notes")
        previous = {path: (digest, model, revision) for path, digest, model, revision in cursor}
        files = list(markdown_files(root, strict=True))
        if not files and previous and not allow_empty:
            raise ValueError("El vault está vacío. Para retirar todas las notas, usa --allow-empty.")
        for path in files:
            relative = path.relative_to(root).as_posix()
            content = _note_path(root, relative).read_bytes().decode("utf-8")
            fingerprint = (_compute_content_hash(content), MODEL_NAME, MODEL_REVISION)
            old = previous.pop(relative, None)
            if old == fingerprint:
                unchanged += 1
                continue

            slices = content_chunks(
                content, tokenizer=getattr(embedder, "tokenizer", None),
                max_seq_length=getattr(embedder, "max_seq_length", 128),
            )
            source = [(relative, text, first, last, fingerprint[0]) for text, first, last in slices]
            chunks = encode_chunks(source, embedder)
            if old is not None:
                cursor.execute("DELETE FROM vault_notes WHERE path = %s", (relative,))
            cursor.execute(
                "INSERT INTO vault_notes (path, content, content_sha256, model_name, model_revision) "
                "VALUES (%s, %s, %s, %s, %s)", (relative, content, *fingerprint),
            )
            cursor.executemany(
                "INSERT INTO vault_chunks (path, ordinal, line_start, line_end, content, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s::vector)",
                [(relative, ordinal, c.start_line, c.end_line, c.text, json.dumps(c.vector))
                 for ordinal, c in enumerate(chunks)],
            )
            written += 1

        # Only infer deletions after successfully traversing and reading the entire input.
        cursor.executemany("DELETE FROM vault_notes WHERE path = %s", [(path,) for path in previous])
    return {"written": written, "unchanged": unchanged, "removed": len(previous)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path, help="Carpeta Markdown completa que sustituirá el contenido importado")
    parser.add_argument("--allow-empty", action="store_true", help="Permite retirar el último documento")
    args = parser.parse_args()
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(MODEL_NAME, revision=MODEL_REVISION, device="cpu")
    with psycopg.connect() as connection:
        result = sync_vault(connection, args.vault, model, allow_empty=args.allow_empty)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
