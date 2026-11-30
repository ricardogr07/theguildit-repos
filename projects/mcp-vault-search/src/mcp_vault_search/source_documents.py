"""Logical notes projected from immutable sources."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
from pathlib import PurePosixPath

NOTE_LIMIT = 20_000


@dataclass(frozen=True)
class Document:
    path: str
    content: str
    sha256: str


@dataclass(frozen=True)
class SourceSnapshot:
    source: str
    revision: str
    extractor: str
    documents: tuple[Document, ...]
    manifest: dict[str, object]


def project_document(
    path: str, text: str, footer: Callable[[int, int], str]
) -> tuple[tuple[Document, int, int], ...]:
    """Return readable parts with one-based inclusive source line ranges."""
    if "\x00" in text:
        raise ValueError(f"{path}: el texto contiene NUL")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()

    ranges = []
    start = 0
    size = 0
    for index, line in enumerate(lines):
        candidate_size = size + len(line) + (index > start)
        if candidate_size + 2 + len(footer(start + 1, index + 1)) > NOTE_LIMIT:
            if start == index:
                raise ValueError(
                    f"{path}: la línea {index + 1} excede el límite de lectura"
                )
            ranges.append((start, index))
            start, size = index, len(line)
            if size + 2 + len(footer(start + 1, index + 1)) > NOTE_LIMIT:
                raise ValueError(
                    f"{path}: la línea {index + 1} excede el límite de lectura"
                )
        else:
            size = candidate_size
    ranges.append((start, len(lines)))

    logical_path = PurePosixPath(path)
    parts = []
    for part, (start, end) in enumerate(ranges, 1):
        name = (
            str(logical_path.with_name(f"{logical_path.stem}.part-{part:04d}.md"))
            if len(ranges) > 1
            else path
        )
        content = "\n".join(lines[start:end]) + "\n\n" + footer(start + 1, end)
        document = Document(
            name, content, hashlib.sha256(content.encode("utf-8")).hexdigest()
        )
        parts.append((document, start + 1, end))
    return tuple(parts)
