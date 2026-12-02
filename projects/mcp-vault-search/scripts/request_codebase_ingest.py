"""Request one codebase deployment and wait for its exact publication receipt.

Uses only the runner's GitHub token; never connects to the ingestion service.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPOSITORY = "ricardogr07/theguildit-repos"
WORKFLOW = f"{REPOSITORY}/.github/workflows/reingest-codebase.yml@refs/heads/master"


class RequestError(ValueError):
    """A request was rejected, failed or did not receive a valid receipt."""


class ReceiptTimeout(RequestError):
    """The authenticated request can be picked up in the next demo window."""


def positive_integer(value: object, name: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise RequestError(f"Invalid {name}: expected a positive integer")
    return int(str(value))


def validate_context(env: dict[str, str]) -> tuple[str, int, int]:
    expected = {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REF": "refs/heads/master",
                "GITHUB_WORKFLOW_REF": WORKFLOW}
    for key, value in expected.items():
        if env.get(key) != value:
            raise RequestError(f"Ineligible runner context: {key}")
    event = env.get("GITHUB_EVENT_NAME")
    if event not in {"workflow_dispatch", "push"}:
        raise RequestError("Only workflow_dispatch and enabled push events are eligible")
    if event == "push" and env.get("MCP_CODEBASE_PUSH_ENABLED") != "true":
        raise RequestError("Push ingestion is disabled pending manual validation")
    sha = env.get("GITHUB_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RequestError("Invalid full event SHA")
    return (sha, positive_integer(env.get("GITHUB_RUN_ID"), "run ID"),
            positive_integer(env.get("GITHUB_RUN_ATTEMPT"), "run attempt"))


def deployment_body(sha: str, run_id: int, run_attempt: int, artifact_id: str,
                    artifact_digest: str, manifest: Path) -> dict:
    digest = artifact_digest.removeprefix("sha256:").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RequestError("Invalid upload-artifact digest")
    raw = manifest.read_bytes()
    document = json.loads(raw.decode("utf-8"))
    if not isinstance(document, dict) or document.get("revision") != sha:
        raise RequestError("Manifest revision does not match the event SHA")
    return {"ref": sha, "environment": "mcp-codebase-ingest", "auto_merge": False,
            "required_contexts": [], "production_environment": False,
            "transient_environment": False,
            "payload": {"schema": 1, "run_id": run_id, "run_attempt": run_attempt,
                        "artifact_id": positive_integer(artifact_id, "artifact ID"),
                        "artifact_sha256": digest,
                        "manifest_sha256": hashlib.sha256(raw).hexdigest()}}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubAPI:
    def __init__(self, token: str, *, base_url: str = "https://api.github.com"):
        if not token:
            raise RequestError("GITHUB_TOKEN is required")
        self.token = token
        self.base_url = f"{base_url}/repos/{REPOSITORY}/"
        self.opener = build_opener(NoRedirect())

    def request(self, method: str, path: str, body: dict | None = None,
                *, timeout: float = 20) -> object:
        request = Request(self.base_url + path, method=method,
                          data=None if body is None else json.dumps(body).encode("utf-8"),
                          headers={"Authorization": f"Bearer {self.token}",
                                   "Accept": "application/vnd.github+json",
                                   "X-GitHub-Api-Version": "2022-11-28",
                                   "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RequestError(f"GitHub {method} {path} returned HTTP {exc.code}; check token permissions and deployment configuration") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise RequestError(f"GitHub {method} {path} unavailable; check network and retry the workflow") from exc

    def get(self, path: str, *, timeout: float = 20) -> object:
        return self.request("GET", path, timeout=timeout)

    def post(self, path: str, body: dict) -> object:
        return self.request("POST", path, body)


def wait_for_receipt(api: GitHubAPI, deployment_id: int, sha: str, *,
                     timeout: float = 720, interval: float = 10) -> str:
    deadline = time.monotonic() + timeout
    path = f"deployments/{deployment_id}/statuses?per_page=1"
    while (remaining := deadline - time.monotonic()) > 0:
        statuses = api.get(path, timeout=min(20, remaining))
        if not isinstance(statuses, list):
            raise RequestError("Invalid deployment status response")
        if statuses:
            latest = statuses[0]
            if not isinstance(latest, dict):
                raise RequestError("Invalid deployment status response")
            state, description = latest.get("state"), latest.get("description", "")
            if state == "success":
                if not isinstance(description, str):
                    raise RequestError("Invalid publication receipt description")
                receipt = re.fullmatch(rf"published {sha} [0-9a-f]{{64}} [0-9]{{1,9}} [0-9]{{1,9}}", description)
                if receipt is None:
                    raise RequestError("Invalid publication receipt: expected the exact SHA and generation")
                return description
            if state == "inactive" and description == f"superseded {sha}":
                raise RequestError(f"Superseded {sha}: request the current master SHA")
            if state in {"failure", "error", "inactive"}:
                raise RequestError(f"Deployment {deployment_id} {state}: {description}")
        time.sleep(max(0, min(interval, deadline - time.monotonic())))
    raise ReceiptTimeout(f"No publication receipt for deployment {deployment_id} and SHA {sha} within {timeout:g}s")


def await_publication(api: GitHubAPI, deployment_id: int, sha: str) -> str:
    try:
        return wait_for_receipt(api, deployment_id, sha)
    except ReceiptTimeout:
        # Report timeout to Actions and leave the request for the next demo window.
        api.post(f"deployments/{deployment_id}/statuses", {
            "state": "queued",
            "description": f"deferred after receipt timeout {sha}",
            "auto_inactive": False,
        })
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    try:
        sha, run_id, attempt = validate_context(dict(os.environ))
        if args.validate_only:
            return
        if args.manifest is None:
            raise RequestError("--manifest is required")
        body = deployment_body(sha, run_id, attempt, os.environ.get("ARTIFACT_ID", ""),
                               os.environ.get("ARTIFACT_DIGEST", ""), args.manifest)
        api = GitHubAPI(os.environ.get("GITHUB_TOKEN", ""))
        deployment = api.post("deployments", body)
        if not isinstance(deployment, dict):
            raise RequestError("Invalid deployment creation response")
        deployment_id = positive_integer(deployment.get("id"), "deployment ID")
        if deployment.get("sha") != sha:
            raise RequestError("Created deployment does not match the event SHA")
        print(f"Waiting for deployment {deployment_id}, run {run_id}/{attempt}, SHA {sha}", flush=True)
        print(await_publication(api, deployment_id, sha))
    except (RequestError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Codebase ingestion request failed: {exc}\n")


if __name__ == "__main__":
    main()
