import hashlib
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from mcp_vault_search.wikipedia import PINNED_PAGES, decode_snapshot, load_wikipedia

TEXT = "== Overview ==\nA [[database|data store]].\n* First\n{{hidden|SECRET}}\n[[File:Private.jpg|MEDIA]]<ref>CITATION</ref>"


def fixture(text=TEXT):
    page = replace(PINNED_PAGES["en"], sha256=hashlib.sha256(text.encode()).hexdigest())
    payload = {
        "query": {
            "pages": [
                {
                    "pageid": page.page_id,
                    "title": page.title,
                    "revisions": [
                        {
                            "revid": page.revision,
                            "sha1": hashlib.sha1(text.encode()).hexdigest(),
                            "slots": {
                                "main": {
                                    "contentmodel": "wikitext",
                                    "contentformat": "text/x-wiki",
                                    "content": text,
                                }
                            },
                        }
                    ],
                }
            ]
        }
    }
    return page, payload


class SnapshotValidationTest(TestCase):
    def test_hash_mismatch_is_rejected_before_parser(self):
        page, payload = fixture()
        payload["query"]["pages"][0]["revisions"][0]["slots"]["main"]["content"] += (
            "tampered"
        )
        with self.assertRaisesRegex(ValueError, "hash"):
            decode_snapshot(payload, page)

    def test_wrong_revision_rejected(self):
        page, payload = fixture()
        payload["query"]["pages"][0]["revisions"][0]["revid"] += 1
        with self.assertRaisesRegex(ValueError, "revision"):
            decode_snapshot(payload, page)

    def test_offline_never_fetches(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_text(json.dumps({}), encoding="utf-8")
            with patch(
                "mcp_vault_search.wikipedia.urlopen",
                side_effect=AssertionError("network"),
            ):
                with self.assertRaises(ValueError):
                    load_wikipedia("en", path)

    def test_language_is_allowlisted(self):
        with self.assertRaises(ValueError):
            load_wikipedia("../../evil")


try:
    import mwparserfromhell
except ModuleNotFoundError:
    mwparserfromhell = None


@skipUnless(mwparserfromhell is not None, "requires the wikipedia extra")
class ExtractionTest(TestCase):
    def test_readable_attributed_text_excludes_media_and_transclusions(self):
        page, payload = fixture()
        snapshot = decode_snapshot(payload, page)
        self.assertEqual(snapshot.source, "wikipedia:en")
        self.assertEqual(snapshot.revision, str(page.revision))
        text = "\n".join(document.content for document in snapshot.documents)
        self.assertIn("Overview", text)
        self.assertIn("A data store.", text)
        self.assertIn("First", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("Private.jpg", text)
        self.assertNotIn("CITATION", text)
        self.assertIn(f"oldid={page.revision}", text)
        self.assertIn("action=history", text)
        self.assertIn("CC BY-SA 4.0", text)
        self.assertIn("Adaptation:", text)
        self.assertIn("Derived body SHA256:", text)
        for document in snapshot.documents:
            self.assertLessEqual(len(document.content), 20000)
            self.assertEqual(
                document.sha256, hashlib.sha256(document.content.encode()).hexdigest()
            )

    def test_large_article_splits_with_attribution_on_every_part(self):
        page, payload = fixture("Readable article sentence.\n" * 2000)
        snapshot = decode_snapshot(payload, page)
        self.assertGreater(len(snapshot.documents), 1)
        previous_end = 0
        self.assertEqual(snapshot.manifest["line_basis"], "extracted_text")
        for document, part in zip(
            snapshot.documents, snapshot.manifest["parts"], strict=True
        ):
            self.assertEqual(
                (part["path"], part["sha256"]), (document.path, document.sha256)
            )
            self.assertEqual(part["start_line"], previous_end + 1)
            previous_end = part["end_line"]
        for document in snapshot.documents:
            self.assertLessEqual(len(document.content), 20000)
            self.assertIn("CC BY-SA 4.0", document.content)
            self.assertIn("Body lines (1-based, inclusive):", document.content)

    def test_known_sha256_is_required_even_with_valid_sha1(self):
        page, payload = fixture()
        with self.assertRaisesRegex(ValueError, "SHA256"):
            decode_snapshot(payload, replace(page, sha256="0" * 64))


class FetchContractTest(TestCase):
    def test_remote_request_is_fixed_bounded_and_identifies_client(self):
        from unittest.mock import MagicMock
        from mcp_vault_search.wikipedia import MAX_SNAPSHOT_BYTES

        response = MagicMock()
        response.geturl.return_value = "https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&prop=revisions&revids=1265468342&rvprop=ids%7Csha1%7Ccontent%7Ccontentmodel&rvslots=main"
        response.read.return_value = b"{}"
        context = MagicMock()
        context.__enter__.return_value = response
        with patch("mcp_vault_search.wikipedia.urlopen", return_value=context) as fetch:
            with self.assertRaises(ValueError):
                load_wikipedia("en")
        request = fetch.call_args.args[0]
        self.assertEqual(request.full_url, response.geturl.return_value)
        self.assertIn("GuildIT", request.get_header("User-agent"))
        self.assertEqual(fetch.call_args.kwargs["timeout"], 30)
        response.read.assert_called_once_with(MAX_SNAPSHOT_BYTES + 1)

    def test_snapshot_size_is_bounded(self):
        from mcp_vault_search.wikipedia import MAX_SNAPSHOT_BYTES

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_bytes(b" " * (MAX_SNAPSHOT_BYTES + 1))
            with self.assertRaisesRegex(ValueError, "size"):
                load_wikipedia("es", path)
