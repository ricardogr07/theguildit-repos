"""Consume bounded GitHub deployment requests using verified immutable Git objects.

No repository code is checked out or executed. Network calls use only the fixed
repository API and public Git origin; a receipt follows storage publication.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

from .codebase import SOURCE, load_codebase, manifest_bytes
from .ingest import _valid_vectors, import_snapshot

REPOSITORY = "ricardogr07/theguildit-repos"
ENVIRONMENT = "mcp-codebase-ingest"
WORKFLOW = ".github/workflows/reingest-codebase.yml"
API_ROOT = f"https://api.github.com/repos/{REPOSITORY}/"
ORIGIN = f"https://github.com/{REPOSITORY}.git"
MAX_ARCHIVE = 16 * 1024 * 1024
MAX_MANIFEST = 8 * 1024 * 1024


class Superseded(ValueError):
    """The requested SHA is no longer eligible for activation."""


class LazyEmbedder:
    """Load model weights only when an eligible snapshot reaches the importer."""

    def __init__(self, factory: Callable):
        self._factory = factory
        self._model = None

    def __getattr__(self, name):
        if self._model is None:
            self._model = self._factory()
        return getattr(self._model, name)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubClient:
    """Small bounded client. Credentials are never forwarded to artifact hosts."""

    def __init__(self, token: str):
        if not token.strip() or any(c in token for c in "\r\n\x00"):
            raise ValueError("Invalid GitHub installation token")
        self.token = token
        self.opener = build_opener(_NoRedirect())

    def _request(self, path: str, payload=None) -> bytes:
        url = API_ROOT + path
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
            },
        )
        with self.opener.open(request, timeout=30) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("GitHub response exceeds size limit")
        return raw

    def get(self, path: str):
        return json.loads(self._request(path))

    def status(self, deployment_id: int, state: str, description: str):
        self._request(
            f"deployments/{deployment_id}/statuses",
            {
                "state": state,
                "description": description,
                "auto_inactive": False,
                "environment": ENVIRONMENT,
            },
        )

    def download_artifact(self, artifact_id: int) -> bytes:
        url = API_ROOT + f"actions/artifacts/{artifact_id}/zip"
        for _ in range(5):
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
            ):
                raise ValueError("Artifact redirect requires an HTTPS host")
            headers = {}
            if parsed.hostname == "api.github.com" and parsed.port in (None, 443):
                headers["Authorization"] = f"Bearer {self.token}"
            try:
                with self.opener.open(
                    Request(url, headers=headers), timeout=30
                ) as response:
                    data = response.read(MAX_ARCHIVE + 1)
                if len(data) > MAX_ARCHIVE:
                    raise ValueError("Artifact exceeds size limit")
                return data
            except HTTPError as exc:
                if exc.code not in (301, 302, 303, 307, 308):
                    raise
                location = exc.headers.get("Location")
                exc.close()
                if not location:
                    raise ValueError("Artifact redirect has no destination") from None
                url = urljoin(url, location)
        raise ValueError("Too many artifact redirects")


def _positive_int(value) -> bool:
    return type(value) is int and value > 0


def validate_request(deployment: dict) -> dict:
    if not _positive_int(deployment.get("id")):
        raise ValueError("Invalid deployment ID")
    sha = deployment.get("sha", "")
    if (
        deployment.get("environment") != ENVIRONMENT
        or deployment.get("creator", {}).get("login") != "github-actions[bot]"
        or not isinstance(sha, str)
        or not re.fullmatch(r"[0-9a-f]{40}", sha)
        or deployment.get("ref") != sha
    ):
        raise ValueError("Deployment identity is not eligible")
    payload = deployment.get("payload")
    expected = {
        "schema",
        "run_id",
        "run_attempt",
        "artifact_id",
        "artifact_sha256",
        "manifest_sha256",
    }
    if (
        not isinstance(payload, dict)
        or set(payload) != expected
        or type(payload.get("schema")) is not int
        or payload["schema"] != 1
        or any(
            not _positive_int(payload.get(k))
            for k in ("run_id", "run_attempt", "artifact_id")
        )
        or any(
            not isinstance(payload.get(k), str)
            or not re.fullmatch(r"[0-9a-f]{64}", payload[k])
            for k in ("artifact_sha256", "manifest_sha256")
        )
    ):
        raise ValueError("Invalid deployment payload")
    return payload


def validate_run(
    run: dict, payload: dict, sha: str, *, allow_failed: bool = False
) -> None:
    conclusions = ("success", "failure", "timed_out") if allow_failed else ("success",)
    allowed_state = run.get("status") == "in_progress" or (
        run.get("status") == "completed" and run.get("conclusion") in conclusions
    )
    if (
        run.get("id") != payload["run_id"]
        or run.get("run_attempt") != payload["run_attempt"]
        or run.get("head_sha") != sha
        or run.get("head_branch") != "master"
        or run.get("path") != WORKFLOW
        or run.get("repository", {}).get("full_name") != REPOSITORY
        or run.get("event") not in ("push", "workflow_dispatch")
        or not allowed_state
    ):
        raise ValueError("Actions run is not eligible")


def verified_manifest(raw: bytes, payload: dict, artifact: dict) -> bytes:
    digest = hashlib.sha256(raw).hexdigest()
    if (
        len(raw) > MAX_ARCHIVE
        or digest != payload["artifact_sha256"]
        or artifact.get("digest") != "sha256:" + digest
    ):
        raise ValueError("Artifact SHA256 mismatch")
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            entries = archive.infolist()
            if (
                len(entries) != 1
                or entries[0].filename != "codebase-manifest.json"
                or entries[0].file_size > MAX_MANIFEST
                or entries[0].is_dir()
                or entries[0].flag_bits & 1
            ):
                raise ValueError("Artifact must contain one bounded manifest")
            with archive.open(entries[0]) as handle:
                manifest = handle.read(MAX_MANIFEST + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("Invalid artifact ZIP") from exc
    if (
        len(manifest) > MAX_MANIFEST
        or hashlib.sha256(manifest).hexdigest() != payload["manifest_sha256"]
    ):
        raise ValueError("Manifest SHA256 mismatch")
    return manifest


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        [
            "git",
            "--no-replace-objects",
            "-c",
            "core.hooksPath=/dev/null",
            "-C",
            str(repo),
            *args,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
        check=False,
        env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        },
    )
    if result.returncode:
        raise ValueError("Public Git object verification failed")
    return result.stdout.decode("utf-8").strip()


def fetch_repository(repo: Path) -> None:
    _git(repo, "init", "--bare")
    _git(repo, "remote", "add", "origin", ORIGIN)
    _git(
        repo,
        "fetch",
        "--no-tags",
        "origin",
        "+refs/heads/master:refs/remotes/origin/master",
    )


def local_head(repo: Path) -> str:
    return _git(repo, "rev-parse", "refs/remotes/origin/master")


def _branch_sha(api) -> str:
    sha = api.get("git/ref/heads/master").get("object", {}).get("sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid GitHub master SHA")
    return sha


def _consume(api, deployment, latest, postgres, qdrant, embedder):
    payload = validate_request(deployment)
    sha = deployment["sha"]
    run = api.get(f"actions/runs/{payload['run_id']}")
    failed = run.get("status") == "completed" and run.get("conclusion") in (
        "failure",
        "timed_out",
    )
    deferred = (
        latest.get("state") == "queued"
        and latest.get("description") == f"deferred after receipt timeout {sha}"
        and latest.get("creator", {}).get("login") == "github-actions[bot]"
    )
    recovery_only = failed and not deferred
    validate_run(run, payload, sha, allow_failed=failed)
    if _branch_sha(api) != sha:
        raise Superseded("master advanced")
    artifact = api.get(f"actions/artifacts/{payload['artifact_id']}")
    if (
        artifact.get("id") != payload["artifact_id"]
        or artifact.get("name") != f"mcp-codebase-manifest-{payload['run_attempt']}"
        or artifact.get("expired") is not False
        or artifact.get("workflow_run", {}).get("id") != payload["run_id"]
        or artifact.get("workflow_run", {}).get("head_sha") != sha
    ):
        raise ValueError("Artifact identity mismatch")
    manifest = verified_manifest(
        api.download_artifact(payload["artifact_id"]), payload, artifact
    )
    with TemporaryDirectory(prefix="guildit-codebase-") as temporary:
        repo = Path(temporary)
        fetch_repository(repo)
        if local_head(repo) != sha:
            if _branch_sha(api) != sha:
                raise Superseded("master advanced before fetch")
            raise ValueError("GitHub API and Git master have not converged")
        snapshot = load_codebase(repo, sha)
        if manifest_bytes(snapshot) != manifest:
            raise ValueError("Manifest does not match the local Git snapshot")

        def before_publish():
            # Called by import_snapshot under the C1 source lock, including replay.
            validate_run(
                api.get(f"actions/runs/{payload['run_id']}"),
                payload,
                sha,
                allow_failed=recovery_only or deferred,
            )
            if _branch_sha(api) != sha or local_head(repo) != sha:
                raise Superseded("master advanced before publication")
            active = postgres.active_generation(SOURCE)
            if active:
                previous = postgres.revision(SOURCE, active)
                if previous != sha:
                    if not re.fullmatch(r"[0-9a-f]{40}", previous):
                        raise ValueError("Active codebase revision is not a commit SHA")
                    _git(repo, "merge-base", "--is-ancestor", previous, sha)

        if recovery_only:
            # The workflow may have timed out waiting for a lost success POST.
            # Its failed run can attest an existing publication, never create one.
            with postgres.source_lock(SOURCE):
                before_publish()
                generation = postgres.active_generation(SOURCE)
                if (
                    not generation
                    or postgres.revision(SOURCE, generation) != sha
                    or (postgres.settings(SOURCE, generation) or {}).get("extractor")
                    != snapshot.extractor
                    or postgres.documents(SOURCE, generation)
                    != sorted(snapshot.documents, key=lambda document: document.path)
                ):
                    raise ValueError("Failed run has no matching active publication")
                fragments = postgres.fragments(SOURCE, generation)
                if not _valid_vectors(qdrant.vectors(SOURCE, generation), [f.id for f in fragments]):
                    raise ValueError("Existing publication has unverified points")
                document_count, fragment_count = len(snapshot.documents), len(fragments)
        else:
            result = import_snapshot(
                snapshot, postgres, qdrant, embedder, before_publish=before_publish
            )
            generation = result.generation
            document_count, fragment_count = result.documents, result.fragments
    description = f"published {sha} {generation} {document_count} {fragment_count}"
    api.status(deployment["id"], "success", description)
    return {
        "id": deployment["id"],
        "state": "success",
        "sha": sha,
        "generation": generation,
        "documents": document_count,
        "fragments": fragment_count,
    }


def consume_deployments(
    api, postgres, qdrant, embedder, *, max_deployments: int = 20
) -> list[dict]:
    """One bounded poll; transient failures remain retryable on the next poll."""
    if type(max_deployments) is not int or not 1 <= max_deployments <= 100:
        raise ValueError("max_deployments must be between 1 and 100")
    deployments = api.get(
        f"deployments?environment={ENVIRONMENT}&per_page={max_deployments}"
    )
    if not isinstance(deployments, list):
        raise ValueError("Expected GitHub deployment list")
    outcomes = []
    for deployment in deployments[:max_deployments]:
        deployment_id = deployment.get("id") if isinstance(deployment, dict) else None
        try:
            validate_request(deployment)
            statuses = api.get(f"deployments/{deployment_id}/statuses?per_page=1")
            if not isinstance(statuses, list):
                raise ValueError("Invalid deployment statuses")
            latest = statuses[0] if statuses else {}
            if latest.get("state") in ("success", "inactive"):
                continue
            outcomes.append(_consume(api, deployment, latest, postgres, qdrant, embedder))
        except Superseded:
            try:
                api.status(deployment_id, "inactive", f"superseded {deployment['sha']}")
                outcomes.append({"id": deployment_id, "state": "inactive"})
            except Exception:
                outcomes.append({"id": deployment_id, "state": "retry"})
        except Exception:
            # Do not emit terminal success or expose tokens/redirect query strings.
            # A failed receipt is retried against the active SHA without embeddings.
            outcomes.append({"id": deployment_id, "state": "retry"})
    return outcomes
