from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from mcp_vault_search.persistent_notes import read_note, search_notes

try:
    from mcp_vault_search.storage import PostgresStore
    STORAGE_AVAILABLE = True
except ModuleNotFoundError as error:
    if error.name not in {"psycopg", "qdrant_client"}:
        raise
    STORAGE_AVAILABLE = False


class Catalog:
    def __init__(self, documents):
        self.documents = documents
        self.locked = False

    @contextmanager
    def active_snapshot(self):
        self.locked = True
        try:
            yield {"vault": "active"}
        finally:
            self.locked = False

    def active_document(self, path):
        assert self.locked
        return next((d for d in self.documents if d.path == path), None)

    def active_documents(self):
        assert self.locked
        return iter(sorted(self.documents, key=lambda d: d.path))


class PersistentNotesTest(TestCase):
    def setUp(self):
        self.store = Catalog([
            SimpleNamespace(path="b.md", content="match"),
            SimpleNamespace(path="a.md", content="Straße\r\nMATCH\rmatch\u2028tail\n"),
            SimpleNamespace(path="empty.md", content=""),
        ])

    def test_read_normalizes_universal_newlines_and_exact_truncation(self):
        self.assertEqual(read_note(self.store, "a.md", 6), "Straße\n\n[contenido truncado]")
        self.assertEqual(read_note(self.store, "empty.md"), "")
        self.assertEqual(read_note(self.store, "a.md"), "Straße\nMATCH\nmatch\u2028tail\n")

    def test_search_casefold_order_and_only_real_newlines(self):
        self.assertEqual(search_notes(self.store, " STRASSE "), [
            {"path": "a.md", "line": 1, "text": "Straße"}])
        self.assertEqual(search_notes(self.store, "match"), [
            {"path": "a.md", "line": 2, "text": "MATCH"},
            {"path": "a.md", "line": 3, "text": "match\u2028tail"},
            {"path": "b.md", "line": 1, "text": "match"}])
        self.assertEqual(len(search_notes(self.store, "match", 1)), 1)

    def test_snippet_limit_and_read_boundary(self):
        store = Catalog([SimpleNamespace(path="x.md", content="x" * 501)])
        self.assertEqual(len(search_notes(store, "x")[0]["text"]), 500)
        self.assertEqual(read_note(store, "x.md", 501), "x" * 501)

    def test_validation_and_missing(self):
        for query, limit, message in [(" ", 10, "La consulta no puede estar vacía"),
                                      ("x", 0, "limit debe estar entre 1 y 50"),
                                      ("x", 51, "limit debe estar entre 1 y 50")]:
            with self.assertRaisesRegex(ValueError, message):
                search_notes(self.store, query, limit)
        with self.assertRaisesRegex(ValueError, "max_chars debe ser positivo"):
            read_note(self.store, "a.md", 0)
        for path in ["/a.md", "C:/a.md", "C:a.md", "\\\\host\\a.md", "a.txt"]:
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "La ruta debe ser relativa y apuntar a un archivo Markdown"):
                read_note(self.store, path)
        for path in ["../a.md", "a/../../a.md", "..\\a.md"]:
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "La ruta sale del vault permitido"):
                read_note(self.store, path)
        with self.assertRaises(FileNotFoundError):
            read_note(self.store, "missing.md")

    def test_portable_logical_path_normalization(self):
        self.assertEqual(read_note(self.store, "folder/../a.md"), read_note(self.store, "./a.md"))


@skipUnless(STORAGE_AVAILABLE, "requires the storage extra")
class PublishedAccessorsTest(TestCase):
    def setUp(self):
        self.connection = Mock(autocommit=True)
        self.store = PostgresStore(self.connection)

    def test_active_document_uses_parameterized_path_and_active_join(self):
        self.connection.execute.return_value.fetchone.return_value = ("a.md", "a", "hash")
        self.assertEqual(self.store.active_document("a.md").content, "a")
        sql, params = self.connection.execute.call_args.args
        self.assertIn("JOIN active_generations", sql)
        self.assertIn("a.generation=d.generation", sql)
        self.assertEqual(params, ("a.md",))
        self.connection.execute.return_value.fetchone.return_value = None
        self.assertIsNone(self.store.active_document("missing.md"))

    def test_active_scan_is_ordered_and_filters_generation(self):
        self.connection.execute.return_value = [("a.md", "a", "hash")]
        self.assertEqual([d.path for d in self.store.active_documents()], ["a.md"])
        sql = self.connection.execute.call_args.args[0]
        self.assertIn("JOIN active_generations", sql)
        self.assertIn("a.generation=d.generation", sql)
        self.assertIn('ORDER BY d.path COLLATE "C"', sql)

    def test_fragment_ids_are_parameterized_and_empty_never_queries(self):
        self.assertEqual(self.store.fragments("s", "g", ids=[]), [])
        self.connection.execute.assert_not_called()
        fragment_id = "00000000-0000-0000-0000-000000000001"
        self.connection.execute.return_value = [(fragment_id, "a.md", 0, "a", 1, 1)]
        self.assertEqual(self.store.fragments("s", "g", ids=[fragment_id])[0].id, fragment_id)
        sql, params = self.connection.execute.call_args.args
        self.assertIn("id=ANY(%s::uuid[])", sql)
        self.assertNotIn(fragment_id, sql)
        self.assertEqual(params, ("s", "g", [fragment_id]))
        self.store.fragments("s", "g")
        sql, params = self.connection.execute.call_args.args
        self.assertNotIn("ANY", sql)
        self.assertEqual(params, ("s", "g"))
