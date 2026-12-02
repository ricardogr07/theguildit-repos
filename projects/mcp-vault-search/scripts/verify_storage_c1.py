"""Compare the published tutorial corpus with the existing CPU index."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path

import psycopg
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

from mcp_vault_search.semantic import MODEL_NAME, MODEL_REVISION, build_index
from mcp_vault_search.storage import PostgresStore, QdrantStore

CORPUS = Path(__file__).resolve().parents[1] / "examples" / "vault"
VECTOR_TOLERANCE = 1e-5


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="vault")
    args = parser.parse_args()

    model = SentenceTransformer(MODEL_NAME, revision=MODEL_REVISION, device="cpu")
    reference = build_index(CORPUS, model)
    originals = {path.name: path.read_bytes() for path in CORPUS.glob("*.md")}

    with (
        psycopg.connect(
            os.environ["GUILDIT_POSTGRES_DSN"], autocommit=True
        ) as connection,
        closing(
            QdrantClient(
                url=os.environ["GUILDIT_QDRANT_URL"],
                api_key=os.environ.get("GUILDIT_QDRANT_API_KEY"),
            )
        ) as client,
    ):
        postgres = PostgresStore(connection)
        qdrant = QdrantStore(
            client,
            os.environ.get("GUILDIT_QDRANT_COLLECTION", "vault_chunks_minilm_v1"),
        )
        with postgres.active_snapshot() as active:
            generation = active[args.source]
            documents = postgres.documents(args.source, generation)
            fragments = postgres.fragments(args.source, generation)
            vectors = qdrant.vectors(args.source, generation)
        postgres_version = connection.execute("SHOW server_version").fetchone()
        qdrant_version = client.info().version

    assert len(documents) == len(originals) == 12
    assert {document.path for document in documents} == set(originals)
    for document in documents:
        original = originals[document.path]
        assert document.content.encode("utf-8") == original, document.path
        assert document.sha256 == hashlib.sha256(original).hexdigest(), document.path

    assert len(fragments) == len(reference) == len(vectors) == 22
    assert {fragment.id for fragment in fragments} == set(vectors)
    max_difference = 0.0
    for fragment, original in zip(
        sorted(fragments, key=lambda fragment: (fragment.path, fragment.ordinal)),
        reference,
        strict=True,
    ):
        assert (
            fragment.path,
            fragment.text,
            fragment.line_start,
            fragment.line_end,
        ) == (
            original.path,
            original.text,
            original.start_line,
            original.end_line,
        ), fragment.path
        saved = vectors[fragment.id]
        assert len(saved) == 384, fragment.id
        difference = max(
            abs(a - b) for a, b in zip(saved, original.vector, strict=True)
        )
        assert difference <= VECTOR_TOLERANCE, (fragment.id, difference)
        max_difference = max(max_difference, difference)

    max_tokens = max(len(model.tokenizer.encode(chunk.text)) for chunk in reference)
    assert max_tokens <= model.max_seq_length
    print(
        json.dumps(
            {
                "source": args.source,
                "generation": generation,
                "postgres_version": postgres_version[0] if postgres_version else None,
                "qdrant_version": qdrant_version,
                "model": MODEL_NAME,
                "model_revision": MODEL_REVISION,
                "documents": len(documents),
                "fragments": len(fragments),
                "dimensions": 384,
                "max_chunk_tokens": max_tokens,
                "max_vector_difference": max_difference,
                "vector_tolerance": VECTOR_TOLERANCE,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
