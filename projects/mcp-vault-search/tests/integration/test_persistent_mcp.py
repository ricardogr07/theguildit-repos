"""Persistent MCP acceptance over the installed stdio entry point.

Use the same disposable endpoint variables as test_ingest_acceptance.py.
Only UUID sources/collections are touched. The outage proxy never stops services.
The temporary sitecustomize replaces only the model, not server/storage code.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import http.server
import json
import os
from pathlib import Path
import shutil
import sysconfig
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid

from test_ingest_acceptance import endpoints


class ConstantEmbedder:
    def __init__(self, *args, **kwargs):
        pass

    def encode(self, texts, *, normalize_embeddings):
        assert normalize_embeddings
        return [[1.0] + [0.0] * 383 for _ in texts]


class QdrantProxy:
    """Forward real Qdrant traffic, with an isolated reversible outage/barrier."""

    def __init__(self, target):
        self.target = target.rstrip("/")
        self.failed = False
        self.block = False
        self.entered = threading.Event()
        self.release = threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def forward(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if owner.block and self.path.endswith("/points/query"):
                    owner.entered.set()
                    if not owner.release.wait(20):
                        self.send_error(504)
                        return
                if owner.failed:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(
                        b"private-qdrant-secret RuntimeError internal traceback"
                    )
                    return
                request = urllib.request.Request(
                    owner.target + self.path,
                    data=body or None,
                    method=self.command,
                    headers={
                        key: value
                        for key, value in self.headers.items()
                        if key.lower()
                        not in {
                            "host",
                            "content-length",
                            "connection",
                            "accept-encoding",
                        }
                    },
                )
                try:
                    response = urllib.request.urlopen(request, timeout=15)
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    content = response.read()
                    self.send_response(response.status)
                    self.send_header(
                        "Content-Type",
                        response.headers.get("Content-Type", "application/json"),
                    )
                    self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)

            do_GET = do_POST = do_PUT = do_DELETE = forward

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


@unittest.skipUnless(
    os.environ.get("GUILDIT_POSTGRES_DSN") or os.environ.get("GUILDIT_COMPOSE_PROJECT"),
    "disposable storage not configured",
)
class PersistentMCP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import psycopg
        from qdrant_client import QdrantClient
        from mcp_vault_search.ingest import import_vault
        from mcp_vault_search.storage import PostgresStore, QdrantStore

        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "corpus"
        self.root.mkdir()
        self.prefix = "c2_" + uuid.uuid4().hex
        self.source = self.prefix
        self.dsn, self.url = endpoints()
        self.connection = psycopg.connect(self.dsn, autocommit=True)
        self.postgres = PostgresStore(self.connection)
        self.client = QdrantClient(
            url=self.url, api_key=os.environ.get("GUILDIT_QDRANT_API_KEY"), timeout=10
        )
        self.collection = self.prefix
        self.qdrant = QdrantStore(self.client, collection=self.collection)
        self.qdrant.ensure_collection()
        self.importer = import_vault
        self.proxy = QdrantProxy(self.url)
        self.addCleanup(self.proxy.close)
        self.addCleanup(self.cleanup_storage)
        stub = Path(self.temporary.name) / "stub"
        stub.mkdir()
        # Loaded by Python before the installed console entry point imports MCP.
        (stub / "sitecustomize.py").write_text(
            "import sys, types\n"
            "class Model:\n"
            " def __init__(self, *args, **kwargs): pass\n"
            " def encode(self, texts, *, normalize_embeddings):\n"
            "  assert normalize_embeddings\n"
            "  return [[1.0]+[0.0]*383 for _ in texts]\n"
            "module=types.ModuleType('sentence_transformers')\n"
            "module.SentenceTransformer=Model\n"
            "sys.modules['sentence_transformers']=module\n",
            encoding="utf-8",
        )
        self.env = dict(
            os.environ,
            VAULT_BACKEND="persistent",
            VAULT_SEMANTIC="1",
            VAULT_PATH=str(Path(self.temporary.name) / "must-not-exist-private-vault"),
            GUILDIT_POSTGRES_DSN=self.dsn,
            GUILDIT_QDRANT_URL=self.proxy.url,
            GUILDIT_QDRANT_COLLECTION=self.collection,
            PYTHONPATH=str(stub) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        )

    def cleanup_storage(self):
        self.connection.execute(
            "DELETE FROM active_generations WHERE source=%s", (self.source,)
        )
        for generation in self.postgres.inactive_generations(self.source):
            self.postgres.discard(self.source, generation)
        self.client.delete_collection(self.collection)
        self.client.close()
        self.connection.close()

    def write(self, name, text):
        path = self.root / self.prefix / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        return f"{self.prefix}/{name}"

    def ingest(self, **kwargs):
        return self.importer(
            self.root,
            self.source,
            self.postgres,
            self.qdrant,
            ConstantEmbedder(),
            **kwargs,
        )

    @asynccontextmanager
    async def session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        command = os.environ.get("GUILDIT_MCP_COMMAND") or shutil.which(
            "mcp-vault-search", path=sysconfig.get_path("scripts")
        )
        self.assertIsNotNone(command, "install project before running stdio acceptance")
        params = StdioServerParameters(command=command, env=self.env)
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await asyncio.wait_for(session.initialize(), 30)
                yield session

    async def call(self, session, name, args, *, error=False):
        response = await asyncio.wait_for(session.call_tool(name, args), 30)
        text = "".join(item.text for item in response.content if item.type == "text")
        self.assertEqual(bool(response.is_error), error, text)
        if error:
            for private in (
                self.dsn,
                "private-qdrant-secret",
                "RuntimeError",
                "Traceback",
                "must-not-exist-private-vault",
            ):
                self.assertNotIn(private, text)
        return text

    async def results(self, session, name, **args):
        return json.loads(await self.call(session, name, args))

    async def test_tools_validation_literal_contract_and_read_truncation(self):
        path = self.write("unicode.md", "Straße CAFÉ\r\n" + "needle " + "x" * 21000)
        empty = self.write("empty.md", "")
        self.ingest()
        async with self.session() as session:
            tools = (await session.list_tools()).tools
            self.assertEqual(
                {tool.name for tool in tools},
                {"search_notes", "read_note", "search_semantic"},
            )
            self.assertTrue(all(tool.annotations.read_only_hint for tool in tools))
            hits = await self.results(session, "search_notes", query="STRASSE", limit=1)
            self.assertEqual(hits, [{"path": path, "line": 1, "text": "Straße CAFÉ"}])
            hits = await self.results(session, "search_notes", query="needle")
            self.assertEqual(hits[0]["line"], 2)
            self.assertEqual(len(hits[0]["text"]), 500)
            content = await self.call(session, "read_note", {"path": path})
            original = (
                (self.root / path)
                .read_bytes()
                .decode()
                .replace("\r\n", "\n")
                .replace("\r", "\n")
            )
            self.assertEqual(content, original[:20000] + "\n\n[contenido truncado]")
            self.assertEqual(await self.call(session, "read_note", {"path": empty}), "")
            for tool in ("search_notes", "search_semantic"):
                for args in (
                    {"query": " "},
                    {"query": "x", "limit": 0},
                    {"query": "x", "limit": 51},
                ):
                    await self.call(session, tool, args, error=True)
            for invalid in (
                "../outside.md",
                "/outside.md",
                "C:\\private.md",
                "note.txt",
                f"{self.prefix}/missing.md",
            ):
                await self.call(session, "read_note", {"path": invalid}, error=True)
            self.assertEqual(
                await self.results(session, "search_notes", query="notpresent"), []
            )
            self.assertTrue(
                await self.results(session, "search_notes", query="STRASSE")
            )

    async def test_empty_index_is_recoverable(self):
        self.ingest(allow_empty=True)
        async with self.session() as session:
            self.assertEqual(
                await self.results(session, "search_notes", query=self.prefix), []
            )
            await self.call(
                session, "search_semantic", {"query": self.prefix}, error=True
            )
            path = self.write("new.md", self.prefix)
            self.ingest()
            self.assertEqual(
                (await self.results(session, "search_semantic", query=self.prefix))[0][
                    "path"
                ],
                path,
            )

    async def test_ties_are_resolved_before_limit(self):
        for number in reversed(range(65)):
            self.write(f"{number:02}.md", "equal similarity")
        self.write("00.md", "first ordinal " + "a" * 990 + "\n\nsecond ordinal")
        generation = self.ingest().generation
        expected = self.postgres.fragments(self.source, generation)
        async with self.session() as session:
            for limit in (1, 5, 50):
                for _ in range(2):
                    hits = await self.results(
                        session,
                        "search_semantic",
                        query="equal similarity",
                        limit=limit,
                    )
                    self.assertEqual(
                        [
                            (
                                hit["path"],
                                hit["text"],
                                hit["line_start"],
                                hit["line_end"],
                            )
                            for hit in hits
                        ],
                        [
                            (
                                fragment.path,
                                fragment.text[:500],
                                fragment.line_start,
                                fragment.line_end,
                            )
                            for fragment in expected[:limit]
                        ],
                    )
                    for hit in hits:
                        self.assertEqual(
                            set(hit),
                            {"path", "text", "score", "line_start", "line_end"},
                        )
                        self.assertEqual(hit["score"], 1.0)

    async def test_pending_then_active_edits_and_deletes_in_same_session(self):
        path = self.write("a.md", "old published")
        deleted = self.write("b.md", "old deleted")
        self.ingest()
        async with self.session() as session:
            self.assertEqual(
                await self.call(session, "read_note", {"path": path}), "old published"
            )
            self.write("a.md", "new published")
            (self.root / deleted).unlink()
            with patch.object(
                self.postgres, "activate", side_effect=RuntimeError("candidate pending")
            ):
                with self.assertRaises(RuntimeError):
                    self.ingest()
            self.assertEqual(
                await self.call(session, "read_note", {"path": path}), "old published"
            )
            self.assertEqual(
                await self.call(session, "read_note", {"path": deleted}), "old deleted"
            )
            self.assertEqual(
                len(await self.results(session, "search_semantic", query="old")), 2
            )
            self.ingest()
            self.assertEqual(
                await self.call(session, "read_note", {"path": path}), "new published"
            )
            await self.call(session, "read_note", {"path": deleted}, error=True)
            self.assertEqual(
                await self.results(session, "search_notes", query="old"), []
            )
            hits = await self.results(session, "search_semantic", query="new")
            self.assertEqual([hit["text"] for hit in hits], ["new published"])

    async def test_qdrant_outage_preserves_sql_tools_and_recovers(self):
        path = self.write("note.md", "still readable")
        self.ingest()
        async with self.session() as session:
            self.assertTrue(
                await self.results(session, "search_semantic", query="readable")
            )
            self.proxy.failed = True
            await self.call(
                session, "search_semantic", {"query": "readable"}, error=True
            )
            self.assertEqual(
                await self.call(session, "read_note", {"path": path}), "still readable"
            )
            self.assertTrue(
                await self.results(session, "search_notes", query="readable")
            )
            self.proxy.failed = False
            self.assertTrue(
                await self.results(session, "search_semantic", query="readable")
            )

    async def test_activation_cannot_mix_semantic_generations(self):
        self.write("note.md", "old snapshot")
        self.ingest()
        async with self.session() as session:
            # Warm initialization so the barrier targets the actual vector query.
            await self.results(session, "search_semantic", query="snapshot")
            self.write("note.md", "new snapshot")
            self.proxy.block = True
            query = asyncio.create_task(
                self.results(session, "search_semantic", query="snapshot")
            )
            self.assertTrue(
                await asyncio.to_thread(self.proxy.entered.wait, 10),
                "semantic query did not reach Qdrant",
            )
            activated = threading.Event()
            original = self.postgres.activate

            def observed(*args, **kwargs):
                activated.set()
                return original(*args, **kwargs)

            try:
                with patch.object(self.postgres, "activate", side_effect=observed):
                    publication = asyncio.create_task(asyncio.to_thread(self.ingest))
                    self.assertTrue(await asyncio.to_thread(activated.wait, 10))
                    self.assertFalse(
                        publication.done(), "activation crossed an in-flight reader"
                    )
                    self.proxy.release.set()
                    hits = await query
                    await asyncio.wait_for(publication, 20)
                self.assertEqual([hit["text"] for hit in hits], ["old snapshot"])
                self.assertEqual(
                    [
                        hit["text"]
                        for hit in await self.results(
                            session, "search_semantic", query="snapshot"
                        )
                    ],
                    ["new snapshot"],
                )
            finally:
                self.proxy.release.set()
                self.proxy.block = False
                if not query.done():
                    await query


if __name__ == "__main__":
    unittest.main()
