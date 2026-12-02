"""Verify an imported disposable demo through trusted HTTPS and the real MCP SDK.

Tokens are read from environment variables, never command arguments or reports.
Export Caddy's local root certificate and pass it with --ca-file; TLS verification
and hostname verification remain enabled throughout the acceptance checks.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import ssl
from statistics import median
import subprocess
from time import perf_counter
from urllib.parse import urlsplit

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from scripts.verify_docker_mcp import call


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


async def status(client, url: str, expected: int, **kwargs):
    response = await client.post(url, json={"jsonrpc": "2.0", "id": 1,
        "method": "initialize", "params": {"protocolVersion": "2025-11-25",
        "capabilities": {}, "clientInfo": {"name": "https-acceptance", "version": "1"}}},
        **kwargs)
    require(response.status_code == expected,
            f"Expected HTTP {expected}, received {response.status_code}")
    return response


async def verify(args) -> dict:
    require(urlsplit(args.url).scheme == "https", "The endpoint must use HTTPS")
    token = os.environ[args.token_env]
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    if args.origin:
        headers["Origin"] = args.origin
    context = ssl.create_default_context(cafile=str(args.ca_file))
    async with httpx2.AsyncClient(verify=context, timeout=60, trust_env=False) as probe:
        await status(probe, args.url, 401)
        await status(probe, args.url, 401, headers={"Authorization": "Bearer invalid-acceptance-token"})
        await status(probe, args.url, 403, headers={**headers, "Origin": "https://rejected.invalid"})
    async with httpx2.AsyncClient(verify=context, headers=headers, timeout=60, trust_env=False) as http:
        async with streamable_http_client(args.url, http_client=http) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                require({tool.name for tool in tools} == {"search_notes", "search_semantic", "read_note"},
                        "Unexpected MCP tool surface")
                require(all(tool.annotations and tool.annotations.read_only_hint for tool in tools),
                        "All tools must advertise read-only behavior")
                literal = json.loads(await call(session, "search_notes", query="PostgreSQL"))
                query = {"query": "¿Dónde se guardan los vectores?", "limit": 5}
                started = perf_counter()
                semantic = json.loads(await call(session, "search_semantic", **query))
                first_ms = (perf_counter() - started) * 1000
                note = await call(session, "read_note", path="demo.md")
                require(any(row["path"] == "demo.md" for row in literal),
                        "Imported corpus did not match literal query")
                require(bool(semantic) and semantic[0]["path"] == "demo.md",
                        "Imported corpus semantic ranking differs from the reference")
                require(bool(note.strip()), "Imported note is empty")
                times = []
                for _ in range(args.warm_queries):
                    started = perf_counter()
                    warm = json.loads(await call(session, "search_semantic", **query))
                    times.append((perf_counter() - started) * 1000)
                    require(warm[0]["path"] == "demo.md", "Warm semantic result differs")
    report = {"tls_verified": True, "sdk_initialize": True,
              "tools": sorted(tool.name for tool in tools), "tool_calls": 3,
              "absent_token": 401, "invalid_token": 401, "rejected_origin": 403,
              "literal_matches": len(literal), "semantic_first": semantic[0]["path"]}
    if times:
        report["semantic_ms"] = {
            "first": round(first_ms, 1), "warm_median": round(median(times), 1),
            "warm_max": round(max(times), 1), "warm_samples": len(times),
        }
    if args.tokens_file:
        original = args.tokens_file.read_bytes()
        identities = json.loads(original)
        digest = hashlib.sha256(token.encode()).hexdigest()
        revoked = {identity: value for identity, value in identities.items() if value != digest}
        require(len(revoked) < len(identities), "Test token digest is absent from tokens file")
        try:
            # Rewrite in place: bind-mounted secret files must retain their inode.
            args.tokens_file.write_text(json.dumps(revoked), encoding="utf-8")
            async with httpx2.AsyncClient(verify=context, timeout=30, trust_env=False) as probe:
                await status(probe, args.url, 401, headers=headers)
            report["revoked_token"] = 401
        finally:
            args.tokens_file.write_bytes(original)
    if args.quota_probes:
        second = os.environ[args.second_token_env]
        require(second != token, "Quota isolation requires two distinct tokens")
        async with httpx2.AsyncClient(verify=context, timeout=30, trust_env=False) as probe:
            for attempt in range(args.quota_probes):
                response = await probe.post(args.url, headers=headers,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                if response.status_code == 429:
                    retry = response.headers.get("Retry-After", "")
                    require(retry.isdigit() and int(retry) > 0, "429 lacks positive Retry-After")
                    break
            else:
                raise RuntimeError("Token quota was not exhausted within --quota-probes")
            await status(probe, args.url, 200,
                         headers={**headers, "Authorization": f"Bearer {second}"})
            report["quota"] = {"limited": 429, "retry_after": int(retry),
                               "distinct_token_available": True}
    if args.compose_project:
        compose = ["docker", "compose", "-p", args.compose_project, "-f", "compose.demo.yaml"]
        raw = subprocess.check_output([*compose, "ps", "--format", "json"], text=True).strip()
        containers = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines()]
        for container in containers:
            if container["Service"] in {"db", "qdrant", "mcp"}:
                require(not any(port.get("PublishedPort", 0) for port in container.get("Publishers") or []),
                        f"{container['Service']} exposes host ports")
        report["private_service_ports"] = True
        probe_code = '''
import json, os, urllib.error, urllib.request
from pathlib import Path
import psycopg
password = Path(os.environ["GUILDIT_DATABASE_PASSWORD_FILE"]).read_text().strip()
with psycopg.connect(host="db", dbname="guildit", user="guildit_reader", password=password) as db:
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] > 0
    try:
        db.execute("DELETE FROM documents WHERE false")
    except psycopg.errors.InsufficientPrivilege:
        db.rollback()
    else:
        raise RuntimeError("Reader SQL role can write")
key = Path(os.environ["GUILDIT_QDRANT_API_KEY_FILE"]).read_text().strip()
base = os.environ["GUILDIT_QDRANT_URL"]
headers = {"api-key": key, "Content-Type": "application/json"}
with urllib.request.urlopen(urllib.request.Request(base + "/collections", headers=headers)) as response:
    collections = json.load(response)["result"]["collections"]
assert collections, "Imported Qdrant collection is absent"
name = collections[0]["name"]
request = urllib.request.Request(base + "/collections/" + name + "/points/delete",
    data=json.dumps({"points": ["00000000-0000-0000-0000-000000000000"]}).encode(), headers=headers)
try:
    urllib.request.urlopen(request)
except urllib.error.HTTPError as error:
    assert error.code == 403, error.code
else:
    raise RuntimeError("Reader Qdrant key can write")
print("Reader SQL and Qdrant writes rejected")
'''
        subprocess.run([*compose, "exec", "-T", "mcp", "python", "-c", probe_code],
                       check=True, timeout=60, stdout=subprocess.DEVNULL)
        report["reader_sql_write_rejected"] = True
        report["reader_qdrant_write_rejected"] = True
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--ca-file", type=Path, required=True)
    parser.add_argument("--token-env", default="GUILDIT_DEMO_TEST_TOKEN")
    parser.add_argument("--origin", help="Exact configured allowed origin")
    parser.add_argument("--tokens-file", type=Path, help="Disposable bind-mounted JSON auth file; restored after revocation")
    parser.add_argument("--quota-probes", type=int, default=0,
                        help="Exhaust first token and prove second remains available; global quota must exceed this")
    parser.add_argument("--second-token-env", default="GUILDIT_DEMO_SECOND_TOKEN")
    parser.add_argument("--compose-project", help="Check private host ports in this disposable project")
    parser.add_argument("--warm-queries", type=int, choices=range(1, 11), default=0,
                        help="Measure up to ten warmed semantic queries following the first query")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = asyncio.run(asyncio.wait_for(verify(args), timeout=300))
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")


if __name__ == "__main__":
    main()
