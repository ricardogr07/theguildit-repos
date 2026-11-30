from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import Mock

try:
    from qdrant_client import models
    from qdrant_client.http.models import QueryResponse
    from mcp_vault_search.storage import Fragment, QdrantStore

    STORAGE_AVAILABLE = True
except ModuleNotFoundError as error:
    if error.name not in {"psycopg", "qdrant_client"}:
        raise
    STORAGE_AVAILABLE = False


class FakePostgres:
    def __init__(self, active, fragments):
        self.active = active
        self.rows = fragments
        self.locked = False
        self.requests = []

    @contextmanager
    def active_snapshot(self):
        self.locked = True
        try:
            yield self.active
        finally:
            self.locked = False

    def fragments(self, source, generation, *, ids=None):
        assert self.locked
        self.requests.append((source, generation, ids))
        return [row for row in self.rows.get((source, generation), []) if row.id in ids]


@skipUnless(STORAGE_AVAILABLE, "requires the storage extra")
class PersistentSemanticTest(TestCase):
    def setUp(self):
        from mcp_vault_search.persistent_semantic import search_semantic

        self.search = search_semantic
        self.embedder = Mock()
        self.embedder.encode.return_value = [[1.0] + [0.0] * 383]
        self.postgres = FakePostgres({"vault": "new", "code": "old"}, {})
        self.client = Mock()
        self.store = QdrantStore(self.client)

    def hits(self, count, score=0.8):
        rows = [
            Fragment(str(i), f"{count - i:03}.md", i, "x" * 600, 2, 7)
            for i in range(count)
        ]
        self.postgres.rows[("vault", "new")] = rows
        return [
            models.ScoredPoint(
                id=i,
                version=0,
                score=score,
                payload={"source": "vault", "generation": "new"},
            )
            for i in range(count)
        ]

    def respond(self, hits):
        def query(**kwargs):
            self.assertTrue(self.postgres.locked)
            return QueryResponse(points=hits[: kwargs["limit"]])

        self.client.query_points.side_effect = query

    def test_ties_expand_before_deterministic_limit_and_hydrate_selected_ids(self):
        self.respond(self.hits(19))
        result = self.search(self.postgres, self.store, "query", self.embedder, 5)
        self.assertEqual(
            [row["path"] for row in result], [f"{i:03}.md" for i in range(1, 6)]
        )
        self.assertGreater(len(self.client.query_points.call_args_list), 1)
        self.assertEqual(
            result[0],
            {
                "path": "001.md",
                "text": "x" * 500,
                "score": 0.8,
                "line_start": 2,
                "line_end": 7,
            },
        )
        kwargs = self.client.query_points.call_args.kwargs
        self.assertTrue(kwargs["search_params"].exact)
        self.assertFalse(kwargs["with_vectors"])
        self.assertEqual(set(kwargs["with_payload"]), {"source", "generation"})
        pairs = [
            {condition.key: condition.match.value for condition in pair.must}
            for pair in kwargs["query_filter"].should
        ]
        self.assertCountEqual(
            pairs,
            [
                {"source": "vault", "generation": "new"},
                {"source": "code", "generation": "old"},
            ],
        )
        self.assertFalse(self.postgres.locked)

    def test_raw_score_order_precedes_rounding(self):
        hits = self.hits(2)
        hits[0].score, hits[1].score = 0.80002, 0.80001
        self.respond(hits)
        self.assertEqual(
            self.search(self.postgres, self.store, "q", self.embedder, 1)[0]["path"],
            "002.md",
        )

    def test_rejects_missing_or_wrong_generation_hits(self):
        hits = self.hits(1)
        self.respond(hits)
        self.postgres.rows.clear()
        with self.assertRaisesRegex(ValueError, "fragment"):
            self.search(self.postgres, self.store, "q", self.embedder)
        hits[0].payload["generation"] = "old"
        with self.assertRaisesRegex(ValueError, "generaci"):
            self.search(self.postgres, self.store, "q", self.embedder)

    def test_empty_active_or_empty_hits_is_clear(self):
        self.respond([])
        with self.assertRaisesRegex(ValueError, "índice semántico está vacío"):
            self.search(self.postgres, self.store, "q", self.embedder)
        self.postgres.active.clear()
        with self.assertRaisesRegex(ValueError, "índice semántico está vacío"):
            self.search(self.postgres, self.store, "q", self.embedder)

    def test_query_validation_and_embedding_outside_lock(self):
        for query, limit, message in [
            (" ", 5, "consulta"),
            ("q", 0, "limit"),
            ("q", 51, "limit"),
        ]:
            with self.assertRaisesRegex(ValueError, message):
                self.search(self.postgres, self.store, query, self.embedder, limit)
        for batch, message in [
            (None, "válido"),
            ([], "exactamente"),
            ([[1.0]], "dimensión"),
            ([[0.0] * 384], "normalizado"),
            ([[float("nan")] * 384], "no finitos"),
        ]:
            self.embedder.encode.return_value = batch
            with self.assertRaisesRegex(ValueError, message):
                self.search(self.postgres, self.store, "q", self.embedder)

        def encode(*args, **kwargs):
            self.assertFalse(self.postgres.locked)
            return [[1.0] + [0.0] * 383]

        self.embedder.encode.side_effect = encode
        self.respond(self.hits(1))
        self.search(self.postgres, self.store, "q", self.embedder)

    def test_qdrant_error_releases_snapshot(self):
        self.client.query_points.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "offline"):
            self.search(self.postgres, self.store, "q", self.embedder)
        self.assertFalse(self.postgres.locked)

    def test_hydration_rejects_extra_and_duplicate_ids(self):
        self.respond(self.hits(1))
        wanted = self.postgres.rows[("vault", "new")][0]
        for rows in (
            [wanted, wanted],
            [wanted, Fragment("unexpected", "bad.md", 0, "bad", 1, 1)],
        ):
            self.postgres.fragments = Mock(return_value=rows)
            with self.assertRaisesRegex(ValueError, "fragmentos SQL"):
                self.search(self.postgres, self.store, "q", self.embedder)

    def test_real_qdrant_filter_excludes_crossed_active_pairs(self):
        from qdrant_client import QdrantClient
        from uuid import UUID

        client = QdrantClient(":memory:")
        store = QdrantStore(client)
        try:
            store.ensure_collection()
            vector = [1.0] + [0.0] * 383
            for index, pair in enumerate(
                [("vault", "new"), ("code", "old"), ("vault", "old"), ("code", "new")]
            ):
                point_id = str(UUID(int=index + 1))
                store.upsert(*pair, {point_id: vector})
                self.postgres.rows[pair] = [
                    Fragment(point_id, f"{index}.md", 0, "content", 1, 1)
                ]
            result = self.search(self.postgres, store, "q", self.embedder)
            self.assertEqual([row["path"] for row in result], ["0.md", "1.md"])
        finally:
            client.close()
