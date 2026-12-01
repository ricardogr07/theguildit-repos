"""Prepare and publish verified, source-isolated vault snapshots."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
import hashlib
import json
import logging
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import sys
from typing import TYPE_CHECKING
import unicodedata
import uuid

from .semantic import (
    MODEL_NAME,
    MODEL_REVISION,
    Embedder,
    _validated_unit_vector,
    content_chunks,
)
from .source_documents import Document, SourceSnapshot
from .vault import _is_link, _note_path

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .storage import PostgresStore, QdrantStore


@dataclass(frozen=True)
class ImportResult:
    source: str
    generation: str
    documents: int
    fragments: int
    embedded: int
    reused: int
    activated: bool


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()


def _scan(root: Path) -> list[Document]:
    root = root.expanduser().absolute()
    # Check each component before resolve, including a symlink/junction root.
    for part in (root, *root.parents):
        if _is_link(part):
            raise ValueError(f"Vault path contains a link: {part}")
    if not root.is_dir():
        raise ValueError(f"Vault is not a directory: {root}")
    root = root.resolve()
    documents = []
    names = set()

    def fail(error: OSError) -> None:
        raise error

    for directory, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        parent = Path(directory)
        for name in dirs:
            if _is_link(parent / name):
                raise ValueError(f"Vault contains a linked directory: {parent / name}")
        for name in files:
            if Path(name).suffix.lower() != ".md":
                continue
            path = parent / name
            relative = path.relative_to(root).as_posix()
            key = unicodedata.normalize("NFC", relative).casefold()
            if key in names:
                raise ValueError(f"Colliding vault paths: {relative}")
            names.add(key)
            target = _note_path(root, relative)
            if not stat.S_ISREG(target.stat().st_mode):
                raise ValueError(f"Not a regular file: {relative}")
            data = target.read_bytes()
            documents.append(
                Document(
                    relative, data.decode("utf-8"), hashlib.sha256(data).hexdigest()
                )
            )
    return sorted(documents, key=lambda document: document.path)


def _valid_vectors(points: Mapping[str, list[float]], ids: Iterable[str]) -> bool:
    if set(points) != set(ids):
        return False
    try:
        for vector in points.values():
            _validated_unit_vector(vector, context="Qdrant", expected_dim=384)
    except ValueError:
        return False
    return True


def _cleanup(source: str, postgres: PostgresStore, qdrant: QdrantStore) -> None:
    # Publication has committed already. Retain SQL rows until Qdrant deletion succeeds
    # so a later import can retry cleanup without claiming publication failed.
    try:
        for generation in postgres.inactive_generations(source):
            qdrant.delete_generation(source, generation)
            postgres.discard(source, generation)
    except Exception:
        logger.warning(
            "Published source %s; inactive cleanup will retry on next import",
            source,
            exc_info=True,
        )


def _validate_source(source: str) -> None:
    if not source.strip() or "\x00" in source:
        raise ValueError("source must be nonempty and contain no NUL")


def import_vault(
    root: Path,
    source: str,
    postgres: PostgresStore,
    qdrant: QdrantStore,
    embedder: Embedder,
    *,
    allow_empty: bool = False,
) -> ImportResult:
    """Capture a Markdown directory under its publication lock."""
    _validate_source(source)
    with postgres.source_lock(source):
        documents = _scan(root)
        if not documents and not allow_empty:
            raise ValueError("Empty vault requires --allow-empty")
        return _publish_locked(source, documents, postgres, qdrant, embedder)


def import_snapshot(
    snapshot: SourceSnapshot,
    postgres: PostgresStore,
    qdrant: QdrantStore,
    embedder: Embedder,
    *,
    allow_empty: bool = False,
    before_publish: Callable[[], None] | None = None,
) -> ImportResult:
    """Publish an immutable input through the vault's storage path.

    An optional authority check runs under the source lock immediately before
    activation, and before acknowledging an already active snapshot on replay.
    Raising from the check preserves the active generation.
    """
    _validate_source(snapshot.source)
    if not snapshot.revision or not snapshot.extractor:
        raise ValueError("Immutable snapshots require a revision and extractor")
    documents = sorted(snapshot.documents, key=lambda document: document.path)
    if not documents and not allow_empty:
        raise ValueError("Empty snapshot requires --allow-empty")

    names: set[str] = set()
    for document in documents:
        path = PurePosixPath(document.path)
        if (
            path.is_absolute()
            or PureWindowsPath(document.path).drive
            or any(part == ".." for part in path.parts)
            or str(path) != document.path
            or path.suffix.lower() != ".md"
            or "\\" in document.path
            or "\x00" in document.path
            or "\x00" in document.content
        ):
            raise ValueError(
                f"Invalid logical document path or content: {document.path!r}"
            )
        name = unicodedata.normalize("NFC", document.path).casefold()
        if name in names:
            raise ValueError(f"Colliding snapshot paths: {document.path}")
        names.add(name)
        if (
            hashlib.sha256(document.content.encode("utf-8")).hexdigest()
            != document.sha256
        ):
            raise ValueError(f"Snapshot document hash mismatch: {document.path}")

    with postgres.source_lock(snapshot.source):
        return _publish_locked(
            snapshot.source,
            documents,
            postgres,
            qdrant,
            embedder,
            source_revision=snapshot.revision,
            extractor=snapshot.extractor,
            before_publish=before_publish,
        )


def _publish_locked(
    source: str,
    documents: list[Document],
    postgres: PostgresStore,
    qdrant: QdrantStore,
    embedder: Embedder,
    *,
    source_revision: str | None = None,
    extractor: str | None = None,
    before_publish: Callable[[], None] | None = None,
) -> ImportResult:
    from .storage import Fragment

    tokenizer = getattr(embedder, "tokenizer", None)
    max_seq_length = getattr(embedder, "max_seq_length", 128)
    if not isinstance(max_seq_length, int) or max_seq_length < 1:
        raise ValueError("max_seq_length must be a positive integer")
    settings = {
        "model": MODEL_NAME,
        "revision": MODEL_REVISION,
        "device": "cpu",
        "dimensions": 384,
        "normalize": True,
        "pipeline": "source-slices-v1",
        "max_chars": 1000,
        "max_seq_length": max_seq_length,
        "tokenizer": tokenizer is not None,
    }
    document_hashes = [(d.path, d.sha256) for d in documents]
    revision = (
        source_revision if source_revision is not None else _digest(document_hashes)
    )
    if extractor is not None:
        settings["extractor"] = extractor
    identity = {"source": source, "revision": revision, "settings": settings}
    if source_revision is not None:
        identity["documents"] = document_hashes
    generation = _digest(identity)
    fragments = []
    for document in documents:
        for ordinal, (_, text, start, end, _) in enumerate(
            content_chunks(
                document.path,
                document.content,
                tokenizer=tokenizer,
                max_seq_length=max_seq_length,
            )
        ):
            identity = _digest(
                [source, generation, document.path, ordinal, text, start, end]
            )
            fragments.append(
                Fragment(
                    str(uuid.uuid5(uuid.NAMESPACE_URL, identity)),
                    document.path,
                    ordinal,
                    text,
                    start,
                    end,
                )
            )
    active = postgres.active_generation(source)
    previous_settings = postgres.settings(source, active) if active else None
    if previous_settings is not None and ("extractor" in previous_settings) != (
        extractor is not None
    ):
        raise ValueError("Source identity is already in use by a different input kind")
    qdrant.ensure_collection()
    old_fragments = postgres.fragments(source, active) if active else []
    old_vectors = qdrant.vectors(source, active) if active else {}
    if active and _valid_vectors(old_vectors, [f.id for f in old_fragments]):
        expected = [
            (f.path, f.ordinal, f.text, f.line_start, f.line_end) for f in fragments
        ]
        observed = [
            (f.path, f.ordinal, f.text, f.line_start, f.line_end) for f in old_fragments
        ]
        if (
            previous_settings == settings
            and (
                source_revision is None
                or postgres.revision(source, active) == source_revision
            )
            and postgres.documents(source, active) == documents
            and observed == expected
        ):
            if before_publish is not None:
                before_publish()
            _cleanup(source, postgres, qdrant)
            return ImportResult(
                source,
                active,
                len(documents),
                len(fragments),
                0,
                len(fragments),
                False,
            )
    reusable = {}
    if active and previous_settings == settings:
        for fragment in old_fragments:
            vector = old_vectors.get(fragment.id)
            if vector is not None and _valid_vectors(
                {fragment.id: vector}, [fragment.id]
            ):
                reusable[fragment.text] = vector
    # A damaged active snapshot is repaired under a different generation, never in place.
    if active == generation:
        generation = _digest([generation, "repair", active])
        fragments = [
            Fragment(
                str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        _digest(
                            [
                                source,
                                generation,
                                f.path,
                                f.ordinal,
                                f.text,
                                f.line_start,
                                f.line_end,
                            ]
                        ),
                    )
                ),
                f.path,
                f.ordinal,
                f.text,
                f.line_start,
                f.line_end,
            )
            for f in fragments
        ]
    missing = list(dict.fromkeys(f.text for f in fragments if f.text not in reusable))
    encoded = embedder.encode(missing, normalize_embeddings=True) if missing else []
    if len(encoded) != len(missing):
        raise ValueError("Model returned an incorrect vector count")
    fresh = {
        text: _validated_unit_vector(vector, context="Import", expected_dim=384)
        for text, vector in zip(missing, encoded, strict=True)
    }
    points = {
        f.id: reusable[f.text] if f.text in reusable else fresh[f.text]
        for f in fragments
    }
    postgres.stage(source, generation, revision, settings, documents, fragments)
    # Remove remnants of a failed candidate, including unexpected point IDs.
    qdrant.delete_generation(source, generation)
    qdrant.upsert(source, generation, points)
    stored = qdrant.vectors(source, generation)
    if not _valid_vectors(stored, points) or any(
        not all(
            math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
            for a, b in zip(points[key], stored[key], strict=True)
        )
        for key in points
    ):
        raise ValueError("Qdrant verification failed")
    if before_publish is not None:
        before_publish()
    postgres.activate(source, generation, active)
    _cleanup(source, postgres, qdrant)
    reused = sum(f.text in reusable for f in fragments)
    return ImportResult(
        source,
        generation,
        len(documents),
        len(fragments),
        len(missing),
        reused,
        True,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    vault = commands.add_parser("vault")
    vault.add_argument("path", type=Path)
    vault.add_argument("--source", default="vault")
    vault.add_argument("--allow-empty", action="store_true")
    wikipedia = commands.add_parser("wikipedia")
    wikipedia.add_argument("--language", choices=("es", "en"), required=True)
    wikipedia.add_argument(
        "--snapshot", type=Path, help="Offline MediaWiki API response"
    )
    codebase = commands.add_parser("codebase")
    codebase.add_argument("repo", type=Path)
    codebase.add_argument(
        "--sha", required=True, help="Full commit SHA from the local object tree"
    )
    codebase.add_argument("--manifest-only", action="store_true")
    codebase.add_argument("--allow-empty", action="store_true")
    deployments = commands.add_parser("codebase-deployments")
    tokens = deployments.add_mutually_exclusive_group(required=True)
    tokens.add_argument("--token-file", type=Path)
    tokens.add_argument("--token-stdin", action="store_true")
    deployments.add_argument("--max-deployments", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        snapshot = None
        deployment_api = None
        if args.command == "codebase-deployments":
            from .codebase_deployment import GitHubClient

            if not 1 <= args.max_deployments <= 100:
                raise ValueError("max-deployments must be between 1 and 100")
            if args.token_file:
                info = args.token_file.lstat()
                if not stat.S_ISREG(info.st_mode) or (
                    os.name != "nt" and info.st_mode & 0o077
                ):
                    raise ValueError("GitHub token requires a private regular file")
                with args.token_file.open(encoding="utf-8") as handle:
                    token = handle.read(16385)
            else:
                token = sys.stdin.read(16385)
            if len(token) > 16384:
                raise ValueError("GitHub token input exceeds size limit")
            deployment_api = GitHubClient(token.strip())
        if args.command == "wikipedia":
            from .wikipedia import load_wikipedia

            snapshot = load_wikipedia(args.language, args.snapshot)
        elif args.command == "codebase":
            from .codebase import load_codebase, manifest_bytes

            snapshot = load_codebase(args.repo, args.sha)
            if args.manifest_only:
                sys.stdout.buffer.write(manifest_bytes(snapshot))
                return

        import psycopg
        from qdrant_client import QdrantClient
        from .storage import PostgresStore, QdrantStore

        def load_model():
            from sentence_transformers import SentenceTransformer

            return SentenceTransformer(
                MODEL_NAME, revision=MODEL_REVISION, device="cpu"
            )

        if deployment_api is not None:
            from .codebase_deployment import LazyEmbedder

            model = LazyEmbedder(load_model)
        else:
            model = load_model()
        with psycopg.connect(
            os.environ["GUILDIT_POSTGRES_DSN"], autocommit=True
        ) as connection:
            with closing(
                QdrantClient(
                    url=os.environ["GUILDIT_QDRANT_URL"],
                    api_key=os.getenv("GUILDIT_QDRANT_API_KEY"),
                    timeout=30,
                )
            ) as client:
                postgres = PostgresStore(connection)
                qdrant = QdrantStore(
                    client,
                    os.getenv("GUILDIT_QDRANT_COLLECTION", "vault_chunks_minilm_v1"),
                )
                if deployment_api is not None:
                    from .codebase_deployment import consume_deployments

                    outcomes = consume_deployments(
                        deployment_api,
                        postgres,
                        qdrant,
                        model,
                        max_deployments=args.max_deployments,
                    )
                    print(json.dumps({"deployments": outcomes}))
                    if any(item["state"] == "retry" for item in outcomes):
                        parser.exit(1, "Deployment requests remain retryable\n")
                    return
                elif snapshot is None:
                    result = import_vault(
                        args.path,
                        args.source,
                        postgres,
                        qdrant,
                        model,
                        allow_empty=args.allow_empty,
                    )
                else:
                    result = import_snapshot(
                        snapshot,
                        postgres,
                        qdrant,
                        model,
                        allow_empty=getattr(args, "allow_empty", False),
                    )
        receipt = asdict(result)
        if snapshot is not None:
            receipt["revision"] = snapshot.revision
            receipt["manifest_sha256"] = _digest(snapshot.manifest)
        print(json.dumps(receipt))
    except (ImportError, KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"Import failed: {exc}\n")


if __name__ == "__main__":
    main()
