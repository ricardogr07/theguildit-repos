"""Generation storage; callers hold a source lock throughout publication and cleanup."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import math
from typing import Any, Collection, Iterator, Mapping, Sequence

from psycopg import Connection
from uuid import UUID

from qdrant_client import QdrantClient

from psycopg.types.json import Jsonb
from qdrant_client import models
from qdrant_client.http.exceptions import UnexpectedResponse

from .source_documents import Document as Document

PUBLICATION_LOCK = 716307312581
SOURCE_NAMESPACE = 1347638356


@dataclass(frozen=True)
class Fragment:
    id: str
    path: str
    ordinal: int
    text: str
    line_start: int
    line_end: int


class PostgresStore:
    def __init__(self, connection: Connection) -> None:
        if not connection.autocommit:
            raise ValueError("Storage requires a dedicated autocommit connection")
        self.connection = connection

    @contextmanager
    def source_lock(self, source: str) -> Iterator[None]:
        key = int.from_bytes(
            hashlib.sha256(source.encode()).digest()[:4], "big", signed=True
        )
        self.connection.execute(
            "SELECT pg_advisory_lock(%s, %s)", (SOURCE_NAMESPACE, key)
        )
        try:
            yield
        finally:
            self.connection.execute(
                "SELECT pg_advisory_unlock(%s, %s)", (SOURCE_NAMESPACE, key)
            )

    def active_generation(self, source: str) -> str | None:
        row = self.connection.execute(
            "SELECT generation FROM active_generations WHERE source=%s", (source,)
        ).fetchone()
        return row[0] if row else None

    def settings(self, source: str, generation: str) -> dict[str, Any]:
        row = self.connection.execute(
            "SELECT settings FROM generations WHERE source=%s AND generation=%s",
            (source, generation),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown generation")
        return row[0]

    def revision(self, source: str, generation: str) -> str:
        row = self.connection.execute(
            "SELECT revision FROM generations WHERE source=%s AND generation=%s",
            (source, generation),
        ).fetchone()
        if row is None:
            raise ValueError("Unknown generation")
        return row[0]

    def stage(
        self,
        source: str,
        generation: str,
        revision: str,
        settings: dict[str, Any],
        documents: Sequence[Document],
        fragments: Sequence[Fragment],
    ) -> None:
        documents = sorted(documents, key=lambda d: d.path)
        fragments = sorted(fragments, key=lambda f: (f.path, f.ordinal))
        with self.connection.transaction():
            row = self.connection.execute(
                "SELECT revision, settings FROM generations "
                "WHERE source=%s AND generation=%s",
                (source, generation),
            ).fetchone()
            if row is not None:
                if (
                    row != (revision, settings)
                    or self.documents(source, generation) != documents
                    or self.fragments(source, generation) != fragments
                ):
                    raise ValueError("Generation is immutable")
                return
            self.connection.execute(
                "INSERT INTO generations VALUES (%s,%s,%s,%s)",
                (source, generation, revision, Jsonb(settings)),
            )
            with self.connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO documents VALUES (%s,%s,%s,%s,%s)",
                    [
                        (source, generation, d.path, d.content, d.sha256)
                        for d in documents
                    ],
                )
                cursor.executemany(
                    "INSERT INTO fragments VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    [
                        (
                            source,
                            generation,
                            f.id,
                            f.path,
                            f.ordinal,
                            f.text,
                            f.line_start,
                            f.line_end,
                        )
                        for f in fragments
                    ],
                )

    def documents(self, source: str, generation: str) -> list[Document]:
        return [
            Document(*r)
            for r in self.connection.execute(
                "SELECT path, content, sha256 FROM documents "
                "WHERE source=%s AND generation=%s "
                'ORDER BY path COLLATE "C"',
                (source, generation),
            )
        ]

    def active_document(self, path: str) -> Document | None:
        """Read one published document; caller holds active_snapshot."""
        row = self.connection.execute(
            "SELECT d.path, d.content, d.sha256 FROM documents d "
            "JOIN active_generations a ON a.source=d.source "
            "AND a.generation=d.generation WHERE d.path=%s",
            (path,),
        ).fetchone()
        return Document(*row) if row is not None else None

    def active_documents(self) -> Iterator[Document]:
        """Scan published documents in catalog order under active_snapshot."""
        for row in self.connection.execute(
            "SELECT d.path, d.content, d.sha256 FROM documents d "
            "JOIN active_generations a ON a.source=d.source "
            'AND a.generation=d.generation ORDER BY d.path COLLATE "C"'
        ):
            yield Document(*row)

    def fragments(
        self, source: str, generation: str, *, ids: Collection[str] | None = None
    ) -> list[Fragment]:
        if ids is not None and not ids:
            return []
        selection = "" if ids is None else "AND id=ANY(%s::uuid[]) "
        parameters = (
            (source, generation) if ids is None else (source, generation, list(ids))
        )
        return [
            Fragment(str(r[0]), *r[1:])
            for r in self.connection.execute(
                "SELECT id, path, ordinal, text, line_start, line_end FROM fragments "
                "WHERE source=%s AND generation=%s "
                + selection
                + 'ORDER BY path COLLATE "C", ordinal',
                parameters,
            )
        ]

    def activate(
        self, source: str, generation: str, expected_previous: str | None
    ) -> None:
        with self.connection.transaction():
            self.connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self.connection.execute(
                "SELECT pg_advisory_xact_lock(%s)", (PUBLICATION_LOCK,)
            )
            if self.active_generation(source) != expected_previous:
                raise ValueError("Active generation changed")
            collision = self.connection.execute(
                """SELECT 1 FROM documents candidate
                JOIN documents published
                  ON published.path=candidate.path
                 AND published.source<>candidate.source
                JOIN active_generations active
                  ON active.source=published.source
                 AND active.generation=published.generation
                WHERE candidate.source=%s AND candidate.generation=%s LIMIT 1""",
                (source, generation),
            ).fetchone()
            if collision:
                raise ValueError("Document path collides with another active source")
            self.connection.execute(
                """INSERT INTO active_generations VALUES (%s,%s)
                ON CONFLICT (source) DO UPDATE SET generation=EXCLUDED.generation""",
                (source, generation),
            )

    @contextmanager
    def active_snapshot(self) -> Iterator[dict[str, str]]:
        with self.connection.transaction():
            self.connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self.connection.execute(
                "SELECT pg_advisory_xact_lock_shared(%s)", (PUBLICATION_LOCK,)
            )
            yield dict(
                self.connection.execute(
                    "SELECT source,generation FROM active_generations"
                ).fetchall()
            )

    def inactive_generations(self, source: str) -> list[str]:
        return [
            r[0]
            for r in self.connection.execute(
                """SELECT generation FROM generations g WHERE source=%s
                AND NOT EXISTS (
                    SELECT 1 FROM active_generations a
                    WHERE a.source=g.source AND a.generation=g.generation
                )
                ORDER BY generation""",
                (source,),
            )
        ]

    def discard(self, source: str, generation: str) -> None:
        with self.connection.transaction():
            self.connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self.connection.execute(
                "SELECT pg_advisory_xact_lock(%s)", (PUBLICATION_LOCK,)
            )
            if self.active_generation(source) == generation:
                raise ValueError("Cannot discard active generation")
            self.connection.execute(
                "DELETE FROM generations WHERE source=%s AND generation=%s",
                (source, generation),
            )


class QdrantStore:
    def __init__(
        self, client: QdrantClient, collection: str = "vault_chunks_minilm_v1"
    ) -> None:
        self.client = client
        self.collection = collection

    def ensure_collection(self) -> None:
        if not self.client.collection_exists(self.collection):
            try:
                self.client.create_collection(
                    self.collection,
                    vectors_config=models.VectorParams(
                        size=384, distance=models.Distance.COSINE
                    ),
                )
            except UnexpectedResponse as error:
                # A concurrent creator may have won; only accept a real collection.
                if error.status_code != 409 or not self.client.collection_exists(
                    self.collection
                ):
                    raise
        config = self.client.get_collection(self.collection).config.params.vectors
        if (
            not isinstance(config, models.VectorParams)
            or config.size != 384
            or config.distance != models.Distance.COSINE
        ):
            raise ValueError("Collection must use one 384-dimensional Cosine vector")

    @staticmethod
    def _filter(source: str, generation: str) -> models.Filter:
        return models.Filter(
            must=[
                models.FieldCondition(
                    key="source", match=models.MatchValue(value=source)
                ),
                models.FieldCondition(
                    key="generation", match=models.MatchValue(value=generation)
                ),
            ]
        )

    def upsert(
        self, source: str, generation: str, points: Mapping[str, list[float]]
    ) -> None:
        prepared = []
        for id, vector in points.items():
            if str(UUID(id)) != id:
                raise ValueError("Point IDs must be canonical UUIDs")
            if (
                len(vector) != 384
                or not all(math.isfinite(v) for v in vector)
                or not math.isclose(sum(v * v for v in vector), 1.0, abs_tol=1e-4)
            ):
                raise ValueError("Expected finite unit vectors of dimension 384")
            prepared.append(
                models.PointStruct(
                    id=id,
                    vector=vector,
                    payload={"source": source, "generation": generation},
                )
            )
        for start in range(0, len(prepared), 128):
            self.client.upsert(
                self.collection, prepared[start : start + 128], wait=True
            )

    def vectors(self, source: str, generation: str) -> dict[str, list[float]]:
        result = {}
        offset = None
        while True:
            records, offset = self.client.scroll(
                self.collection,
                scroll_filter=self._filter(source, generation),
                limit=128,
                offset=offset,
                with_vectors=True,
                with_payload=False,
            )
            for record in records:
                if not isinstance(record.vector, list):
                    raise ValueError("Expected unnamed vectors")
                result[str(record.id)] = record.vector
            if offset is None:
                return result

    def delete_generation(self, source: str, generation: str) -> None:
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(
                filter=self._filter(source, generation)
            ),
            wait=True,
        )
