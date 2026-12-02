import base64
import json
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
import unittest
from unittest.mock import patch

from scripts.poll_codebase_deployments import app_jwt, import_once, scoped_token


class GitHubAppTest(unittest.TestCase):
    @patch("scripts.poll_codebase_deployments.subprocess.run")
    def test_jwt_is_short_lived_signed_and_only_exposes_app_id(self, sign):
        sign.return_value = CompletedProcess([], 0, stdout=b"signature")
        key = Path("app.pem")
        encoded = app_jwt("12345", key, now=1000)
        header, claims, signature = encoded.split(".")
        self.assertEqual(json.loads(base64.urlsafe_b64decode(header + "=="))["alg"], "RS256")
        self.assertEqual(json.loads(base64.urlsafe_b64decode(claims + "==")),
                         {"iss": "12345", "iat": 940, "exp": 1540})
        self.assertEqual(base64.urlsafe_b64decode(signature + "=="), b"signature")
        self.assertEqual(sign.call_args.kwargs["input"], f"{header}.{claims}".encode())
        self.assertIn(str(key), sign.call_args.args[0])

    @patch("scripts.poll_codebase_deployments.build_opener")
    def test_token_is_scoped_and_sent_to_github_only(self, open_http):
        response = open_http.return_value.open.return_value.__enter__.return_value
        response.read.return_value = b'{"token":"ghs_only_test_installation_12345"}'
        self.assertEqual(scoped_token("42", "test-app-jwt"), "ghs_only_test_installation_12345")
        request = open_http.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/app/installations/42/access_tokens")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-app-jwt")
        self.assertEqual(json.loads(request.data), {
            "repositories": ["theguildit-repos"],
            "permissions": {"actions": "read", "contents": "read", "deployments": "write"},
        })

    @patch("scripts.poll_codebase_deployments.subprocess.run")
    def test_timed_out_compose_client_cleans_the_named_worker(self, run):
        run.side_effect = [
            CompletedProcess([], 1, stdout=""),
            TimeoutExpired("compose", 600),
            CompletedProcess([], 0, stdout="codebase-poll\n"),
            CompletedProcess([], 0),
        ]
        with self.assertRaises(TimeoutExpired):
            import_once("private-test-token")
        self.assertEqual(run.call_args_list[1].kwargs["input"], b"private-test-token\n")
        self.assertNotIn("private-test-token", run.call_args_list[1].args[0])
        self.assertEqual(run.call_args_list[-1].args[0],
                         ["docker", "rm", "-f", "guildit-demo-codebase-poll"])


if __name__ == "__main__":
    unittest.main()
