"""C1 acceptance against real disposable PostgreSQL and Qdrant services.

Run with GUILDIT_POSTGRES_DSN/GUILDIT_QDRANT_URL, or with
GUILDIT_COMPOSE_PROJECT and GUILDIT_POSTGRES_PASSWORD. Only UUID-named
sources and a UUID-named collection are mutated; no shared data is removed.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid


def endpoints():
    dsn = os.environ.get("GUILDIT_POSTGRES_DSN")
    url = os.environ.get("GUILDIT_QDRANT_URL")
    project = os.environ.get("GUILDIT_COMPOSE_PROJECT")
    if project and not (dsn and url):

        def port(service, number):
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    project,
                    "-f",
                    "compose.storage.yaml",
                    "port",
                    service,
                    str(number),
                ],
                check=True,
                capture_output=True,
                text=True,
                cwd=Path(__file__).resolve().parents[2],
                timeout=20,
            )
            return int(result.stdout.strip().rsplit(":", 1)[1])

        from psycopg.conninfo import make_conninfo

        dsn = make_conninfo(
            host="127.0.0.1",
            port=port("db", 5432),
            dbname="guildit",
            user="guildit",
            password=os.environ["GUILDIT_POSTGRES_PASSWORD"],
        )
        url = f"http://127.0.0.1:{port('qdrant', 6333)}"
    return dsn, url


class CountingEmbedder:
    """Unit vectors with a deterministic token-free encoder, no model download."""

    def __init__(self):
        self.calls = 0
        self.texts = []

    def encode(self, texts, *, normalize_embeddings):
        assert normalize_embeddings
        self.calls += 1
        self.texts.extend(texts)
        vectors = []
        for text in texts:
            vector = [0.0] * 384
            vector[hashlib.sha256(text.encode()).digest()[0]] = 1.0
            vectors.append(vector)
        return vectors


@unittest.skipUnless(
    os.environ.get("GUILDIT_POSTGRES_DSN") or os.environ.get("GUILDIT_COMPOSE_PROJECT"),
    "disposable storage not configured",
)
class IngestAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from qdrant_client import QdrantClient
        from mcp_vault_search.ingest import import_vault
        from mcp_vault_search.storage import PostgresStore, QdrantStore

        cls.importer = staticmethod(import_vault)
        cls.pg_type = PostgresStore
        cls.dsn, url = endpoints()
        cls.connection = psycopg.connect(cls.dsn, autocommit=True)
        cls.postgres = PostgresStore(cls.connection)
        cls.client = QdrantClient(url=url, timeout=10)
        cls.collection = "acceptance_" + uuid.uuid4().hex
        cls.qdrant = QdrantStore(cls.client, collection=cls.collection)
        cls.qdrant.ensure_collection()

    @classmethod
    def tearDownClass(cls):
        cls.client.delete_collection(cls.collection)
        cls.client.close()
        cls.connection.close()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = "acceptance-" + uuid.uuid4().hex
        self.embedder = CountingEmbedder()
        self.sources = [self.source]
        self.addCleanup(self.cleanup_sources)

    def cleanup_sources(self):
        for source in self.sources:
            self.connection.execute(
                "DELETE FROM active_generations WHERE source=%s", (source,)
            )
            for generation in self.postgres.inactive_generations(source):
                self.qdrant.delete_generation(source, generation)
                self.postgres.discard(source, generation)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def ingest(self, **kwargs):
        return self.importer(
            self.root, self.source, self.postgres, self.qdrant, self.embedder, **kwargs
        )

    def assert_parity(self, generation):
        fragments = self.postgres.fragments(self.source, generation)
        vectors = self.qdrant.vectors(self.source, generation)
        self.assertEqual({fragment.id for fragment in fragments}, set(vectors))
        self.assertTrue(all(len(vector) == 384 for vector in vectors.values()))

    def test_bytes_empty_note_and_idempotence_without_model_calls(self):
        raw = "# café\r\n\r\nTexto original.\r\n".encode()
        self.write("nested/note.md", raw)
        self.write("empty.md", b"")
        first = self.ingest()
        documents = {
            doc.path: doc
            for doc in self.postgres.documents(self.source, first.generation)
        }
        self.assertEqual(set(documents), {"nested/note.md", "empty.md"})
        self.assertEqual(documents["nested/note.md"].content.encode(), raw)
        self.assertEqual(
            documents["nested/note.md"].sha256, hashlib.sha256(raw).hexdigest()
        )
        self.assertFalse(
            any(
                f.path == "empty.md"
                for f in self.postgres.fragments(self.source, first.generation)
            )
        )
        from mcp_vault_search.semantic import note_chunks

        expected = [
            (path, text, start, end)
            for path, text, start, end, _ in note_chunks(self.root)
        ]
        actual = [
            (f.path, f.text, f.line_start, f.line_end)
            for f in self.postgres.fragments(self.source, first.generation)
        ]
        self.assertEqual(actual, expected)
        before = self.embedder.calls
        ids = set(self.qdrant.vectors(self.source, first.generation))
        second = self.ingest()
        self.assertEqual(first.generation, second.generation)
        self.assertEqual(self.embedder.calls, before)
        self.assertEqual(second.embedded, 0)
        self.assertEqual(ids, set(self.qdrant.vectors(self.source, second.generation)))
        self.assert_parity(second.generation)

    def test_edit_delete_rename_and_empty_source_isolation(self):
        self.write("same.md", b"same text")
        self.write("delete.md", b"delete text")
        first = self.ingest()
        other = self.source + "-other"
        self.sources.append(other)
        other_root = self.root / "other-source"
        other_root.mkdir()
        (other_root / "unique-other.md").write_text(
            "independent source", encoding="utf-8"
        )
        independent = self.importer(
            other_root, other, self.postgres, self.qdrant, self.embedder
        )
        # Keep the independent root outside this importer's recursive scan.
        (other_root / "unique-other.md").unlink()
        other_root.rmdir()
        other_vectors = self.qdrant.vectors(other, independent.generation)
        (self.root / "same.md").rename(self.root / "renamed.md")
        (self.root / "delete.md").unlink()
        self.write("edited.md", b"edited text")
        second = self.ingest()
        self.assertNotEqual(first.generation, second.generation)
        self.assertEqual(
            {d.path for d in self.postgres.documents(self.source, second.generation)},
            {"renamed.md", "edited.md"},
        )
        self.assert_parity(second.generation)
        for path in self.root.glob("*.md"):
            path.unlink()
        with self.assertRaises(ValueError):
            self.ingest()
        self.assertEqual(
            self.postgres.active_generation(self.source), second.generation
        )
        empty = self.ingest(allow_empty=True)
        self.assertEqual(self.postgres.documents(self.source, empty.generation), [])
        self.assertEqual(self.qdrant.vectors(self.source, empty.generation), {})
        self.assertEqual(self.postgres.active_generation(other), independent.generation)
        self.assertEqual(
            self.qdrant.vectors(other, independent.generation), other_vectors
        )

    def test_partial_vector_failure_and_pre_activation_failure_recover(self):
        self.write("note.md", b"old published note")
        first = self.ingest()
        old_vectors = self.qdrant.vectors(self.source, first.generation)
        self.write("note.md", b"new candidate note")
        self.write("second.md", b"second candidate note")
        original = self.qdrant.upsert

        def partial(source, generation, vectors):
            original(source, generation, dict(list(vectors.items())[:1]))
            raise RuntimeError("injected after partial acknowledged vector write")

        with patch.object(self.qdrant, "upsert", side_effect=partial):
            with self.assertRaises(RuntimeError):
                self.ingest()
        self.assertEqual(self.postgres.active_generation(self.source), first.generation)
        self.assertEqual(
            self.qdrant.vectors(self.source, first.generation), old_vectors
        )

        def fail_before_activation(source, generation, expected_previous):
            self.assertEqual(source, self.source)
            self.assert_parity(generation)
            self.assertEqual(expected_previous, first.generation)
            raise RuntimeError(
                "injected after full vector verification, before SQL activation"
            )

        with patch.object(
            self.postgres, "activate", side_effect=fail_before_activation
        ):
            with self.assertRaises(RuntimeError):
                self.ingest()
        self.assertEqual(self.postgres.active_generation(self.source), first.generation)
        recovered = self.ingest()
        self.assert_parity(recovered.generation)
        self.assertEqual(self.ingest().generation, recovered.generation)

    def test_invalid_utf8_and_absent_vectors_do_not_publish(self):
        self.write("note.md", b"old published note")
        first = self.ingest()
        self.write("broken.md", b"\xff")
        with self.assertRaises((ValueError, UnicodeError)):
            self.ingest()
        self.assertEqual(self.postgres.active_generation(self.source), first.generation)
        (self.root / "broken.md").unlink()
        self.write("note.md", b"different note")
        with patch.object(self.qdrant, "upsert", return_value=None):
            with self.assertRaises((ValueError, RuntimeError)):
                self.ingest()
        self.assertEqual(self.postgres.active_generation(self.source), first.generation)
        with patch.object(self.embedder, "encode", return_value=[[]]):
            with self.assertRaises(ValueError):
                self.ingest()
        self.assertEqual(self.postgres.active_generation(self.source), first.generation)

    def test_cross_source_path_collision_preserves_published_source(self):
        self.write("collision.md", b"published source content")
        first = self.ingest()
        other = self.source + "-collision"
        self.sources.append(other)
        with self.assertRaises(ValueError):
            self.importer(self.root, other, self.postgres, self.qdrant, self.embedder)
        self.assertIsNone(self.postgres.active_generation(other))
        self.assertEqual(self.postgres.active_generation(self.source), first.generation)
        self.assert_parity(first.generation)

    def test_two_writers_serialize_and_reader_pins_old_generation(self):
        import psycopg
        from contextlib import contextmanager

        self.write("note.md", b"old published note")
        first = self.ingest()
        self.write("note.md", b"new candidate note")
        original_vectors = self.qdrant.vectors(self.source, first.generation)
        entered = threading.Event()
        release = threading.Event()
        second_attempt = threading.Event()
        second_locked = threading.Event()
        activation_attempt = threading.Event()
        outcomes = []
        errors = []

        class BlockingEmbedder(CountingEmbedder):
            def encode(inner, texts, *, normalize_embeddings):
                entered.set()
                if not release.wait(15):
                    raise TimeoutError("test did not release first writer")
                return super().encode(texts, normalize_embeddings=normalize_embeddings)

        def writer(embedder, observe_lock=False):
            try:
                with psycopg.connect(self.dsn, autocommit=True) as connection:
                    postgres = self.pg_type(connection)
                    original_activate = postgres.activate

                    def observed_activate(*args, **kwargs):
                        activation_attempt.set()
                        return original_activate(*args, **kwargs)

                    postgres.activate = observed_activate
                    if observe_lock:
                        original_lock = postgres.source_lock

                        @contextmanager
                        def observed(source):
                            second_attempt.set()
                            with original_lock(source):
                                second_locked.set()
                                yield

                        postgres.source_lock = observed
                    outcomes.append(
                        self.importer(
                            self.root, self.source, postgres, self.qdrant, embedder
                        )
                    )
            except BaseException as exc:
                errors.append(exc)

        first_writer = threading.Thread(
            target=writer, args=(BlockingEmbedder(),), daemon=True
        )
        second_writer = threading.Thread(
            target=writer, args=(CountingEmbedder(), True), daemon=True
        )
        with self.postgres.active_snapshot() as snapshot:
            self.assertEqual(snapshot[self.source], first.generation)
            first_writer.start()
            self.assertTrue(entered.wait(10), "first writer did not enter embedding")
            second_writer.start()
            self.assertTrue(
                second_attempt.wait(10), "second writer did not attempt source lock"
            )
            self.assertFalse(second_locked.wait(0.2), "same-source writers overlapped")
            release.set()
            self.assertTrue(
                activation_attempt.wait(10), "writer did not reach activation"
            )
            self.assertEqual(outcomes, [], "activation crossed a pinned reader")
            # A pinned reader must still resolve both SQL and vector data while
            # activation and cleanup wait for its transaction to finish.
            self.assertEqual(
                self.qdrant.vectors(self.source, first.generation), original_vectors
            )
            self.assertTrue(self.postgres.documents(self.source, snapshot[self.source]))
        first_writer.join(15)
        second_writer.join(15)
        self.assertFalse(
            first_writer.is_alive(), "first writer stuck after reader exited"
        )
        self.assertFalse(
            second_writer.is_alive(), "second writer stuck after reader exited"
        )
        if errors:
            raise errors[0]
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(outcomes[0].generation, outcomes[1].generation)
        self.assertNotEqual(outcomes[0].generation, first.generation)
        self.assertEqual(
            self.postgres.active_generation(self.source), outcomes[0].generation
        )
        self.assert_parity(outcomes[0].generation)
        with self.assertRaises(ValueError):
            self.postgres.activate(
                self.source, first.generation, expected_previous=first.generation
            )
        self.assertEqual(
            self.postgres.active_generation(self.source), outcomes[0].generation
        )


if __name__ == "__main__":
    unittest.main()
