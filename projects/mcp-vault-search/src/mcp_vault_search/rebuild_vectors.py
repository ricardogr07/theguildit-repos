"""Rebuild a restored PostgreSQL snapshot into a new Qdrant collection alias."""

from __future__ import annotations

from contextlib import closing
import json
import logging
import os
from uuid import uuid4

from qdrant_client import models

from .ingest import _valid_vectors
from .semantic import MODEL_NAME, MODEL_REVISION, Embedder, _validated_unit_vector
from .storage import PostgresStore, QdrantStore

logger = logging.getLogger(__name__)


def rebuild_active_vectors(
    postgres: PostgresStore, target: QdrantStore, embedder: Embedder
) -> dict[str, object]:
    """Preserve active SQL generations and expose verified points all at once."""
    with postgres.active_snapshot() as active:
        if not active:
            raise ValueError("PostgreSQL has no active generations to restore")
        if target.client.collection_exists(target.collection):
            raise ValueError("The target Qdrant collection or alias already exists")

        batches = []
        for source, generation in sorted(active.items()):
            settings = postgres.settings(source, generation)
            if (
                settings.get("model"),
                settings.get("revision"),
                settings.get("dimensions"),
            ) != (MODEL_NAME, MODEL_REVISION, 384):
                raise ValueError(f"Incompatible embedding configuration for {source}")
            batches.append((source, generation, postgres.fragments(source, generation)))

        texts = list(
            dict.fromkeys(
                fragment.text for _, _, fragments in batches for fragment in fragments
            )
        )
        encoded = embedder.encode(texts, normalize_embeddings=True) if texts else []
        vectors = {
            text: _validated_unit_vector(vector, context="Restore", expected_dim=384)
            for text, vector in zip(texts, encoded, strict=True)
        }
        candidate = QdrantStore(
            target.client, f"{target.collection}_restore_{uuid4().hex}"
        )
        candidate.ensure_collection()
        try:
            for source, generation, fragments in batches:
                points = {fragment.id: vectors[fragment.text] for fragment in fragments}
                candidate.upsert(source, generation, points)
                if not _valid_vectors(candidate.vectors(source, generation), points):
                    raise ValueError(
                        f"Restored Qdrant point verification failed for {source}"
                    )
            target.client.update_collection_aliases(
                change_aliases_operations=[
                    models.CreateAliasOperation(
                        create_alias=models.CreateAlias(
                            alias_name=target.collection,
                            collection_name=candidate.collection,
                        )
                    )
                ]
            )
        except Exception:
            # An alias response can be lost after it commits. Preserve the candidate
            # if the alias can already resolve, and leave inspection to the operator.
            try:
                if not target.client.collection_exists(target.collection):
                    target.client.delete_collection(candidate.collection)
            except Exception:
                logger.warning(
                    "Could not clean up restore candidate %s", candidate.collection
                )
            raise
        return {
            "collection": target.collection,
            "generations": active,
            "fragments": sum(len(fragments) for _, _, fragments in batches),
            "embedded": len(vectors),
        }


def main() -> None:
    import psycopg
    from qdrant_client import QdrantClient
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(MODEL_NAME, revision=MODEL_REVISION, device="cpu")
    with (
        psycopg.connect(
            os.environ["GUILDIT_POSTGRES_DSN"], autocommit=True
        ) as connection,
        closing(
            QdrantClient(
                url=os.environ["GUILDIT_QDRANT_URL"],
                api_key=os.getenv("GUILDIT_QDRANT_API_KEY"),
                timeout=30,
            )
        ) as client,
    ):
        result = rebuild_active_vectors(
            PostgresStore(connection),
            QdrantStore(
                client, os.getenv("GUILDIT_QDRANT_COLLECTION", "vault_chunks_minilm_v1")
            ),
            model,
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
