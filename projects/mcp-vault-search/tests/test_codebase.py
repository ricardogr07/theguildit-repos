from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from mcp_vault_search.codebase import load_codebase


class CodebaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git(
            "remote", "add", "origin", "git@github.com:ricardogr07/theguildit-repos.git"
        )
        self.write("README.md", "# Example\n\n## Licencia\n\nMIT\n")
        self.write("projects/demo/a.py", "first\nsecond\n")

    def git(self, *args):
        return (
            subprocess.check_output(
                ["git", "-C", str(self.repo), *args], stderr=subprocess.DEVNULL
            )
            .decode()
            .strip()
        )

    def write(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-m", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_immutable_two_revisions_and_manifest(self):
        self.write("projects/demo/deleted.md", "old\n")
        first = self.commit()
        self.write("projects/demo/a.py", "edited\n")
        (self.repo / "projects/demo/deleted.md").unlink()
        self.write("projects/demo/new.md", "added\n")
        second = self.commit()
        old = load_codebase(self.repo, first)
        new = load_codebase(self.repo, second)
        self.assertIn(
            "projects/demo/deleted.md", [f["path"] for f in old.manifest["files"]]
        )
        self.assertNotIn(
            "projects/demo/deleted.md", [f["path"] for f in new.manifest["files"]]
        )
        self.assertTrue(
            next(
                d
                for d in old.documents
                if d.path.startswith("codigo/theguildit-repos/projects/demo/a.py")
            ).content.startswith("first\nsecond\n")
        )
        self.write("projects/demo/a.py", "uncommitted\n")
        self.write("projects/demo/untracked.md", "not committed\n")
        self.assertEqual(new, load_codebase(self.repo, second))

    def test_excludes_binary_hidden_private_and_symlinks(self):
        self.write("projects/.hidden/a.md", "hidden")
        self.write("projects/private/a.md", "private")
        self.write("projects/demo/credentials.md", "private")
        self.write("projects/demo/contains-nul.md", "a\0b")
        (self.repo / "projects/demo/bytes.py").write_bytes(b"\xff")
        sha = self.commit()
        blob = self.git("rev-parse", f"{sha}:projects/demo/a.py")
        self.git(
            "update-index",
            "--add",
            "--cacheinfo",
            f"120000,{blob},projects/demo/link.md",
        )
        self.git("commit", "-m", "link")
        snapshot = load_codebase(self.repo, self.git("rev-parse", "HEAD"))
        self.assertEqual(
            [f["path"] for f in snapshot.manifest["files"]],
            ["README.md", "projects/demo/a.py"],
        )
        nested_snapshot = load_codebase(
            self.repo / "projects" / "demo", snapshot.revision
        )
        self.assertEqual(nested_snapshot.manifest, snapshot.manifest)
        self.assertTrue(
            all(
                document.path.startswith("codigo/theguildit-repos/")
                for document in snapshot.documents
            )
        )

    def test_sha_and_origin_fail_closed_without_leaking_url(self):
        sha = self.commit()
        for invalid in ("HEAD", sha[:12], "-bad", "f" * 40):
            with self.assertRaises(ValueError):
                load_codebase(self.repo, invalid)
        blob = self.git("rev-parse", f"{sha}:README.md")
        with self.assertRaisesRegex(ValueError, "commit"):
            load_codebase(self.repo, blob)
        self.git(
            "remote", "set-url", "origin", "https://user:SECRET@github.com/other/repo"
        )
        with self.assertRaises(ValueError) as caught:
            load_codebase(self.repo, sha)
        self.assertNotIn("SECRET", str(caught.exception))

    def test_part_two_citation_and_crlf_mapping(self):
        self.write(
            "projects/demo/large.py", "".join(f"value_{i} = {i}\n" for i in range(3000))
        )
        (self.repo / "projects/demo/large.py").write_bytes(
            (self.repo / "projects/demo/large.py")
            .read_bytes()
            .replace(b"\r\n", b"\n")
            .replace(b"\n", b"\r\n")
        )
        sha = self.commit()
        snapshot = load_codebase(self.repo, sha)
        entry = next(
            f for f in snapshot.manifest["files"] if f["path"].endswith("large.py")
        )
        self.assertGreater(len(entry["parts"]), 1)
        second = entry["parts"][1]
        doc = next(d for d in snapshot.documents if d.path == second["path"])
        self.assertTrue(doc.content.startswith(f"value_{second['start_line'] - 1} ="))
        self.assertIn(f"#L{second['start_line']}-L{second['end_line']}", doc.content)
        self.assertLessEqual(len(doc.content), 20_000)

    def test_incompatible_license_override_rejected(self):
        self.write("projects/demo/LICENSE", "All rights reserved")
        with self.assertRaisesRegex(ValueError, "Licencia"):
            load_codebase(self.repo, self.commit())


if __name__ == "__main__":
    unittest.main()
