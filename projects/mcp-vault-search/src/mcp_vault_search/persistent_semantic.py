"""Exact semantic ranking of fragments from one protected published snapshot."""

import math

from qdrant_client import models

from .semantic import Embedder, _validated_unit_vector
from .storage import PostgresStore, QdrantStore


def search_semantic(
    postgres: PostgresStore,
    qdrant: QdrantStore,
    query: str,
    embedder: Embedder,
    limit: int = 5,
) -> list[dict[str, object]]:
    if not query.strip():
        raise ValueError("La consulta no puede estar vacía")
    if limit < 1 or limit > 50:
        raise ValueError("limit debe estar entre 1 y 50")

    # Model inference must not delay publication while holding its shared lock.
    embeddings = embedder.encode([query], normalize_embeddings=True)
    try:
        count = len(embeddings)
    except TypeError as exc:
        raise ValueError(
            "El modelo no devolvió un embedding de consulta válido"
        ) from exc
    if count != 1:
        raise ValueError("El modelo debe devolver exactamente un embedding de consulta")
    vector = _validated_unit_vector(embeddings[0], context="Consulta", expected_dim=384)

    with postgres.active_snapshot() as active:
        if not active:
            raise ValueError("El índice semántico está vacío")
        query_filter = models.Filter(
            should=[
                models.Filter(
                    must=[
                        models.FieldCondition(
                            key="source", match=models.MatchValue(value=source)
                        ),
                        models.FieldCondition(
                            key="generation", match=models.MatchValue(value=generation)
                        ),
                    ]
                )
                for source, generation in sorted(active.items())
            ]
        )
        requested = limit + 1
        while True:
            points = qdrant.client.query_points(
                collection_name=qdrant.collection,
                query=vector,
                query_filter=query_filter,
                search_params=models.SearchParams(exact=True),
                limit=requested,
                with_payload=["source", "generation"],
                with_vectors=False,
            ).points
            if not points:
                raise ValueError("El índice semántico está vacío")
            if any(not math.isfinite(point.score) for point in points):
                raise ValueError("Qdrant devolvió una puntuación no finita")
            # Fetch a sentinel beyond the cutoff; Qdrant's order within ties is
            # unspecified, so every member of the boundary tie must be hydrated.
            points = sorted(points, key=lambda point: point.score, reverse=True)
            if len(points) < requested or (
                len(points) > limit and points[-1].score < points[limit - 1].score
            ):
                break
            requested *= 2

        cutoff = points[min(limit, len(points)) - 1].score
        candidates = [point for point in points if point.score >= cutoff]
        grouped: dict[tuple[str, str], dict[str, float]] = {}
        seen = set()
        for point in candidates:
            payload = point.payload or {}
            source, generation = payload.get("source"), payload.get("generation")
            if (
                not isinstance(source, str)
                or not isinstance(generation, str)
                or active.get(source) != generation
            ):
                raise ValueError(
                    "Qdrant devolvió una generación fuera del snapshot activo"
                )
            point_id = str(point.id)
            if point_id in seen:
                raise ValueError("Qdrant devolvió IDs de fragmentos duplicados")
            seen.add(point_id)
            grouped.setdefault((source, generation), {})[point_id] = point.score

        ranked = []
        for (source, generation), scores in grouped.items():
            fragments = postgres.fragments(source, generation, ids=set(scores))
            ids = [fragment.id for fragment in fragments]
            if len(ids) != len(set(ids)) or set(ids) != set(scores):
                raise ValueError(
                    "Los fragmentos SQL no coinciden con los IDs de Qdrant"
                )
            ranked.extend((scores[fragment.id], fragment) for fragment in fragments)
        ranked.sort(key=lambda item: (-item[0], item[1].path, item[1].ordinal))
        return [
            {
                "path": fragment.path,
                "text": fragment.text[:500],
                "score": round(float(score), 4),
                "line_start": fragment.line_start,
                "line_end": fragment.line_end,
            }
            for score, fragment in ranked[:limit]
        ]
