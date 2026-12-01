from contextlib import contextmanager
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from uuid import UUID


class SourceRows:
    @contextmanager
    def active_snapshot(self):
        yield {"vault": "v1", "english": "en1"}

    def settings(self, source, generation):
        from mcp_vault_search.semantic import MODEL_NAME, MODEL_REVISION

        return {"model": MODEL_NAME, "revision": MODEL_REVISION, "dimensions": 384}

    def fragments(self, source, generation):
        return [
            SimpleNamespace(
                id=str(UUID(int=1 if source == "vault" else 2)), text="same"
            )
        ]


class Embedder:
    def encode(self, documents, *, normalize_embeddings):
        return [[1.0] + [0.0] * 383 for _ in documents]


@skipUnless(find_spec("qdrant_client") and find_spec("psycopg"), "requires storage")
class RebuildVectorsTest(TestCase):
    def test_rebuilds_only_active_ids_and_promotes_alias_after_validation(self):
        from qdrant_client import QdrantClient
        from mcp_vault_search.rebuild_vectors import rebuild_active_vectors
        from mcp_vault_search.storage import QdrantStore

        client = QdrantClient(":memory:")
        self.addCleanup(client.close)
        target = QdrantStore(client, "restored")
        report = rebuild_active_vectors(SourceRows(), target, Embedder())

        self.assertEqual(report["generations"], {"vault": "v1", "english": "en1"})
        self.assertEqual((report["fragments"], report["embedded"]), (2, 1))
        self.assertEqual(set(target.vectors("vault", "v1")), {str(UUID(int=1))})
        self.assertEqual(set(target.vectors("english", "en1")), {str(UUID(int=2))})
        with self.assertRaisesRegex(ValueError, "already exists"):
            rebuild_active_vectors(SourceRows(), target, Embedder())
        self.assertEqual(set(target.vectors("vault", "v1")), {str(UUID(int=1))})

    def test_failed_candidate_never_becomes_visible_at_target_alias(self):
        from qdrant_client import QdrantClient
        from mcp_vault_search.rebuild_vectors import rebuild_active_vectors
        from mcp_vault_search.storage import QdrantStore

        class BadEmbedder:
            def encode(self, documents, *, normalize_embeddings):
                return [[1.0] for _ in documents]

        client = QdrantClient(":memory:")
        self.addCleanup(client.close)
        target = QdrantStore(client, "restored")
        with self.assertRaises(ValueError):
            rebuild_active_vectors(SourceRows(), target, BadEmbedder())
        self.assertFalse(client.collection_exists("restored"))
