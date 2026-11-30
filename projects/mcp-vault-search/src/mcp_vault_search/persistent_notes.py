"""Read published logical documents without consulting an importer filesystem."""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .storage import PostgresStore


def _logical_path(path: str) -> str:
    # Catalog paths are case-sensitive POSIX strings on every server host.
    # Recognize both separator styles so Windows absolute/traversing requests
    # cannot become literal filenames after moving the service to Linux.
    requested = PureWindowsPath(path)
    if requested.drive or requested.root or requested.suffix.lower() != ".md":
        raise ValueError("La ruta debe ser relativa y apuntar a un archivo Markdown")
    parts: list[str] = []
    for part in requested.parts:
        if part == "..":
            if not parts:
                raise ValueError("La ruta sale del vault permitido")
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def _newlines(content: str) -> str:
    # Match TextIOWrapper's universal newlines, not str.splitlines' Unicode set.
    return content.replace("\r\n", "\n").replace("\r", "\n")


def read_note(postgres: PostgresStore, path: str, max_chars: int = 20_000) -> str:
    if max_chars < 1:
        raise ValueError("max_chars debe ser positivo")
    logical_path = _logical_path(path)
    with postgres.active_snapshot():
        document = postgres.active_document(logical_path)
        if document is None:
            raise FileNotFoundError(path)
        content = _newlines(document.content)
    if len(content) <= max_chars:
        return content
    return content[:max_chars] + "\n\n[contenido truncado]"


def search_notes(
    postgres: PostgresStore, query: str, limit: int = 10
) -> list[dict[str, object]]:
    term = query.strip().casefold()
    if not term:
        raise ValueError("La consulta no puede estar vacía")
    if limit < 1 or limit > 50:
        raise ValueError("limit debe estar entre 1 y 50")
    matches: list[dict[str, object]] = []
    with postgres.active_snapshot():
        for document in postgres.active_documents():
            for number, line in enumerate(_newlines(document.content).split("\n"), 1):
                if term in line.casefold():
                    matches.append(
                        {
                            "path": document.path,
                            "line": number,
                            "text": line.strip()[:500],
                        }
                    )
                    if len(matches) == limit:
                        return matches
    return matches
