"""Read an approved repository snapshot using local Git objects only."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tomllib
from urllib.parse import quote

from .source_documents import SourceSnapshot, project_document

SOURCE = "github:ricardogr07/theguildit-repos"
EXTRACTOR = "codebase-v1"
_ORIGINS = {
    "https://github.com/ricardogr07/theguildit-repos",
    "git@github.com:ricardogr07/theguildit-repos",
    "ssh://git@github.com/ricardogr07/theguildit-repos",
}
_PRIVATE = {
    "private",
    "secrets",
    "credentials",
    "archive",
    "archives",
    "node_modules",
    "venv",
    "__pycache__",
    "vault",
    "vaults",
    "backup",
    "backups",
    "personal",
}


def manifest_bytes(snapshot: SourceSnapshot) -> bytes:
    """Encode the manifest with stable UTF-8 bytes and one LF."""
    return (json.dumps(snapshot.manifest, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _git(repo: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(repo), *args],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("No se pudo ejecutar Git local") from exc
    if result.returncode:
        # Git diagnostics may contain remote URLs or local configuration values.
        raise ValueError("No se pudo leer el objeto Git local solicitado")
    return result.stdout


def _selected(path: str) -> bool:
    parts = PurePosixPath(path).parts
    if not parts or any(p.startswith(".") or p.casefold() in _PRIVATE for p in parts):
        return False
    if any(
        word in PurePosixPath(path).stem.casefold()
        for word in ("secret", "credential", "password", "private")
    ):
        return False
    return path == "README.md" or (
        parts[0] == "projects" and PurePosixPath(path).suffix.lower() in {".py", ".md"}
    )


def _license(path: str, tree: dict[str, str], blob) -> str:
    """Nearest explicit license wins; incompatible overrides fail closed."""
    parent = PurePosixPath(path).parent
    while True:
        prefix = "" if str(parent) == "." else f"{parent}/"
        for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"):
            candidate = prefix + name
            if candidate in tree:
                text = blob(tree[candidate]).decode("utf-8")
                if (
                    "MIT License" not in text
                    or "Permission is hereby granted, free of charge" not in text
                ):
                    raise ValueError(
                        f"Licencia incompatible o desconocida: {candidate}"
                    )
                return candidate
        candidate = prefix + "pyproject.toml"
        if candidate in tree:
            try:
                declaration = (
                    tomllib.loads(blob(tree[candidate]).decode("utf-8"))
                    .get("project", {})
                    .get("license")
                )
            except (UnicodeError, tomllib.TOMLDecodeError) as exc:
                raise ValueError(
                    f"Metadatos de licencia inválidos: {candidate}"
                ) from exc
            if declaration is not None:
                if declaration not in ("MIT", {"text": "MIT"}):
                    raise ValueError(f"Licencia incompatible: {candidate}")
                return candidate
        if str(parent) == ".":
            break
        parent = parent.parent
    # This repository explicitly declares its root license in README.
    if "README.md" in tree:
        text = blob(tree["README.md"]).decode("utf-8")
        if re.search(r"(?im)^## Licen[cs](?:ia|e)\s*\r?\n\s*MIT\s*(?:\r?\n|$)", text):
            return "README.md"
    raise ValueError(f"Falta declaración MIT para: {path}")


def load_codebase(repo: Path, revision: str) -> SourceSnapshot:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        raise ValueError(
            "--sha requiere un SHA completo de commit local (40 hexadecimales)"
        )
    revision = revision.lower()
    origin = (
        _git(repo, "remote", "get-url", "origin").decode("utf-8").strip().rstrip("/")
    )
    if origin.endswith(".git"):
        origin = origin[:-4]
    if origin not in _ORIGINS:
        raise ValueError("El origen no corresponde al repositorio aprobado")
    if _git(repo, "cat-file", "-t", revision).strip() != b"commit":
        raise ValueError("El SHA debe identificar un commit local")
    tree: dict[str, str] = {}
    for entry in _git(repo, "ls-tree", "-r", "-z", "--full-tree", revision).split(
        b"\0"
    ):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        mode, kind, oid = metadata.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            continue
        try:
            path = raw_path.decode("utf-8")
        except UnicodeError:
            continue
        tree[path] = oid.decode("ascii")
    cache: dict[str, bytes] = {}

    def blob(oid: str) -> bytes:
        if oid not in cache:
            cache[oid] = _git(repo, "cat-file", "blob", oid)
        return cache[oid]

    documents = []
    files = []
    for path in sorted(tree):
        if not _selected(path):
            continue
        raw = blob(tree[path])
        # NUL or non-UTF8 blobs are binary exclusions, not malformed text.
        if b"\0" in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeError:
            continue
        license_path = _license(path, tree, blob)
        byte_sha = hashlib.sha256(raw).hexdigest()
        url = f"https://github.com/ricardogr07/theguildit-repos/blob/{revision}/{quote(path, safe='/')}"

        license_url = f"https://github.com/ricardogr07/theguildit-repos/blob/{revision}/{quote(license_path, safe='/')}"

        def footer(start: int, end: int) -> str:
            return (
                f"---\nSource: {SOURCE}\nCommit: {revision}\nPath: {path}\n"
                f"Blob: {tree[path]}\nSHA256: {byte_sha}\nLicense: MIT ({license_path})\nLicense URL: {license_url}\n"
                f"Original lines: {start}-{end}; MCP line 1 = original line {start}\n"
                f"URL: {url}#L{start}-L{end}\n"
            )

        parts = project_document(f"codigo/theguildit-repos/{path}.md", text, footer)
        documents.extend(document for document, _, _ in parts)
        files.append(
            {
                "path": path,
                "blob": tree[path],
                "sha256": byte_sha,
                "license": "MIT",
                "license_path": license_path,
                "parts": [
                    {
                        "path": d.path,
                        "start_line": start,
                        "end_line": end,
                        "sha256": d.sha256,
                    }
                    for d, start, end in parts
                ],
            }
        )
    manifest = {
        "source": SOURCE,
        "revision": revision,
        "extractor": EXTRACTOR,
        "files": files,
    }
    return SourceSnapshot(SOURCE, revision, EXTRACTOR, tuple(documents), manifest)
