import asyncio
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from mcp_vault_search.http import HTTPSettings, ProtectedHTTP


class HTTPBoundaryTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tokens = Path(self.temp.name) / 'tokens.json'
        self.write_tokens({'a': 'first', 'b': 'second'})
        self.calls = 0

        async def app(scope, receive, send):
            self.calls += 1
            await receive()
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'ok'})
        self.app = ProtectedHTTP(app, HTTPSettings(), str(self.tokens))

    def write_tokens(self, tokens):
        self.tokens.write_text(json.dumps({k: hashlib.sha256(v.encode()).hexdigest() for k, v in tokens.items()}))

    async def request(self, token='first', path='/mcp', origin=None, body=b'{}', method='POST'):
        headers = [] if token is None else [(b'authorization', ('Bearer ' + token).encode())]
        if origin is not None:
            headers.append((b'origin', origin.encode()))
        output = []
        async def receive():
            return {'type': 'http.request', 'body': body, 'more_body': False}
        async def send(message):
            output.append(message)
        await self.app({'type': 'http', 'path': path, 'method': method, 'headers': headers}, receive, send)
        return output[0]['status'], dict(output[0]['headers'])

    async def test_health_without_auth_and_auth_failure_closed(self):
        self.assertEqual((await self.request(None, '/healthz', method='GET'))[0], 200)
        for token in (None, '', 'invalid'):
            self.assertEqual((await self.request(token))[0], 401)
        self.tokens.write_text('{')
        self.assertEqual((await self.request())[0], 401)
        self.tokens.unlink()
        self.assertEqual((await self.request())[0], 401)
        self.assertEqual(self.calls, 0)

    async def test_two_tokens_and_immediate_revocation(self):
        self.assertEqual((await self.request())[0], 200)
        self.assertEqual((await self.request('second'))[0], 200)
        self.write_tokens({'b': 'second'})
        self.assertEqual((await self.request())[0], 401)
        self.assertEqual((await self.request('second'))[0], 200)
        self.tokens.write_text(json.dumps({'a': 'bad-digest', 'b': hashlib.sha256(b'second').hexdigest()}))
        self.assertEqual((await self.request('second'))[0], 401)

    async def test_exact_origin(self):
        self.app.settings = replace(self.app.settings, allowed_origins=('https://demo.test',))
        self.assertEqual((await self.request(origin='https://demo.test'))[0], 200)
        for origin in ('https://demo.test.evil', 'null', ''):
            self.assertEqual((await self.request(origin=origin))[0], 403)
        self.assertEqual((await self.request())[0], 200)

    async def test_token_global_rate_and_recovery(self):
        self.app.settings = replace(self.app.settings, per_token_rpm=1, global_rpm=2)
        with patch('mcp_vault_search.http.monotonic', return_value=100):
            self.assertEqual((await self.request())[0], 200)
            status, headers = await self.request()
            self.assertEqual(status, 429)
            self.assertEqual(headers[b'retry-after'], b'60')
            self.assertEqual((await self.request('second'))[0], 200)
        with patch('mcp_vault_search.http.monotonic', return_value=161):
            self.assertEqual((await self.request())[0], 200)
        self.app.settings = replace(self.app.settings, per_token_rpm=10, global_rpm=1)
        with patch('mcp_vault_search.http.monotonic', return_value=161):
            self.assertEqual((await self.request('second'))[0], 429)

    async def test_body_size(self):
        self.app.settings = replace(self.app.settings, max_body_bytes=3)
        self.assertEqual((await self.request(body=b'1234'))[0], 413)
        self.assertEqual(self.calls, 0)

    async def test_nonsemantic_timeout_retains_global_work_slot(self):
        release = asyncio.Event()
        original = self.app.app
        async def stalled(scope, receive, send):
            await release.wait()
            await original(scope, receive, send)
        self.app.app = stalled
        self.app.settings = replace(self.app.settings, max_in_flight=1, timeout_seconds=0.02)
        try:
            self.assertEqual((await self.request())[0], 504)
            self.assertEqual((await self.request('second'))[0], 429)
            self.assertEqual((await self.request(None, '/healthz', method='GET'))[0], 200)
        finally:
            release.set()
            await asyncio.gather(*self.app.pending)
        self.assertEqual((await self.request('second'))[0], 200)

    async def test_timeout_keeps_semantic_slot_until_work_finishes(self):
        started = asyncio.Event()
        release = asyncio.Event()
        original = self.app.app
        async def slow(scope, receive, send):
            started.set()
            await release.wait()
            await original(scope, receive, send)
        self.app.app = slow
        self.app.settings = replace(self.app.settings, timeout_seconds=0.02)
        body = json.dumps({'method': 'tools/call', 'params': {'name': 'search_semantic'}}).encode()
        self.assertEqual((await self.request(body=body))[0], 504)
        self.assertTrue(started.is_set())
        self.assertEqual((await self.request('second', body=body))[0], 429)
        release.set()
        await asyncio.gather(*self.app.pending)
        self.assertEqual((await self.request('second', body=body))[0], 200)

class HTTPProtocolTests(IsolatedAsyncioTestCase):
    async def test_sdk_initialize_list_and_call(self):
        from starlette.testclient import TestClient
        from mcp_vault_search.http import create_http_app
        from mcp_vault_search.server import mcp
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'tokens.json').write_text(json.dumps({'tester': hashlib.sha256(b'test-token').hexdigest()}))
            (root / 'note.md').write_text('# Public note', encoding='utf-8')
            app = create_http_app(mcp, HTTPSettings(), str(root / 'tokens.json'))
            with patch.dict('os.environ', {'VAULT_PATH': str(root), 'VAULT_BACKEND': 'files'}):
                with TestClient(app) as client:
                    headers = {'Authorization': 'Bearer test-token', 'Accept': 'application/json, text/event-stream'}
                    response = client.post('/mcp', headers=headers, json={
                        'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                            'protocolVersion': '2025-11-25', 'capabilities': {},
                            'clientInfo': {'name': 'test', 'version': '1'},
                        },
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn('serverInfo', response.json()['result'])
                    headers['MCP-Protocol-Version'] = response.json()['result']['protocolVersion']
                    response = client.post('/mcp', headers=headers, json={
                        'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list',
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn('read_note', {t['name'] for t in response.json()['result']['tools']})
                    response = client.post('/mcp', headers=headers, json={
                        'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                        'params': {'name': 'read_note', 'arguments': {'path': 'note.md'}},
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn('Public note', response.json()['result']['content'][0]['text'])

class HTTPServerConfigurationTests(IsolatedAsyncioTestCase):
    async def test_default_stdio_and_explicit_http(self):
        from mcp_vault_search import server
        from unittest.mock import Mock
        with patch.dict('os.environ', {}, clear=True), patch.object(server.mcp, 'run') as run:
            server.main()
            run.assert_called_once_with(transport='stdio')
        sentinel = Mock()
        with patch.dict('os.environ', {'VAULT_TRANSPORT': 'http', 'VAULT_HTTP_HOST': '0.0.0.0', 'VAULT_HTTP_PORT': '8765'}):
            with patch('mcp_vault_search.http.create_http_app', return_value=sentinel), patch('uvicorn.run') as run:
                server.main()
                run.assert_called_once_with(sentinel, host='0.0.0.0', port=8765, access_log=False)

    async def test_lazy_model_initializes_once_across_threads(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from unittest.mock import Mock
        from mcp_vault_search import server
        model = object()
        factory = Mock(return_value=model)
        with patch.object(server, '_embedder', None):
            with patch.dict('sys.modules', {'sentence_transformers': SimpleNamespace(SentenceTransformer=factory)}):
                with ThreadPoolExecutor(max_workers=4) as executor:
                    values = list(executor.map(lambda _: server._get_embedder(), range(8)))
                self.assertTrue(all(value is model for value in values))
                factory.assert_called_once()

    async def test_postgres_timeouts_are_http_only_and_bounded(self):
        from mcp_vault_search import server
        from unittest.mock import MagicMock
        try:
            import psycopg
            import qdrant_client  # noqa: F401 - storage extra is optional
        except ImportError:
            self.skipTest('Requires storage extra')
        for transport, timeout, expected in (
            ('stdio', '30', None),
            ('http', '30', '-c statement_timeout=30000 -c lock_timeout=5000'),
            ('http', '2', '-c statement_timeout=2000 -c lock_timeout=2000'),
            ('http', '120', '-c statement_timeout=30000 -c lock_timeout=5000'),
        ):
            with self.subTest(transport=transport, timeout=timeout):
                connection = MagicMock()
                with patch.dict('os.environ', {'VAULT_TRANSPORT': transport, 'VAULT_HTTP_TIMEOUT_SECONDS': timeout, 'GUILDIT_POSTGRES_DSN': 'postgresql://example'}):
                    with patch.object(psycopg, 'connect', return_value=connection) as connect:
                        with server._persistent_postgres():
                            pass
                        arguments = connect.call_args.kwargs
                        self.assertEqual(arguments.get('options'), expected)
                        self.assertEqual(arguments['connect_timeout'], 5)
