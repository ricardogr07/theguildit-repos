import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from unittest.mock import patch

from scripts.request_codebase_ingest import (
    GitHubAPI, RequestError, deployment_body, validate_context, wait_for_receipt,
)

SHA = "a" * 40


class RequestTests(unittest.TestCase):
    def context(self):
        return {"GITHUB_REPOSITORY": "ricardogr07/theguildit-repos",
                "GITHUB_REF": "refs/heads/master", "GITHUB_SHA": SHA,
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GITHUB_WORKFLOW_REF": "ricardogr07/theguildit-repos/.github/workflows/reingest-codebase.yml@refs/heads/master",
                "GITHUB_RUN_ID": "20", "GITHUB_RUN_ATTEMPT": "2"}

    def test_context_rejects_fork_branch_event_sha_workflow(self):
        self.assertEqual(validate_context(self.context()), (SHA, 20, 2))
        for key, value in (("GITHUB_REPOSITORY", "fork/repo"),
                           ("GITHUB_REF", "refs/heads/topic"),
                           ("GITHUB_EVENT_NAME", "pull_request"),
                           ("GITHUB_SHA", "main"), ("GITHUB_RUN_ATTEMPT", "0"),
                           ("GITHUB_WORKFLOW_REF", "wrong")):
            with self.subTest(key=key), self.assertRaises(RequestError):
                validate_context({**self.context(), key: value})
        push = {**self.context(), "GITHUB_EVENT_NAME": "push"}
        with self.assertRaises(RequestError):
            validate_context(push)
        validate_context({**push, "MCP_CODEBASE_PUSH_ENABLED": "true"})

    def test_body_hashes_exact_utf8_file_and_no_pending_status(self):
        with TemporaryDirectory() as temp:
            manifest = Path(temp) / "codebase-manifest.json"
            raw = json.dumps({"revision": SHA, "title": "código"}, ensure_ascii=False).encode() + b"\n"
            manifest.write_bytes(raw)
            body = deployment_body(SHA, 20, 2, "30", "sha256:" + "B" * 64, manifest)
        self.assertEqual(body, {"ref": SHA, "environment": "mcp-codebase-ingest",
            "auto_merge": False, "required_contexts": [], "production_environment": False,
            "transient_environment": False, "payload": {"schema": 1, "run_id": 20,
            "run_attempt": 2, "artifact_id": 30, "artifact_sha256": "b" * 64,
            "manifest_sha256": hashlib.sha256(raw).hexdigest()}})

    def test_invalid_artifact_or_manifest_fails(self):
        with TemporaryDirectory() as temp:
            manifest = Path(temp) / "codebase-manifest.json"
            manifest.write_text(json.dumps({"revision": SHA}), encoding="utf-8")
            for artifact, digest in (("0", "a" * 64), ("3", "garbage")):
                with self.assertRaises(RequestError):
                    deployment_body(SHA, 20, 2, artifact, digest, manifest)
            manifest.write_text(json.dumps({"revision": "b" * 40}), encoding="utf-8")
            with self.assertRaises(RequestError):
                deployment_body(SHA, 20, 2, "3", "a" * 64, manifest)

    def test_poll_exact_receipt_and_terminal_failures(self):
        class API:
            def get(self, path, **kwargs):
                self.path = path
                return self.status
        api = API()
        receipt = f"published {SHA} " + "b" * 64 + " 54 1083"
        api.status = [{"state": "success", "description": receipt}]
        self.assertEqual(wait_for_receipt(api, 17, SHA, timeout=1), receipt)
        self.assertEqual(api.path, "deployments/17/statuses?per_page=1")
        for state, description, message in (
            ("success", f"published {'c' * 40} " + "b" * 64, "Invalid"),
            ("success", f"published {SHA} short", "Invalid"),
            ("inactive", f"superseded {SHA}", "Superseded"),
            ("failure", "failed import", "failed"), ("error", "offline", "offline")):
            api.status = [{"state": state, "description": description}]
            with self.subTest(state=state, description=description), self.assertRaisesRegex(RequestError, message):
                wait_for_receipt(api, 17, SHA, timeout=1)
        api.status = []
        with self.assertRaisesRegex(RequestError, "No publication receipt"):
            wait_for_receipt(api, 17, SHA, timeout=0.01, interval=0.001)

    def test_poll_waits_through_pending_and_in_progress(self):
        class API:
            def get(self, path, **kwargs):
                return next(statuses)
        receipt = f"published {SHA} " + "b" * 64 + " 54 1083"
        statuses = iter([[], [{"state": "pending"}], [{"state": "in_progress"}],
                         [{"state": "success", "description": receipt}]])
        self.assertEqual(wait_for_receipt(API(), 17, SHA, timeout=1, interval=0.001), receipt)

    def test_request_retains_authentic_timeout_mark_for_later_window(self):
        from scripts.request_codebase_ingest import await_publication, ReceiptTimeout

        with patch("scripts.request_codebase_ingest.wait_for_receipt", side_effect=ReceiptTimeout("timeout")), \
             patch("scripts.request_codebase_ingest.GitHubAPI") as api:
            with self.assertRaises(ReceiptTimeout):
                await_publication(api, 17, SHA)
        api.post.assert_called_once_with("deployments/17/statuses", {
            "state": "queued", "description": f"deferred after receipt timeout {SHA}",
            "auto_inactive": False,
        })

    def test_main_creates_one_deployment_then_waits_for_its_id(self):
        from scripts.request_codebase_ingest import main
        with TemporaryDirectory() as temp:
            manifest = Path(temp) / "codebase-manifest.json"
            manifest.write_text(json.dumps({"revision": SHA}), encoding="utf-8")
            env = {**self.context(), "ARTIFACT_ID": "30", "ARTIFACT_DIGEST": "b" * 64,
                   "GITHUB_TOKEN": "test-token"}
            with patch.dict("os.environ", env, clear=True), \
                 patch("sys.argv", ["request", "--manifest", str(manifest)]), \
                 patch("scripts.request_codebase_ingest.GitHubAPI") as api, \
                 patch("scripts.request_codebase_ingest.wait_for_receipt", return_value="b" * 64) as wait:
                api.return_value.post.return_value = {"id": 17, "sha": SHA}
                main()
                api.return_value.post.assert_called_once()
                self.assertEqual(api.return_value.post.call_args.args[0], "deployments")
                wait.assert_called_once_with(api.return_value, 17, SHA)

    def test_http_uses_deployment_endpoint_and_auth_without_status_post(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                requests.append((self.path, self.headers["Authorization"],
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(201)
                self.end_headers()
                self.wfile.write(b'{"id": 17}')
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api = GitHubAPI("test-token", base_url=f"http://127.0.0.1:{server.server_port}")
            self.assertEqual(api.post("deployments", {"ref": SHA}), {"id": 17})
            self.assertEqual(requests, [("/repos/ricardogr07/theguildit-repos/deployments",
                                         "Bearer test-token", {"ref": SHA})])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
