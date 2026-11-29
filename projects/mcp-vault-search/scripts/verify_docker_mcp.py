"""Exercise the ready image over MCP with only a read-only vault mount."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


QUERY = "¿Cómo encuentro algo que escribí con otras palabras?"
TARGET = "busqueda-semantica.md"
MARKER = "VERIFICACION DE VIGENCIA"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@asynccontextmanager
async def connect(image: str, vault: Path):
    parameters = StdioServerParameters(
        command="docker",
        args=[
            "run", "--rm", "-i", "--network", "none",
            "--mount", f"type=bind,src={vault},dst=/vault,readonly", image,
        ],
    )
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            await client.initialize()
            yield client


async def call(client: ClientSession, name: str, **arguments):
    response = await client.call_tool(name, arguments)
    if response.is_error:
        raise RuntimeError(f"{name}: {response.content}")
    return response.content[0].text


async def search(client: ClientSession):
    results = json.loads(await call(client, "search_semantic", query=QUERY, limit=5))
    assert len(results) == 5, results
    return results


async def exercise(image: str, vault: Path) -> dict:
    original_hashes = {p.name: digest(p) for p in vault.glob("*.md")}
    assert len(original_hashes) == 12
    async with connect(image, vault) as client:
        tools = sorted(t.name for t in (await client.list_tools()).tools)
        assert tools == ["read_note", "search_notes", "search_semantic"], tools
        literal = json.loads(await call(client, "search_notes", query=QUERY))
        assert literal == []
        control = json.loads(await call(client, "search_notes", query="MCP"))
        assert control
        started = perf_counter()
        first = await search(client)
        first_seconds = perf_counter() - started
        assert first[0]["path"] == TARGET, first
        note = await call(client, "read_note", path=TARGET)
        span = note.splitlines()[first[0]["line_start"] - 1:first[0]["line_end"]]
        assert "\n".join(first[0]["text"].splitlines()).strip() in "\n".join(span).strip()
        assert {p.name: digest(p) for p in vault.glob("*.md")} == original_hashes
        rejected = await client.call_tool("read_note", {"path": "../outside.md"})
        assert rejected.is_error

        # The host changes a disposable copy; the server mount remains read-only.
        (vault / TARGET).write_text(MARKER + "\n\n" + note, encoding="utf-8")
        assert MARKER in await call(client, "read_note", path=TARGET)
        started = perf_counter()
        edited = await search(client)
        next_seconds = perf_counter() - started
        assert all(row["path"] != TARGET for row in edited)
        removed = edited[0]["path"]
        (vault / removed).unlink()
        deleted = await search(client)
        assert all(row["path"] not in (TARGET, removed) for row in deleted)

    async with connect(image, vault) as client:
        restarted = await search(client)
        assert any(row["path"] == TARGET and MARKER in row["text"] for row in restarted)
        assert all(row["path"] != removed for row in restarted)

    probe = (
        "import errno; from pathlib import Path\n"
        "try:\n    Path('/vault/write-probe.md').write_text('probe')\n"
        "except OSError as exc:\n    assert exc.errno == errno.EROFS, exc\n"
        "else:\n    raise AssertionError('Vault mount allowed writing')\n"
    )
    subprocess.run([
        "docker", "run", "--rm", "--network", "none", "--mount",
        f"type=bind,src={vault},dst=/vault,readonly", "--entrypoint", "python", image, "-c", probe,
    ], check=True)
    return {
        "image_id": image, "network": "none", "mounts": ["disposable vault, read-only"],
        "tools": tools, "literal_matches": len(literal), "literal_control_matches": len(control),
        "first_result": first[0], "first_semantic_seconds": first_seconds,
        "subsequent_semantic_seconds": next_seconds,
        "after_edit": [r["path"] for r in edited], "removed_note": removed,
        "after_delete": [r["path"] for r in deleted],
        "after_restart": [r["path"] for r in restarted],
        "read_only_mount_verified": True, "outside_path_rejected": True,
        "model_cache_mounted": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="mcp-vault-search:ready")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    info = json.loads(subprocess.check_output(["docker", "image", "inspect", args.image]))[0]
    with TemporaryDirectory(prefix="guildit-ready-vault-") as directory:
        vault = Path(directory) / "vault"
        shutil.copytree(root / "examples" / "vault", vault)
        report = asyncio.run(asyncio.wait_for(exercise(info["Id"], vault), timeout=300))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"MCP offline workflow verified; report: {args.output}")


if __name__ == "__main__":
    main()
