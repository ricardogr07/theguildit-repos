"""Compare both MCP backends through the installed stdio entry point."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from scripts.verify_docker_mcp import QUERY, TARGET, call

CORPUS = Path(__file__).resolve().parents[1] / "examples" / "vault"
TOOLS = {"read_note", "search_notes", "search_semantic"}


@asynccontextmanager
async def connect(executable: str, backend: str, vault: Path):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.update(
        VAULT_BACKEND=backend, VAULT_SEMANTIC="1", VAULT_PATH=str(vault), PYTHONUTF8="1"
    )
    parameters = StdioServerParameters(command=executable, args=[], env=env)
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == TOOLS
            assert all(tool.annotations.read_only_hint for tool in tools)
            yield client


async def collect(executable: str, backend: str, vault: Path) -> dict:
    async with connect(executable, backend, vault) as client:
        return {
            "literal": json.loads(await call(client, "search_notes", query="MCP")),
            "sentence_literal": json.loads(
                await call(client, "search_notes", query=QUERY)
            ),
            "semantic": json.loads(
                await call(client, "search_semantic", query=QUERY, limit=5)
            ),
            "note": await call(client, "read_note", path=TARGET),
        }


async def compare(executable: str) -> dict:
    with TemporaryDirectory(prefix="guildit-c2-") as temp:
        files = await collect(executable, "files", CORPUS)
        persistent = await collect(executable, "persistent", Path(temp) / "absent")
    assert len(files["literal"]) == 5
    assert files["sentence_literal"] == []
    assert len(files["semantic"]) == 5
    assert files["semantic"][0]["path"] == TARGET
    for key, expected in files.items():
        assert persistent[key] == expected, (key, expected, persistent[key])
    return {
        "tools": sorted(TOOLS),
        "literal_matches": len(persistent["literal"]),
        "sentence_literal_matches": len(persistent["sentence_literal"]),
        "top_five": [
            {key: row[key] for key in ("path", "line_start", "line_end", "score")}
            for row in persistent["semantic"]
        ],
        "persistent_vault_absent": True,
        "matching_note_and_snippets": True,
    }


async def exercise_qdrant_pause(executable: str, project: str) -> dict:
    compose = ["docker", "compose", "-p", project, "-f", "compose.storage.yaml"]
    endpoint = subprocess.check_output(
        [*compose, "port", "qdrant", "6333"], text=True, timeout=20
    ).strip()
    if os.environ["GUILDIT_QDRANT_URL"] != f"http://{endpoint}":
        raise ValueError(
            "GUILDIT_QDRANT_URL debe apuntar al proyecto Compose de prueba"
        )

    with TemporaryDirectory(prefix="guildit-c2-outage-") as temp:
        async with connect(executable, "persistent", Path(temp) / "absent") as client:
            expected = await call(client, "search_semantic", query=QUERY, limit=5)
            await asyncio.to_thread(
                subprocess.run,
                [*compose, "pause", "qdrant"],
                check=True,
                timeout=20,
                stdout=subprocess.DEVNULL,
            )
            try:
                failed = await client.call_tool(
                    "search_semantic", {"query": QUERY, "limit": 5}
                )
                assert failed.is_error
                assert json.loads(await call(client, "search_notes", query="MCP"))
                assert await call(client, "read_note", path=TARGET)
            finally:
                await asyncio.to_thread(
                    subprocess.run,
                    [*compose, "unpause", "qdrant"],
                    check=True,
                    timeout=20,
                    stdout=subprocess.DEVNULL,
                )
            assert (
                await call(client, "search_semantic", query=QUERY, limit=5) == expected
            )
    return {
        "qdrant_paused": True,
        "sql_tools_available": True,
        "semantic_recovered_same_session": True,
    }


async def verify(executable: str, project: str | None) -> dict:
    result = await compare(executable)
    if project:
        result["outage"] = await exercise_qdrant_pause(executable, project)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pause-qdrant-in-project", metavar="COMPOSE_PROJECT")
    args = parser.parse_args()
    executable = shutil.which("mcp-vault-search")
    if executable is None:
        raise SystemExit(
            "Run inside the project environment with mcp-vault-search installed"
        )
    result = asyncio.run(
        asyncio.wait_for(verify(executable, args.pause_qdrant_in_project), timeout=180)
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
