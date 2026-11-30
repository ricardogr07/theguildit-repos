from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mcp_vault_search.ingest import import_vault


class MemoryPostgres:
    def __init__(self):
        self.active = {}
        self.rows = {}
        self.fail_activation = False

    def source_lock(self, source):
        return nullcontext()

    def active_generation(self, source):
        return self.active.get(source)

    def settings(self, source, generation):
        return self.rows[source, generation][0]

    def documents(self, source, generation):
        return self.rows[source, generation][1]

    def fragments(self, source, generation):
        return self.rows[source, generation][2]

    def stage(self, source, generation, revision, settings, documents, fragments):
        self.rows[source, generation] = (settings, documents, fragments)

    def activate(self, source, generation, expected_previous):
        if self.fail_activation:
            raise RuntimeError("interrupted before switch")
        assert self.active.get(source) == expected_previous
        self.active[source] = generation

    def inactive_generations(self, source):
        return [g for s, g in self.rows if s == source and g != self.active.get(source)]

    def discard(self, source, generation):
        del self.rows[source, generation]


class MemoryQdrant:
    def __init__(self):
        self.points = {}
        self.partial = False

    def ensure_collection(self):
        pass

    def vectors(self, source, generation):
        return dict(self.points.get((source, generation), {}))

    def upsert(self, source, generation, points):
        self.points[source, generation] = dict(points)
        if self.partial:
            self.points[source, generation].pop(next(iter(points)))

    def delete_generation(self, source, generation):
        self.points.pop((source, generation), None)


class Model:
    def __init__(self):
        self.calls = []

    def encode(self, texts, *, normalize_embeddings):
        self.calls.extend(texts)
        return [[1.0] + [0.0] * 383 for text in texts]


@unittest.skipUnless(
    find_spec("psycopg") and find_spec("qdrant_client"), "requires the storage extra"
)
class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.note = self.root / "a.md"
        self.note.write_bytes(b"First paragraph.\r\n\r\nSecond paragraph.\r\n")
        self.pg = MemoryPostgres()
        self.q = MemoryQdrant()
        self.model = Model()

    def run_import(self, **kwargs):
        return import_vault(self.root, "vault", self.pg, self.q, self.model, **kwargs)

    def test_idempotent_and_rename_reuses_vector(self):
        first = self.run_import()
        second = self.run_import()
        self.assertEqual(first.generation, second.generation)
        self.assertFalse(second.activated)
        self.assertEqual(len(self.model.calls), 1)
        self.note.rename(self.root / "b.md")
        changed = self.run_import()
        self.assertTrue(changed.activated)
        self.assertEqual(changed.embedded, 0)
        self.assertEqual(len(self.pg.rows), 1)

    def test_pipeline_change_recomputes_unchanged_text(self):
        previous = self.run_import()
        self.model.max_seq_length = 96

        current = self.run_import()

        self.assertNotEqual(current.generation, previous.generation)
        self.assertEqual(current.embedded, previous.fragments)
        self.assertEqual(current.reused, 0)
        self.assertEqual(
            self.pg.settings("vault", current.generation)["max_seq_length"], 96
        )

    def test_invalid_utf8_retains_snapshot(self):
        first = self.run_import()
        self.note.write_bytes(b"\xff")
        with self.assertRaises(UnicodeError):
            self.run_import()
        self.assertEqual(self.pg.active["vault"], first.generation)

    def test_empty_requires_confirmation(self):
        self.run_import()
        self.note.unlink()
        with self.assertRaises(ValueError):
            self.run_import()
        result = self.run_import(allow_empty=True)
        self.assertEqual(result.documents, 0)
        self.assertEqual(result.fragments, 0)

    def test_partial_write_and_retry(self):
        first = self.run_import()
        self.note.write_text("Changed text.", encoding="utf-8")
        self.q.partial = True
        with self.assertRaises(ValueError):
            self.run_import()
        self.assertEqual(self.pg.active["vault"], first.generation)
        self.q.partial = False
        result = self.run_import()
        self.assertTrue(result.activated)
        self.assertEqual(len(self.pg.rows), 1)

    def test_verified_but_not_activated_retry(self):
        first = self.run_import()
        self.note.write_text("Changed.", encoding="utf-8")
        self.pg.fail_activation = True
        with self.assertRaises(RuntimeError):
            self.run_import()
        self.assertEqual(self.pg.active["vault"], first.generation)
        self.pg.fail_activation = False
        result = self.run_import()
        self.assertTrue(result.activated)

    def test_missing_active_vector_repairs_then_is_idempotent(self):
        first = self.run_import()
        self.q.points["vault", first.generation].clear()
        repaired = self.run_import()
        self.assertNotEqual(first.generation, repaired.generation)
        again = self.run_import()
        self.assertFalse(again.activated)
        self.assertEqual(repaired.generation, again.generation)

    def test_bad_dimensions_never_stage(self):
        self.model.encode = lambda texts, **kwargs: [[1.0] for text in texts]
        with self.assertRaises(ValueError):
            self.run_import()
        self.assertEqual(self.pg.rows, {})

    def test_cleanup_failure_is_retryable_after_publication(self):
        first = self.run_import()
        self.note.write_text("Next generation.", encoding="utf-8")
        original = self.q.delete_generation

        def fail_old(source, generation):
            if generation == first.generation:
                raise RuntimeError("Qdrant cleanup unavailable")
            original(source, generation)

        self.q.delete_generation = fail_old
        with self.assertLogs("mcp_vault_search.ingest", level="WARNING"):
            published = self.run_import()
        self.assertTrue(published.activated)
        self.assertEqual(self.pg.active["vault"], published.generation)
        self.assertIn(("vault", first.generation), self.pg.rows)
        self.q.delete_generation = original
        self.assertFalse(self.run_import().activated)
        self.assertNotIn(("vault", first.generation), self.pg.rows)

    def test_bytes_lines_and_source_isolation(self):
        from mcp_vault_search.semantic import note_chunks

        first = self.run_import()
        document = self.pg.documents("vault", first.generation)[0]
        self.assertEqual(document.content.encode("utf-8"), self.note.read_bytes())
        chunks = note_chunks(self.root)
        stored = self.pg.fragments("vault", first.generation)
        self.assertEqual(
            [(f.path, f.text, f.line_start, f.line_end) for f in stored],
            [(p, text, start, end) for p, text, start, end, digest in chunks],
        )
        other = import_vault(self.root, "other", self.pg, self.q, self.model)
        self.note.unlink()
        self.run_import(allow_empty=True)
        self.assertEqual(self.pg.active["other"], other.generation)
        self.assertEqual(len(self.q.vectors("other", other.generation)), 1)

    def test_path_collision_does_not_stage(self):
        self.note.rename(self.root / "A.md")
        # Case-insensitive Windows filesystems cannot create this pair; Unicode
        # normalization provides a portable collision with distinct actual names.
        (self.root / "\u00e9.md").write_text("One.", encoding="utf-8")
        (self.root / "e\u0301.md").write_text("Two.", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_import()
        self.assertEqual(self.pg.rows, {})
