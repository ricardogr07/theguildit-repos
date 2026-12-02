from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from functools import wraps
import json
import logging
import os
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from mcp_vault_search.persistent_notes import read_note as read_persistent_note
from mcp_vault_search.persistent_notes import search_notes as search_persistent_notes
from mcp_vault_search.semantic import MODEL_NAME, MODEL_REVISION, Chunk, build_index, semantic_search
from mcp_vault_search.vault import read_note as read_note_file
from mcp_vault_search.vault import search_notes as search_vault
from mcp_vault_search.vault import vault_root

if TYPE_CHECKING:
    from mcp_vault_search.storage import PostgresStore

logger = logging.getLogger(__name__)
mcp = MCPServer("mcp-vault-search")

# Lazy-loaded semantic index and embedder (cached across queries)
_semantic_index: list[Chunk] | None = None
_embedder = None
_semantic_initialization_lock = RLock()
_semantic_enabled = os.environ.get("VAULT_SEMANTIC") == "1"


def _uses_persistent_backend() -> bool:
    backend = os.environ.get("VAULT_BACKEND", "files")
    if backend not in {"files", "persistent"}:
        raise ToolError("VAULT_BACKEND debe ser files o persistent")
    return backend == "persistent"


def _required_storage_setting(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise ToolError(f"Falta configurar {name}")
    return value


@contextmanager
def _persistent_postgres() -> Iterator[PostgresStore]:
    dsn = _required_storage_setting("GUILDIT_POSTGRES_DSN")
    try:
        import psycopg
        from mcp_vault_search.storage import PostgresStore
    except ImportError as exc:
        raise ToolError("El backend persistente requiere instalar el extra storage") from exc

    connection_options = {}
    if os.getenv("VAULT_TRANSPORT", "stdio") == "http":
        from mcp_vault_search.http import HTTPSettings

        # Startup parameters override DSN defaults before any SQL can acquire a lock.
        statement_ms = max(1, int(min(HTTPSettings.from_env().timeout_seconds, 30) * 1000))
        lock_ms = min(statement_ms, 5000)
        connection_options["options"] = (
            f"-c statement_timeout={statement_ms} -c lock_timeout={lock_ms}"
        )
    try:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5, **connection_options) as connection:
            connection.read_only = True
            yield PostgresStore(connection)
    except psycopg.Error as exc:
        logger.warning("No se pudo consultar PostgreSQL (%s)", type(exc).__name__)
        raise ToolError("No se pudo consultar PostgreSQL; consulta los registros del servidor") from exc


def _search_persistent_semantic(query: str, limit: int) -> list[dict[str, object]]:
    url = _required_storage_setting("GUILDIT_QDRANT_URL")
    with _persistent_postgres() as postgres:
        from qdrant_client import QdrantClient
        from mcp_vault_search.persistent_semantic import search_semantic as rank_persistent
        from mcp_vault_search.storage import QdrantStore

        with closing(QdrantClient(url=url, api_key=os.getenv("GUILDIT_QDRANT_API_KEY"), timeout=5)) as client:
            qdrant = QdrantStore(
                client, os.getenv("GUILDIT_QDRANT_COLLECTION", "vault_chunks_minilm_v1")
            )
            return rank_persistent(postgres, qdrant, query, _get_embedder(), limit)


def configured_root() -> Path:
    return vault_root(os.environ.get("VAULT_PATH", "examples/vault"))


def _serialized_initialization(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        with _semantic_initialization_lock:
            return function(*args, **kwargs)
    return guarded


@_serialized_initialization
def _get_embedder():
    """Get or create embedder (cached across all queries)."""
    global _embedder
    if _embedder is not None:
        return _embedder

    try:
        import sentence_transformers
    except ImportError:
        raise ToolError("sentence-transformers not installed; install with --extra semantic")

    _embedder = sentence_transformers.SentenceTransformer(MODEL_NAME, revision=MODEL_REVISION, device="cpu")
    return _embedder


@_serialized_initialization
def _ensure_semantic_index():
    """Build semantic index on first use (in-memory only, no persistence)."""
    global _semantic_index
    if _semantic_index is not None:
        return _semantic_index

    embedder = _get_embedder()
    _semantic_index = build_index(configured_root(), embedder)
    return _semantic_index


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def search_notes(query: str, limit: int = 10) -> str:
    """Busca texto literal en notas Markdown del vault configurado."""
    try:
        if _uses_persistent_backend():
            with _persistent_postgres() as postgres:
                matches = search_persistent_notes(postgres, query, limit)
        else:
            matches = search_vault(configured_root(), query, limit)
    except (ValueError, OSError) as exc:
        raise ToolError(str(exc)) from exc
    return json.dumps(matches, ensure_ascii=False, indent=2)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def read_note(path: str) -> str:
    """Lee una nota Markdown usando una ruta relativa al vault configurado."""
    try:
        if _uses_persistent_backend():
            with _persistent_postgres() as postgres:
                return read_persistent_note(postgres, path)
        return read_note_file(configured_root(), path)
    except FileNotFoundError as exc:
        raise ToolError("La nota no existe") from exc
    except PermissionError as exc:
        raise ToolError("No hay permiso para leer la nota") from exc
    except (ValueError, OSError) as exc:
        raise ToolError(str(exc)) from exc


# Only register semantic search if explicitly enabled
if _semantic_enabled:
    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    def search_semantic(query: str, limit: int = 5) -> str:
        """Busca notas por similitud semántica usando embeddings."""
        if not query.strip():
            raise ToolError("La consulta no puede estar vacía")
        if limit < 1 or limit > 50:
            raise ToolError("limit debe estar entre 1 y 50")
        try:
            if _uses_persistent_backend():
                results = _search_persistent_semantic(query, limit)
            else:
                embedder = _get_embedder()
                index = _ensure_semantic_index()
                results = semantic_search(index, query, embedder, configured_root(), limit)
        except ToolError:
            raise
        except ValueError as exc:
            logger.warning("Datos inválidos durante búsqueda semántica: %s", exc)
            raise ToolError("Índice o embeddings semánticos inválidos; consulta los registros del servidor") from exc
        except Exception as exc:
            logger.exception("Error en búsqueda semántica")
            raise ToolError("Error interno en búsqueda semántica; consulta los registros del servidor") from exc

        return json.dumps(results, ensure_ascii=False, indent=2)


def main() -> None:
    transport = os.getenv("VAULT_TRANSPORT", "stdio")
    if transport == "stdio":
        mcp.run(transport="stdio")
    elif transport == "http":
        import uvicorn
        from mcp_vault_search.http import create_http_app

        uvicorn.run(
            create_http_app(mcp),
            host=os.getenv("VAULT_HTTP_HOST", "127.0.0.1"),
            port=int(os.getenv("VAULT_HTTP_PORT", "8765")),
            access_log=False,
        )
    else:
        raise ValueError("VAULT_TRANSPORT debe ser stdio o http")


if __name__ == "__main__":
    main()
