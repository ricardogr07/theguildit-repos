"""Small ASGI boundary for the read-only, stateless demo endpoint."""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
from time import monotonic

from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import PlainTextResponse


@dataclass(frozen=True)
class HTTPSettings:
    per_token_rpm: int = 60
    global_rpm: int = 120
    semantic_concurrency: int = 1
    max_in_flight: int = 8
    max_body_bytes: int = 65536
    timeout_seconds: float = 30
    allowed_origins: tuple[str, ...] = ()

    @classmethod
    def from_env(cls):
        values = {}
        for field in ('per_token_rpm', 'global_rpm', 'semantic_concurrency', 'max_in_flight', 'max_body_bytes'):
            values[field] = int(os.getenv('VAULT_HTTP_' + field.upper(), getattr(cls, field)))
        values['timeout_seconds'] = float(os.getenv('VAULT_HTTP_TIMEOUT_SECONDS', '30'))
        if any(not math.isfinite(value) or value <= 0 for value in values.values()):
            raise ValueError('Los límites HTTP deben ser positivos y finitos')
        values['allowed_origins'] = tuple(
            value.strip() for value in os.getenv('VAULT_HTTP_ALLOWED_ORIGINS', '').split(',') if value.strip()
        )
        return cls(**values)


class ProtectedHTTP:
    def __init__(self, app, settings: HTTPSettings, tokens_file: str):
        self.app = app
        self.settings = settings
        self.tokens_file = tokens_file
        self.requests = deque()
        self.per_token = {}
        self.semantic_active = 0
        self.pending = set()

    def identity(self, authorization: str):
        if not authorization.startswith('Bearer ') or not authorization[7:]:
            return None
        candidate = hashlib.sha256(authorization[7:].encode()).hexdigest()
        try:
            tokens = json.loads(Path(self.tokens_file).read_text(encoding='utf-8'))
            if not isinstance(tokens, dict) or not tokens or any(
                not isinstance(name, str) or not name or not isinstance(digest, str)
                or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)
                for name, digest in tokens.items()
            ):
                return None
        except (OSError, ValueError):
            return None
        identity = None
        for name, digest in tokens.items():
            if hmac.compare_digest(candidate, digest.lower()):
                identity = name
        return identity

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        async def reject(code, text, retry=False):
            headers = {'Retry-After': str(retry)} if retry else {}
            if code == 401:
                headers['WWW-Authenticate'] = 'Bearer'
            await PlainTextResponse(text, code, headers=headers)(scope, receive, send)

        if scope['path'] == '/healthz' and scope['method'] == 'GET':
            return await reject(200, 'ok')
        if scope['path'] != '/mcp':
            return await reject(404, 'Not found')
        headers = {}
        for key, value in scope['headers']:
            name = key.decode('latin-1').lower()
            # Reject ambiguous security headers rather than choose one.
            if name in headers and name in {'authorization', 'origin', 'content-length'}:
                return await reject(400, 'Invalid headers')
            headers[name] = value.decode('latin-1')
        identity = self.identity(headers.get('authorization', ''))
        if identity is None:
            return await reject(401, 'Unauthorized')
        if 'origin' in headers and headers['origin'] not in self.settings.allowed_origins:
            return await reject(403, 'Forbidden origin')
        now = monotonic()
        # Bound identity history even when the operator rotates tester IDs.
        for name in list(self.per_token):
            history = self.per_token[name]
            while history and history[0] <= now - 60:
                history.popleft()
            if not history:
                del self.per_token[name]
        while self.requests and self.requests[0] <= now - 60:
            self.requests.popleft()
        history = self.per_token.setdefault(identity, deque())
        retry_after = []
        if len(history) >= self.settings.per_token_rpm:
            retry_after.append(history[0] + 60 - now)
        if len(self.requests) >= self.settings.global_rpm:
            retry_after.append(self.requests[0] + 60 - now)
        if retry_after:
            return await reject(429, 'Rate limit exceeded', max(1, math.ceil(max(retry_after))))
        history.append(now)
        self.requests.append(now)
        body = bytearray()
        try:
            async with asyncio.timeout(self.settings.timeout_seconds):
                while True:
                    message = await receive()
                    if message['type'] == 'http.disconnect':
                        return
                    body.extend(message.get('body', b''))
                    if len(body) > self.settings.max_body_bytes:
                        return await reject(413, 'Request too large')
                    if not message.get('more_body', False):
                        break
        except TimeoutError:
            return await reject(408, 'Request body timeout')
        try:
            payload = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            payload = None
        semantic = (
            isinstance(payload, dict) and payload.get('method') == 'tools/call'
            and isinstance(payload.get('params'), dict)
            and payload['params'].get('name') == 'search_semantic'
        )
        if len(self.pending) >= self.settings.max_in_flight:
            return await reject(429, 'Work capacity exceeded', 1)
        if semantic and self.semantic_active >= self.settings.semantic_concurrency:
            return await reject(429, 'Semantic capacity exceeded', 1)
        if semantic:
            self.semantic_active += 1
        messages = []
        delivered_body = False

        async def replay():
            nonlocal delivered_body
            if not delivered_body:
                delivered_body = True
                return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
            # A transport disconnect watcher must not manufacture a disconnect.
            await asyncio.Future()

        async def collect(message):
            messages.append(message)

        async def run():
            try:
                await self.app(scope, replay, collect)
            finally:
                if semantic:
                    self.semantic_active -= 1

        task = asyncio.create_task(run())
        self.pending.add(task)

        def completed(done):
            self.pending.discard(done)
            if not done.cancelled():
                done.exception()  # Retrieve late failures without logging request data.

        task.add_done_callback(completed)
        try:
            await asyncio.wait_for(asyncio.shield(task), self.settings.timeout_seconds)
        except TimeoutError:
            # Do not cancel SDK work: a running model thread still consumes capacity.
            return await reject(504, 'Request timeout')
        except Exception:
            return await reject(500, 'Request failed')
        for message in messages:
            await send(message)


def create_http_app(server, settings: HTTPSettings | None = None, tokens_file: str | None = None):
    settings = settings or HTTPSettings.from_env()
    app = server.streamable_http_app(
        streamable_http_path='/mcp', json_response=True, stateless_http=True,
        max_request_body_size=settings.max_body_bytes,
        # Origin is checked exactly by the outer boundary. Host is controlled by Caddy.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return ProtectedHTTP(app, settings, tokens_file or os.getenv('GUILDIT_MCP_TOKENS_FILE', ''))
