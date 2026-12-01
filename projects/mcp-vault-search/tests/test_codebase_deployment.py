import hashlib
from io import BytesIO
from importlib.util import find_spec
from types import SimpleNamespace
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

from mcp_vault_search.codebase import manifest_bytes
from mcp_vault_search.codebase_deployment import (
    GitHubClient,
    LazyEmbedder,
    consume_deployments,
    verified_manifest,
)
from mcp_vault_search.ingest import ImportResult
from mcp_vault_search.source_documents import SourceSnapshot


SHA = "a" * 40
SOURCE = "github:ricardogr07/theguildit-repos"


class FakeAPI:
    def __init__(self, snapshot=None):
        self.snapshot = snapshot or SourceSnapshot(
            SOURCE, SHA, "codebase-v1", (), {"revision": SHA}
        )
        sha = self.snapshot.revision
        self.manifest = manifest_bytes(self.snapshot)
        output = BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("codebase-manifest.json", self.manifest)
        self.archive = output.getvalue()
        digest = hashlib.sha256(self.archive).hexdigest()
        self.payload = {
            "schema": 1,
            "run_id": 20,
            "run_attempt": 2,
            "artifact_id": 30,
            "artifact_sha256": digest,
            "manifest_sha256": hashlib.sha256(self.manifest).hexdigest(),
        }
        self.deployment = {
            "id": 10,
            "environment": "mcp-codebase-ingest",
            "sha": sha,
            "ref": sha,
            "creator": {"login": "github-actions[bot]"},
            "payload": self.payload,
        }
        self.run = {
            "id": 20,
            "run_attempt": 2,
            "head_sha": sha,
            "head_branch": "master",
            "event": "workflow_dispatch",
            "path": ".github/workflows/reingest-codebase.yml",
            "repository": {"full_name": "ricardogr07/theguildit-repos"},
            "status": "in_progress",
            "conclusion": None,
        }
        self.artifact = {
            "id": 30,
            "name": "mcp-codebase-manifest-2",
            "expired": False,
            "digest": "sha256:" + digest,
            "workflow_run": {"id": 20, "head_sha": sha},
        }
        self.states = []
        self.latest = []
        self.branch = sha
        self.fail_receipt = False

    def get(self, path):
        if path.startswith("deployments?"):
            return [self.deployment]
        if path == "deployments/10/statuses?per_page=1":
            return self.latest
        if path == "actions/runs/20":
            return self.run
        if path == "actions/artifacts/30":
            return self.artifact
        if path == "git/ref/heads/master":
            return {"object": {"sha": self.branch}}
        raise AssertionError(path)

    def download_artifact(self, artifact_id):
        assert artifact_id == 30
        return self.archive

    def status(self, deployment_id, state, description):
        if self.fail_receipt and state == "success":
            raise OSError("receipt lost")
        self.states.append((state, description))


class ConsumerTests(TestCase):
    def setUp(self):
        self.api = FakeAPI()
        self.pg = SimpleNamespace(active_generation=lambda source: None)
        self.patches = [
            patch("mcp_vault_search.codebase_deployment.fetch_repository"),
            patch("mcp_vault_search.codebase_deployment.local_head", return_value=SHA),
            patch(
                "mcp_vault_search.codebase_deployment.load_codebase",
                return_value=self.api.snapshot,
            ),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.published = False
        self.embeds = 0

    def publish(self, snapshot, postgres, qdrant, embedder, *, before_publish):
        before_publish()
        if not self.published:
            self.embeds += 1
        self.published = True
        return ImportResult(SOURCE, "generation", 0, 0, 0, 0, True)

    def poll(self):
        with patch(
            "mcp_vault_search.codebase_deployment.import_snapshot",
            side_effect=self.publish,
        ):
            return consume_deployments(self.api, self.pg, None, None)

    def test_success_requires_published_generation(self):
        self.poll()
        self.assertTrue(self.published)
        self.assertEqual(
            self.api.states[-1], ("success", f"published {SHA} generation 0 0")
        )

    def test_receipt_failure_retries_same_sha_without_reembedding(self):
        self.api.fail_receipt = True
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.api.fail_receipt = False
        self.assertEqual(self.poll()[0]["state"], "success")
        self.assertEqual(self.embeds, 1)

    def test_failed_workflow_recovers_receipt_only_for_already_published_sha(self):
        for conclusion in ("failure", "timed_out"):
            with self.subTest(conclusion=conclusion):
                self.api.run.update(status="in_progress", conclusion=None)
                self.api.fail_receipt = True
                self.assertEqual(self.poll()[0]["state"], "retry")
                self.api.run.update(status="completed", conclusion=conclusion)
                self.api.fail_receipt = False
                locked = []

                @contextmanager
                def source_lock(source):
                    locked.append(True)
                    try:
                        yield
                    finally:
                        locked.pop()

                def active(source):
                    self.assertEqual(locked, [True])
                    return "generation"

                self.pg = SimpleNamespace(
                    source_lock=source_lock,
                    active_generation=active,
                    revision=lambda source, generation: SHA,
                    documents=lambda source, generation: [],
                    fragments=lambda source, generation: [],
                    settings=lambda source, generation: {"extractor": "codebase-v1"},
                )
                with patch(
                    "mcp_vault_search.codebase_deployment.import_snapshot"
                ) as importer:
                    result = consume_deployments(
                        self.api,
                        self.pg,
                        SimpleNamespace(vectors=lambda source, generation: {}),
                        LazyEmbedder(lambda: self.fail("recovery loaded model")),
                    )
                self.assertEqual(result[0]["state"], "success")
                self.assertEqual(result[0]["generation"], "generation")
                importer.assert_not_called()
                self.pg = SimpleNamespace(active_generation=lambda source: None)

    def test_failed_unpublished_run_cannot_import_or_confirm_success(self):
        from contextlib import nullcontext

        self.api.run.update(status="completed", conclusion="failure")
        self.pg.source_lock = lambda source: nullcontext()
        with patch("mcp_vault_search.codebase_deployment.import_snapshot") as importer:
            result = consume_deployments(self.api, self.pg, None, None)
        self.assertEqual(result[0]["state"], "retry")
        importer.assert_not_called()
        self.assertEqual(self.api.states, [])

    def test_timeout_marker_allows_next_window_to_publish_verified_master(self):
        self.api.run.update(status="completed", conclusion="failure")
        self.api.latest = [{"state": "queued", "description": f"deferred after receipt timeout {SHA}",
                            "creator": {"login": "unrelated-user"}}]
        from contextlib import nullcontext

        self.pg.source_lock = lambda source: nullcontext()
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.assertFalse(self.published)
        self.api.latest[0]["creator"]["login"] = "github-actions[bot]"
        self.assertEqual(self.poll()[0]["state"], "success")
        self.assertTrue(self.published)

    def test_superseded_request_never_imports(self):
        self.api.branch = "b" * 40
        self.assertEqual(self.poll()[0]["state"], "inactive")
        self.assertFalse(self.published)

    def test_branch_changes_before_publication(self):
        def publish(*args, before_publish, **kwargs):
            self.api.branch = "b" * 40
            before_publish()
            self.fail("stale snapshot was published")

        with patch(
            "mcp_vault_search.codebase_deployment.import_snapshot", side_effect=publish
        ):
            outcomes = consume_deployments(self.api, None, None, None)
        self.assertEqual(outcomes[0]["state"], "inactive")
        self.assertFalse(any(state == "success" for state, _ in self.api.states))

    def test_untrusted_and_ineligible_requests_never_publish(self):
        changes = [
            ("event", "pull_request"),
            ("head_branch", "feature"),
            ("head_sha", "b" * 40),
            ("status", "queued"),
            ("path", ".github/workflows/other.yml"),
        ]
        for key, value in changes:
            with self.subTest(key=key):
                old = self.api.run[key]
                self.api.run[key] = value
                self.assertEqual(self.poll()[0]["state"], "retry")
                self.api.run[key] = old
                self.assertFalse(self.published)

    def test_digest_and_reproduced_manifest_are_independent(self):
        self.api.payload["manifest_sha256"] = "0" * 64
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.assertFalse(self.published)

    def test_zip_rejects_extra_members_and_oversized_entries(self):
        for name in ("../codebase-manifest.json", "other.json"):
            output = BytesIO()
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr(name, b"{}")
            raw = output.getvalue()
            digest = hashlib.sha256(raw).hexdigest()
            self.api.payload["artifact_sha256"] = digest
            self.api.artifact["digest"] = "sha256:" + digest
            with self.assertRaises(ValueError):
                verified_manifest(raw, self.api.payload, self.api.artifact)
        with patch("mcp_vault_search.codebase_deployment.MAX_MANIFEST", 1):
            with self.assertRaises(ValueError):
                verified_manifest(self.api.archive, self.api.payload, self.api.artifact)

    def test_another_run_artifact_never_publishes(self):
        self.api.artifact["workflow_run"]["id"] += 1
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.assertFalse(self.published)

    def test_active_revision_must_be_ancestor(self):
        self.pg.active_generation = lambda source: "old-generation"
        self.pg.revision = lambda source, generation: "b" * 40
        with patch(
            "mcp_vault_search.codebase_deployment._git",
            side_effect=ValueError("not ancestor"),
        ) as git:
            self.assertEqual(self.poll()[0]["state"], "retry")
        self.assertEqual(
            git.call_args.args[1:], ("merge-base", "--is-ancestor", "b" * 40, SHA)
        )
        self.assertFalse(self.published)

    def test_no_requests_does_not_load_model(self):
        model = LazyEmbedder(lambda: self.fail("loaded model on empty queue"))
        with patch.object(self.api, "get", return_value=[]):
            self.assertEqual(consume_deployments(self.api, None, None, model), [])

    def test_publication_failure_has_no_success_receipt(self):
        with patch(
            "mcp_vault_search.codebase_deployment.import_snapshot",
            side_effect=RuntimeError("storage unavailable"),
        ):
            result = consume_deployments(self.api, None, None, None)
        self.assertEqual(result[0]["state"], "retry")
        self.assertEqual(self.api.states, [])

    def test_completed_failed_run_and_invalid_creator_rejected(self):
        self.api.run.update(status="completed", conclusion="failure")
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.api.run.update(status="completed", conclusion="success")
        self.api.deployment["creator"]["login"] = "someone"
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.assertFalse(self.published)

    def test_metadata_digest_and_reproduced_manifest_mismatch(self):
        self.api.artifact["digest"] = "sha256:" + "0" * 64
        self.assertEqual(self.poll()[0]["state"], "retry")
        self.api.artifact["digest"] = "sha256:" + self.api.payload["artifact_sha256"]
        changed = SourceSnapshot(
            SOURCE, SHA, "codebase-v1", (), {"revision": SHA, "changed": True}
        )
        with patch(
            "mcp_vault_search.codebase_deployment.load_codebase", return_value=changed
        ):
            self.assertEqual(self.poll()[0]["state"], "retry")
        self.assertFalse(self.published)


class NetworkTests(TestCase):
    def test_artifact_redirect_drops_authorization_across_hosts(self):
        client = GitHubClient("private-test-token")
        calls = []

        class Opener:
            def open(self, request, timeout):
                calls.append(request)
                if len(calls) == 1:
                    raise HTTPError(
                        request.full_url,
                        302,
                        "redirect",
                        {"Location": "https://artifacts.example.invalid/archive"},
                        None,
                    )
                return BytesIO(b"archive")

        client.opener = Opener()
        self.assertEqual(client.download_artifact(30), b"archive")
        self.assertEqual(
            calls[0].get_header("Authorization"), "Bearer private-test-token"
        )
        self.assertIsNone(calls[1].get_header("Authorization"))

    def test_artifact_redirect_rejects_plain_http(self):
        client = GitHubClient("private-test-token")

        class Opener:
            def open(self, request, timeout):
                raise HTTPError(
                    request.full_url,
                    302,
                    "redirect",
                    {"Location": "http://artifacts.example.invalid/archive"},
                    None,
                )

        client.opener = Opener()
        with self.assertRaises(ValueError):
            client.download_artifact(30)


@skipUnless(
    find_spec("psycopg") and find_spec("qdrant_client"), "requires storage extra"
)
class PublicationGuardTests(TestCase):
    def test_two_git_commits_through_publication_and_persisted_citations(self):
        from pathlib import Path
        import shutil
        import subprocess
        import sys
        from test_codebase import CodebaseTests
        from test_ingest import MemoryPostgres, MemoryQdrant, Model
        from mcp_vault_search.codebase import load_codebase

        fixture = CodebaseTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        class Postgres(MemoryPostgres):
            def __init__(self):
                super().__init__()
                self.revisions = {}

            def stage(self, source, generation, revision, *args):
                self.revisions[source, generation] = revision
                return super().stage(source, generation, revision, *args)

            def revision(self, source, generation):
                return self.revisions[source, generation]

        def local_fetch(target: Path):
            shutil.copytree(fixture.repo / ".git", target, dirs_exist_ok=True)
            subprocess.run(["git", "-C", str(target), "update-ref",
                            "refs/remotes/origin/master", fixture.git("rev-parse", "HEAD")],
                           capture_output=True, check=True)

        pg, qdrant, model = Postgres(), MemoryQdrant(), Model()
        fixture.write("projects/demo/removed.md", "old content\n")
        old_sha = fixture.commit()
        old = FakeAPI(load_codebase(fixture.repo, old_sha))
        with patch("mcp_vault_search.codebase_deployment.fetch_repository", side_effect=local_fetch):
            first = consume_deployments(old, pg, qdrant, model)[0]
            self.assertEqual(first["state"], "success")

            fixture.write("projects/demo/a.py", "edited content\n")
            (fixture.repo / "projects/demo/removed.md").unlink()
            fixture.write("projects/demo/added.md", "new content\n")
            new_sha = fixture.commit()
            new = FakeAPI(load_codebase(fixture.repo, new_sha))
            cli = subprocess.run(
                [sys.executable, "-m", "mcp_vault_search.ingest", "codebase",
                 str(fixture.repo), "--sha", new_sha, "--manifest-only"],
                capture_output=True, check=True,
            )
            self.assertEqual(cli.stdout, new.manifest)
            second = consume_deployments(new, pg, qdrant, model)[0]
            self.assertEqual(second["state"], "success")
            self.assertNotEqual(first["generation"], second["generation"])
            observed = {d.path: d.content for d in pg.documents(SOURCE, second["generation"])}
            prefix = "codigo/theguildit-repos/projects/demo/"
            self.assertTrue(observed[prefix + "a.py.md"].startswith("edited content\n"))
            self.assertIn(f"/blob/{new_sha}/projects/demo/a.py#L1", observed[prefix + "a.py.md"])
            self.assertTrue(observed[prefix + "added.md.md"].startswith("new content\n"))
            self.assertNotIn(prefix + "removed.md.md", observed)

            calls = len(model.calls)
            replay = consume_deployments(new, pg, qdrant, model)[0]
            self.assertEqual(replay["generation"], second["generation"])
            self.assertEqual(len(model.calls), calls)
            old.branch = new_sha
            self.assertEqual(consume_deployments(old, pg, qdrant, model)[0]["state"], "inactive")
            self.assertEqual(pg.active_generation(SOURCE), second["generation"])

    def test_guard_runs_under_source_lock_before_activation_and_on_replay(self):
        from contextlib import contextmanager
        from test_ingest import MemoryPostgres, MemoryQdrant, Model
        from mcp_vault_search.ingest import import_snapshot
        from mcp_vault_search.source_documents import Document

        class Postgres(MemoryPostgres):
            locked = False
            revisions = {}

            @contextmanager
            def source_lock(self, source):
                self.locked = True
                try:
                    yield
                finally:
                    self.locked = False

            def stage(self, source, generation, revision, *args):
                self.revisions[source, generation] = revision
                return super().stage(source, generation, revision, *args)

            def revision(self, source, generation):
                return self.revisions[source, generation]

        pg, qdrant, model = Postgres(), MemoryQdrant(), Model()
        text = "A verified fixture.\n"
        document = Document(
            "fixture.md", text, hashlib.sha256(text.encode()).hexdigest()
        )
        snapshot = SourceSnapshot(SOURCE, SHA, "codebase-v1", (document,), {})
        observed = []

        def guard():
            self.assertTrue(pg.locked)
            observed.append(pg.active_generation(SOURCE))

        first = import_snapshot(snapshot, pg, qdrant, model, before_publish=guard)
        replay = import_snapshot(snapshot, pg, qdrant, model, before_publish=guard)
        self.assertEqual(observed, [None, first.generation])
        self.assertFalse(replay.activated)
        self.assertEqual(replay.embedded, 0)
        self.assertEqual(len(model.calls), 1)

        def reject():
            raise ValueError("master advanced")

        with self.assertRaises(ValueError):
            import_snapshot(snapshot, pg, qdrant, model, before_publish=reject)
        self.assertEqual(pg.active_generation(SOURCE), first.generation)
