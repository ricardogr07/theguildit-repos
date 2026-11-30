from __future__ import annotations

import hashlib
import logging
import math
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from .vault import _note_path, markdown_files, vault_root


logger = logging.getLogger(__name__)
MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"


class Embedder(Protocol):
    def encode(self, texts: Sequence[str], *, normalize_embeddings: bool) -> Sequence[Sequence[float]]: ...


@dataclass(frozen=True)
class Chunk:
    path: str
    text: str
    vector: list[float]
    start_line: int = 0
    end_line: int = 0
    note_hash: str = ""  # SHA-256 hash of full note; same for all chunks from note


def _validated_unit_vector(values, *, context: str, expected_dim: int | None = None) -> list[float]:
    """Validate model output before using a dot product as cosine similarity."""
    try:
        vector = [float(value) for value in values]
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{context}: el embedding debe contener números") from exc
    if not vector:
        raise ValueError(f"{context}: el embedding está vacío")
    if expected_dim is not None and len(vector) != expected_dim:
        raise ValueError(f"{context}: dimensión incompatible ({len(vector)} != {expected_dim})")
    if not all(math.isfinite(value) for value in vector):
        raise ValueError(f"{context}: el embedding contiene valores no finitos")
    norm = math.hypot(*vector)
    if not math.isfinite(norm) or not math.isclose(norm, 1.0, rel_tol=1e-3, abs_tol=1e-3):
        raise ValueError(f"{context}: el embedding no está normalizado (norma L2 != 1)")
    return vector


def _split_paragraph(paragraph: str, max_chars: int) -> list[str]:
    """Split at whitespace when possible, retaining the exact source text."""
    result = []
    position = 0
    while position < len(paragraph):
        end = min(position + max_chars, len(paragraph))
        if end < len(paragraph):
            boundary = max(paragraph.rfind(space, position, end) for space in " \t\r\n")
            if boundary > position:
                end = boundary + 1
        result.append(paragraph[position:end])
        position = end
    return result


def _split_by_tokens(text: str, tokenizer, max_tokens: int) -> list[str]:
    """Retain source slices whose encoded length includes special tokens."""
    if tokenizer is None:
        return _split_paragraph(text, max_tokens * 4)
    result = []
    position = 0
    while position < len(text):
        if len(tokenizer.encode(text[position:])) <= max_tokens:
            result.append(text[position:])
            break

        left, right = position, len(text)
        end = position
        while left < right:
            middle = (left + right + 1) // 2
            if len(tokenizer.encode(text[position:middle])) <= max_tokens:
                end = middle
                left = middle
            else:
                right = middle - 1

        boundary = max(text.rfind(space, position, end) for space in " \t\r\n")
        if boundary > position:
            end = boundary + 1
            content_end = position + len(text[position:end].rstrip(" \t"))
            if content_end > position:
                end = content_end
        # A different prefix boundary can tokenize differently. Verify the slice.
        while end > position and len(tokenizer.encode(text[position:end])) > max_tokens:
            end -= 1
        if end == position:
            raise ValueError("El límite de tokens no permite representar el texto")
        result.append(text[position:end])
        position = end
    return result


def _compute_content_hash(text: str) -> str:
    """Hash the full decoded UTF-8 content, including whitespace and line endings."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _validate_chunk_limits(max_chars: int, max_seq_length: int) -> None:
    if max_chars < 100:
        raise ValueError("max_chars debe ser al menos 100")
    if max_seq_length < 1:
        raise ValueError("max_seq_length debe ser positivo")


def content_chunks(
    content: str, max_chars: int = 1_000, tokenizer=None, max_seq_length: int = 128,
) -> list[tuple[str, int, int]]:
    """Split one decoded note, keeping the original text and inclusive line ranges."""
    _validate_chunk_limits(max_chars, max_seq_length)
    line_starts = []
    paragraphs = []
    paragraph_start = None
    offset = 0
    for line in content.splitlines(keepends=True):
        line_starts.append(offset)
        if line.strip():
            if paragraph_start is None:
                paragraph_start = offset
        elif paragraph_start is not None:
            paragraphs.append((paragraph_start, offset))
            paragraph_start = None
        offset += len(line)
    if paragraph_start is not None:
        paragraphs.append((paragraph_start, len(content)))

    spans = []
    chunk_start = None
    chunk_end = 0
    for start, end in paragraphs:
        position = start
        for paragraph_piece in _split_paragraph(content[start:end], max_chars):
            pieces = [paragraph_piece]
            if tokenizer is not None:
                pieces = _split_by_tokens(paragraph_piece, tokenizer, max_seq_length)
            for piece in pieces:
                piece_end = position + len(piece)
                if chunk_start is not None:
                    candidate = content[chunk_start:piece_end]
                    fits = len(candidate) <= max_chars
                    if tokenizer is not None:
                        fits = fits and len(tokenizer.encode(candidate)) <= max_seq_length
                    if not fits:
                        spans.append((chunk_start, chunk_end))
                        chunk_start = None
                if chunk_start is None:
                    chunk_start = position
                chunk_end = piece_end
                position = piece_end
    if chunk_start is not None:
        spans.append((chunk_start, chunk_end))

    return [
        (content[start:end], bisect_right(line_starts, start), bisect_right(line_starts, end - 1))
        for start, end in spans
    ]


def note_chunks(root: Path, max_chars: int = 1_000, tokenizer=None, max_seq_length: int = 128) -> list[tuple[str, str, int, int, str]]:
    """Return source slices with inclusive, one-based line ranges and a note hash."""
    _validate_chunk_limits(max_chars, max_seq_length)

    root = vault_root(root)
    chunks: list[tuple[str, str, int, int, str]] = []
    for path in markdown_files(root):
        relative_path = path.relative_to(root).as_posix()
        try:
            target = _note_path(root, relative_path)
            content = target.read_bytes().decode("utf-8")
        except (OSError, UnicodeError, ValueError) as exc:
            logger.warning("Se omite nota %s: %s", relative_path, exc)
            continue

        note_hash = _compute_content_hash(content)
        for text, first, last in content_chunks(content, max_chars, tokenizer, max_seq_length):
            chunks.append((relative_path, text, first, last, note_hash))
    return chunks


def build_index(root: Path, embedder: Embedder) -> list[Chunk]:
    """Build in-memory index from vault. Returns chunks without persistence."""
    # Extract tokenizer and max_seq_length from embedder for token-aware chunking
    tokenizer = None
    max_seq_length = 128  # sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 default

    if hasattr(embedder, 'tokenizer'):
        tokenizer = embedder.tokenizer
    if hasattr(embedder, 'max_seq_length'):
        max_seq_length = embedder.max_seq_length

    source = note_chunks(root, tokenizer=tokenizer, max_seq_length=max_seq_length)
    if not source:
        raise ValueError("No chunks found in vault")
    return encode_chunks(source, embedder)


def encode_chunks(source: list[tuple[str, str, int, int, str]], embedder: Embedder) -> list[Chunk]:
    """Embed source slices and validate the batch before making it available."""
    if not source:
        return []
    texts = [text for _, text, _, _, _ in source]
    vectors = embedder.encode(texts, normalize_embeddings=True)
    try:
        count = len(vectors)
    except TypeError as exc:
        raise ValueError("El modelo no devolvió un lote de embeddings válido") from exc
    if count != len(source):
        raise ValueError(f"El modelo devolvió {count} vectores para {len(source)} fragmentos")

    chunks = []
    dimensions = None
    for (path, text, start_line, end_line, note_hash), vector in zip(source, vectors, strict=True):
        normalized = _validated_unit_vector(vector, context=f"Índice {path}", expected_dim=dimensions)
        if dimensions is None:
            dimensions = len(normalized)
        chunks.append(Chunk(
            path=path,
            text=text,
            vector=normalized,
            start_line=start_line,
            end_line=end_line,
            note_hash=note_hash,
        ))
    return chunks


def semantic_search(chunks: Sequence[Chunk], query: str, embedder: Embedder, vault_root_path: Path, limit: int = 5) -> list[dict[str, object]]:
    """Search chunks by similarity, validating freshness and vault access."""
    if not query.strip():
        raise ValueError("La consulta no puede estar vacía")
    if limit < 1 or limit > 50:
        raise ValueError("limit debe estar entre 1 y 50")

    if not chunks:
        raise ValueError("El índice semántico está vacío")
    vault_root_path = vault_root(vault_root_path)
    query_embeddings = embedder.encode([query], normalize_embeddings=True)
    try:
        query_count = len(query_embeddings)
    except TypeError as exc:
        raise ValueError("El modelo no devolvió un embedding de consulta válido") from exc
    if query_count != 1:
        raise ValueError("El modelo debe devolver exactamente un embedding de consulta")
    query_vector = _validated_unit_vector(query_embeddings[0], context="Consulta")
    scored = []
    for chunk in chunks:
        vector = _validated_unit_vector(chunk.vector, context=f"Índice {chunk.path}", expected_dim=len(query_vector))
        scored.append((sum(a * b for a, b in zip(vector, query_vector, strict=True)), chunk))

    results = []
    note_validity: dict[str, bool] = {}  # Cache: path -> is_valid (True/False)

    for score, chunk in sorted(scored, key=lambda item: item[0], reverse=True):
        # Check validity cache; validate once per note per query
        if chunk.path not in note_validity:
            try:
                # Apply vault access rules (same as search_notes/read_note)
                note_path = _note_path(vault_root_path, chunk.path)
                current_content = note_path.read_bytes().decode("utf-8")
                # Validate freshness: compare hash of full note
                is_valid = _compute_content_hash(current_content) == chunk.note_hash
                note_validity[chunk.path] = is_valid
            except (OSError, UnicodeError, ValueError):
                note_validity[chunk.path] = False  # Mark as invalid

        # Skip all chunks from invalid notes
        if not note_validity[chunk.path]:
            continue

        # If we reach here, note passed validation; include this chunk
        results.append({
            "path": chunk.path,
            "text": chunk.text[:500],
            "score": round(float(score), 4),
            "line_start": chunk.start_line,
            "line_end": chunk.end_line,
        })

        if len(results) == limit:
            break

    return results
