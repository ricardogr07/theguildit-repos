from unittest import TestCase, skipUnless
from unittest.mock import Mock

try:
    from mcp_vault_search.storage import PostgresStore, QdrantStore

    STORAGE_AVAILABLE = True
except ModuleNotFoundError as error:
    if error.name not in {"psycopg", "qdrant_client"}:
        raise
    STORAGE_AVAILABLE = False


@skipUnless(STORAGE_AVAILABLE, "requires the storage extra")
class StorageContractTest(TestCase):
    def test_requires_autocommit(self):
        connection = Mock(autocommit=False)
        with self.assertRaises(ValueError):
            PostgresStore(connection)

    def test_collection_rejects_incompatible_vectors(self):
        client = Mock()
        client.collection_exists.return_value = True
        client.get_collection.return_value.config.params.vectors.size = 12
        with self.assertRaises(ValueError):
            QdrantStore(client).ensure_collection()

    def test_upsert_rejects_nonunit_vector(self):
        with self.assertRaises(ValueError):
            QdrantStore(Mock()).upsert(
                "vault",
                "generation",
                {"00000000-0000-0000-0000-000000000001": [0.0] * 384},
            )


@skipUnless(STORAGE_AVAILABLE, "requires the storage extra")
class QdrantLocalTest(TestCase):
    def setUp(self):
        from qdrant_client import QdrantClient

        self.client = QdrantClient(":memory:")
        self.store = QdrantStore(self.client)
        self.store.ensure_collection()

    def tearDown(self):
        self.client.close()

    def test_generation_filter_and_scoped_deletion(self):
        a = "00000000-0000-0000-0000-000000000001"
        b = "00000000-0000-0000-0000-000000000002"
        c = "00000000-0000-0000-0000-000000000003"
        vector = [1.0] + [0.0] * 383
        self.store.upsert("vault", "one", {a: vector})
        self.store.upsert("vault", "two", {b: vector})
        self.store.upsert("other", "one", {c: vector})
        self.assertEqual(self.store.vectors("vault", "one"), {a: vector})
        self.store.delete_generation("vault", "one")
        self.assertEqual(self.store.vectors("vault", "one"), {})
        self.assertEqual(self.store.vectors("vault", "two"), {b: vector})
        self.assertEqual(self.store.vectors("other", "one"), {c: vector})

    def test_collection_creation_is_idempotent(self):
        self.store.ensure_collection()

    def test_scrolls_all_batches_and_upsert_is_idempotent(self):
        from uuid import UUID

        points = {str(UUID(int=i + 1)): [1.0] + [0.0] * 383 for i in range(260)}
        self.store.upsert("vault", "many", points)
        self.store.upsert("vault", "many", points)
        self.assertEqual(self.store.vectors("vault", "many"), points)
