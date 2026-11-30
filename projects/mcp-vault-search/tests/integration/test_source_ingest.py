"""C3 sources against disposable PostgreSQL/Qdrant and installed MCP stdio.

Uses C1/C2 endpoint and deterministic-model harnesses; never contacts Git remotes.
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from test_ingest_acceptance import CountingEmbedder
import test_persistent_mcp as c2


@unittest.skipUnless(
    c2.os.environ.get("GUILDIT_POSTGRES_DSN")
    or c2.os.environ.get("GUILDIT_COMPOSE_PROJECT"),
    "disposable storage not configured",
)
class SourceIngest(unittest.IsolatedAsyncioTestCase):
    session = c2.PersistentMCP.session
    call = c2.PersistentMCP.call
    results = c2.PersistentMCP.results
    write = c2.PersistentMCP.write
    ingest = c2.PersistentMCP.ingest

    async def asyncSetUp(self):
        self.sources = []
        await c2.PersistentMCP.asyncSetUp(self)
        self.sources.append(self.source)

    def cleanup_storage(self):
        for source in self.sources:
            self.connection.execute(
                "DELETE FROM active_generations WHERE source=%s", (source,)
            )
            for generation in self.postgres.inactive_generations(source):
                self.postgres.discard(source, generation)
        self.client.delete_collection(self.collection)
        self.client.close()
        self.connection.close()

    def publish(self, snapshot, embedder=None):
        from mcp_vault_search.ingest import import_snapshot

        if snapshot.source not in self.sources:
            self.sources.append(snapshot.source)
        return import_snapshot(
            snapshot, self.postgres, self.qdrant, embedder or c2.ConstantEmbedder()
        )

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout.strip()

    def commit(self, message):
        self.git("add", "--all")
        self.git(
            "-c",
            "user.name=C3 fixture",
            "-c",
            "user.email=c3@example.invalid",
            "commit",
            "-m",
            message,
        )
        return self.git("rev-parse", "HEAD")

    async def test_two_languages_vault_and_git_lifecycle_over_stdio(self):
        from mcp_vault_search.codebase import load_codebase
        from mcp_vault_search.source_documents import Document, SourceSnapshot

        vault_path = self.write("vault.md", "C3 private fixture vault remains readable")
        vault = self.ingest()
        languages = []
        for language in ("en", "es"):
            content = (
                f"C3 {language} Wikipedia fixture\n\n---\n"
                f"Source: https://{language}.wikipedia.org/w/index.php?oldid=123\n"
                "Attribution: Wikipedia contributors; history: fixture\n"
                "License: CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)\n"
            )
            document = Document(
                f"wikipedia/{language}/{self.prefix}.md",
                content,
                hashlib.sha256(content.encode()).hexdigest(),
            )
            snapshot = SourceSnapshot(
                f"{self.prefix}:wikipedia:{language}",
                "123",
                "fixture-v1",
                (document,),
                {"language": language},
            )
            result = self.publish(snapshot)
            languages.append((snapshot, result))

        self.repo = Path(self.temporary.name) / "git-fixture"
        self.repo.mkdir()
        self.git("init")
        self.git(
            "remote",
            "add",
            "origin",
            "https://github.com/ricardogr07/theguildit-repos.git",
        )
        (self.repo / "LICENSE").write_bytes(
            (Path(__file__).resolve().parents[2] / "LICENSE").read_bytes()
        )
        (self.repo / "README.md").write_text("C3 initial README\n", encoding="utf-8")
        project = self.repo / "projects" / self.prefix
        project.mkdir(parents=True)
        (project / "deleted.md").write_text("C3 deleted document\n", encoding="utf-8")
        # More than one read_note page, while preserving whole source lines.
        lines = [
            f"# C3 source line {number:04}: " + "x" * 90 for number in range(1, 301)
        ]
        original = "\n".join(lines) + "\n"
        (project / "large.py").write_text(original, encoding="utf-8", newline="")
        sha1 = self.commit("initial source")
        first_snapshot = load_codebase(self.repo, sha1)
        first = self.publish(first_snapshot)
        (self.repo / "README.md").write_text("C3 edited README\n", encoding="utf-8")
        (project / "deleted.md").unlink()
        (project / "added.md").write_text("C3 added document\n", encoding="utf-8")
        sha2 = self.commit("add edit delete")
        second_snapshot = load_codebase(self.repo, sha2)
        with patch.object(
            self.postgres, "activate", side_effect=RuntimeError("C3 pending")
        ):
            with self.assertRaises(RuntimeError):
                self.publish(second_snapshot)
        self.assertEqual(
            self.postgres.active_generation(first_snapshot.source), first.generation
        )
        with self.assertRaises(ValueError):
            load_codebase(self.repo, "not-a-commit")
        self.assertEqual(
            self.postgres.active_generation(first_snapshot.source), first.generation
        )

        malformed = replace(
            second_snapshot,
            documents=(replace(second_snapshot.documents[0], sha256="0" * 64),),
        )
        with self.assertRaises(ValueError):
            self.publish(malformed)
        self.assertEqual(
            self.postgres.active_generation(first_snapshot.source), first.generation
        )
        async with self.session() as session:
            self.assertEqual(
                await self.call(session, "read_note", {"path": vault_path}),
                "C3 private fixture vault remains readable",
            )
            for snapshot, result in languages:
                self.assertEqual(
                    await self.call(
                        session, "read_note", {"path": snapshot.documents[0].path}
                    ),
                    snapshot.documents[0].content,
                )
                self.assertEqual(
                    self.postgres.active_generation(snapshot.source), result.generation
                )
            before = {d.path: d for d in first_snapshot.documents}
            deleted = next(path for path in before if "deleted.md" in path)
            self.assertIn(
                "C3 deleted document",
                await self.call(session, "read_note", {"path": deleted}),
            )
            second = self.publish(second_snapshot)
            await self.call(session, "read_note", {"path": deleted}, error=True)
            self.assertNotEqual(first.generation, second.generation)
            self.assertEqual(
                self.postgres.revision(second_snapshot.source, second.generation), sha2
            )
            self.assertEqual(
                self.postgres.active_generation(self.source), vault.generation
            )
            embedder = CountingEmbedder()
            repeated = self.publish(load_codebase(self.repo, sha2), embedder)
            self.assertEqual(repeated.generation, second.generation)
            self.assertEqual(repeated.embedded, 0)
            self.assertEqual(embedder.calls, 0)
            files = {
                record["path"]: record for record in second_snapshot.manifest["files"]
            }
            self.assertIn(f"projects/{self.prefix}/added.md", files)
            self.assertNotIn(f"projects/{self.prefix}/deleted.md", files)
            readme_path = files["README.md"]["parts"][0]["path"]
            self.assertIn(
                "C3 edited README",
                await self.call(session, "read_note", {"path": readme_path}),
            )
            parts = files[f"projects/{self.prefix}/large.py"]["parts"]
            self.assertGreaterEqual(len(parts), 2)
            for part in parts:
                text = await self.call(session, "read_note", {"path": part["path"]})
                start, end = part["start_line"], part["end_line"]
                self.assertNotIn("[contenido truncado]", text)
                self.assertEqual(
                    text.splitlines()[: end - start + 1], lines[start - 1 : end]
                )
                self.assertIn(f"MCP line 1 = original line {start}", text)
                self.assertIn(
                    f"/blob/{sha2}/projects/{self.prefix}/large.py#L{start}-L{end}",
                    text,
                )
                self.assertIn("License: MIT", text)
            self.assertEqual(parts[-1]["end_line"], len(lines))
            # Explicitly guard end-of-second-part mapping, where previous split bugs hide.
            second_part = parts[1]
            text = await self.call(session, "read_note", {"path": second_part["path"]})
            local_end = second_part["end_line"] - second_part["start_line"]
            self.assertEqual(
                text.splitlines()[local_end], lines[second_part["end_line"] - 1]
            )
            fragments = self.postgres.fragments(
                second_snapshot.source, second.generation
            )
            vectors = self.qdrant.vectors(second_snapshot.source, second.generation)
            self.assertEqual({fragment.id for fragment in fragments}, set(vectors))
            for snapshot, result in languages:
                self.assertEqual(
                    self.postgres.active_generation(snapshot.source), result.generation
                )
                self.assertIn(
                    "Wikipedia contributors",
                    await self.call(
                        session, "read_note", {"path": snapshot.documents[0].path}
                    ),
                )

            (english, english_result), (spanish, spanish_result) = languages
            original = spanish.documents[0]
            revised_content = "Artículo actualizado\n" + original.content.replace(
                "oldid=123", "oldid=124"
            )
            revised = replace(
                spanish,
                revision="124",
                documents=(
                    replace(
                        original,
                        content=revised_content,
                        sha256=hashlib.sha256(
                            revised_content.encode("utf-8")
                        ).hexdigest(),
                    ),
                ),
            )
            changed = self.publish(revised)
            self.assertNotEqual(changed.generation, spanish_result.generation)
            self.assertEqual(
                await self.call(session, "read_note", {"path": original.path}),
                revised_content,
            )
            self.assertEqual(
                self.postgres.active_generation(english.source),
                english_result.generation,
            )
            self.assertEqual(
                await self.call(
                    session, "read_note", {"path": english.documents[0].path}
                ),
                english.documents[0].content,
            )
            self.assertEqual(
                self.postgres.active_generation(second_snapshot.source),
                second.generation,
            )
            self.assertEqual(
                self.postgres.active_generation(self.source), vault.generation
            )


if __name__ == "__main__":
    unittest.main()
