"""Read the two pinned Wikipedia notes and a Git blob citation through MCP."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from mcp_vault_search.wikipedia import PINNED_PAGES
from scripts.verify_docker_mcp import call
from scripts.verify_persistent_mcp import connect

CODE_PATH = "codigo/theguildit-repos/projects/mcp-vault-search/src/mcp_vault_search/server.py.md"
GIT_PATH = CODE_PATH.removeprefix("codigo/theguildit-repos/").removesuffix(".md")


async def verify(executable: str, revision: str) -> dict:
    results = {}
    with TemporaryDirectory(prefix="guildit-c3-") as temp:
        async with connect(executable, "persistent", Path(temp) / "absent") as client:
            for language, page in PINNED_PAGES.items():
                path = f"wikipedia/{language}/{page.page_id}.md"
                content = await call(client, "read_note", path=path)
                permalink = f"https://{language}.wikipedia.org/w/index.php?oldid={page.revision}"
                assert f"Source: {permalink}" in content
                assert f"Wikitext SHA256: {page.sha256}" in content
                assert "License: CC BY-SA 4.0" in content
                assert "Attribution: Wikipedia contributors" in content
                results[language] = {
                    "path": path,
                    "permalink": permalink,
                    "license": "CC BY-SA 4.0",
                }

            code = await call(client, "read_note", path=CODE_PATH)
            citation = f"https://github.com/ricardogr07/theguildit-repos/blob/{revision}/{GIT_PATH}"
            assert f"URL: {citation}#L1-L" in code
            assert f"Commit: {revision}" in code
            assert "License: MIT" in code and "License URL: " in code
            matches = json.loads(
                await call(
                    client, "search_notes", query="def configured_root", limit=10
                )
            )
            hit = next(row for row in matches if row["path"] == CODE_PATH)
            assert code.splitlines()[hit["line"] - 1].strip() == hit["text"]
            results["codebase"] = {
                "path": CODE_PATH,
                "revision": revision,
                "source_line": hit["line"],
            }
            assert (
                await call(client, "read_note", path="busqueda-semantica.md")
            ).strip()
    return {"sources": results, "vault_still_readable": True}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    executable = shutil.which("mcp-vault-search")
    if executable is None:
        raise SystemExit(
            "Run in the project environment with mcp-vault-search installed"
        )
    result = asyncio.run(asyncio.wait_for(verify(executable, args.sha), timeout=90))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
