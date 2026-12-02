"""Linux demo host entry point for the GitHub App-backed one-shot importer."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

PROJECT = Path("/opt/guildit-demo/current/projects/mcp-vault-search")
KEY = Path("/srv/guildit-demo/secrets/github-app.pem")
WORKER = "guildit-demo-codebase-poll"
LABEL = "org.theguildit.job=codebase-poll"
COMPOSE = (
    "docker", "compose", "--project-name", "guildit-demo",
    "--project-directory", str(PROJECT), "--env-file", "/opt/guildit-demo/runtime.env",
    "-f", str(PROJECT / "compose.demo.yaml"),
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def app_jwt(app_id: str, key: Path, *, now: int) -> str:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", app_id):
        raise ValueError("Invalid GitHub App ID")
    header = b64(b'{"alg":"RS256","typ":"JWT"}')
    claims = b64(json.dumps({"iss": app_id, "iat": now - 60, "exp": now + 540}).encode("ascii"))
    to_sign = f"{header}.{claims}"
    result = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key)],
        input=to_sign.encode("ascii"), capture_output=True, timeout=10, check=True,
    )
    return f"{to_sign}.{b64(result.stdout)}"


def scoped_token(installation: str, jwt: str) -> str:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", installation):
        raise ValueError("Invalid GitHub App installation ID")
    request = Request(
        f"https://api.github.com/app/installations/{installation}/access_tokens",
        method="POST",
        headers={
            "Authorization": f"Bearer {jwt}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        data=json.dumps({
            "repositories": ["theguildit-repos"],
            "permissions": {"actions": "read", "contents": "read", "deployments": "write"},
        }).encode("ascii"),
    )
    with build_opener(NoRedirect).open(request, timeout=20) as response:
        data = response.read(1_048_577)
    if len(data) > 1_048_576:
        raise ValueError("GitHub App token response exceeds the size limit")
    token = json.loads(data).get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{20,512}", token):
        raise ValueError("Invalid GitHub App installation token response")
    return token


def remove_orphan() -> None:
    container = subprocess.run(
        ["docker", "container", "inspect", "--format",
         '{{ index .Config.Labels "org.theguildit.job" }}', WORKER],
        text=True, capture_output=True, timeout=15, check=False,
    )
    if container.returncode != 0:
        return
    if container.stdout.strip() != "codebase-poll":
        raise ValueError("The codebase worker container name belongs to another service")
    subprocess.run(["docker", "rm", "-f", WORKER], capture_output=True, timeout=30, check=True)


def import_once(token: str) -> None:
    remove_orphan()
    try:
        subprocess.run(
            [*COMPOSE, "--profile", "tools", "run", "--rm", "--no-deps", "-T",
             "--name", WORKER, "--label", LABEL, "importer",
             "python", "-m", "mcp_vault_search.ingest", "codebase-deployments",
             "--token-stdin", "--max-deployments", "12"],
            input=(token + "\n").encode("ascii"), timeout=600, check=True,
        )
    finally:
        remove_orphan()


def run_poll() -> None:
    import fcntl

    if not KEY.is_file():
        return
    with Path("/run/lock/guildit-demo.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        running = subprocess.run(
            [*COMPOSE, "ps", "--status", "running", "--services"],
            capture_output=True, text=True, timeout=30, check=True,
        )
        if not {"db", "qdrant", "mcp", "caddy"}.issubset(running.stdout.splitlines()):
            return
        jwt = app_jwt(os.environ["GUILDIT_GITHUB_APP_ID"], KEY, now=int(time.time()))
        token = scoped_token(os.environ["GUILDIT_GITHUB_INSTALLATION_ID"], jwt)
        import_once(token)


def main() -> None:
    try:
        run_poll()
    except (OSError, KeyError, ValueError, URLError, subprocess.SubprocessError) as exc:
        # An auth exception can contain request context. Keep credentials out of journald.
        raise SystemExit(f"Poll failed ({type(exc).__name__}); check the demo and GitHub App configuration") from None


if __name__ == "__main__":
    main()
