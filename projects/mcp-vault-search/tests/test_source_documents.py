from unittest import TestCase

from mcp_vault_search.source_documents import NOTE_LIMIT, project_document


class ProjectionTest(TestCase):
    def test_splits_between_lines_and_retains_footer(self):
        text = "\r\n".join(["a" * 10_000, "end part one", "b" * 10_000, "end part two"])

        parts = project_document("source/item.md", text, lambda a, b: f"source {a}-{b}")

        self.assertEqual([(a, b) for _, a, b in parts], [(1, 2), (3, 4)])
        self.assertEqual(parts[1][0].path, "source/item.part-0002.md")
        self.assertTrue(parts[1][0].content.endswith("end part two\n\nsource 3-4"))
        self.assertTrue(
            all(len(document.content) <= NOTE_LIMIT for document, _, _ in parts)
        )

    def test_rejects_a_single_unrepresentable_line(self):
        with self.assertRaisesRegex(ValueError, "línea 2"):
            project_document(
                "source/item.md", "valid\n" + "x" * NOTE_LIMIT, lambda a, b: "source"
            )
