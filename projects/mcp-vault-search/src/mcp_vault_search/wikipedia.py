"""Verified, pinned Wikipedia revisions converted to attributed plain text.

Only the two reviewed revision IDs are reachable through the public loader.
Local API snapshots undergo the same validation without any network access.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .source_documents import SourceSnapshot, project_document


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Wikipedia API redirect rejected")


urlopen = build_opener(_NoRedirect()).open

MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
USER_AGENT = "GuildIT-mcp-vault-search/0.1 (pinned educational corpus; https://github.com/ricardogr07/theguildit-repos)"


@dataclass(frozen=True)
class PinnedPage:
    language: str
    title: str
    page_id: int
    revision: int
    sha256: str


PINNED_PAGES = {
    "es": PinnedPage(
        "es",
        "PostgreSQL",
        39325,
        163987967,
        "bf497b4e9ada009f68390d7d18474b849c3ead5d90bacc298af958bfbf75a24d",
    ),
    "en": PinnedPage(
        "en",
        "Information retrieval",
        15271,
        1265468342,
        "24985c5cac057e94c37e242f34ffffe5ab1feb5785e5da0546e9b9285e6e30cd",
    ),
}


def _base36(value: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    result = ""
    while value:
        value, remainder = divmod(value, 36)
        result = digits[remainder] + result
    return result or "0"


def _verified_wikitext(payload: object, page: PinnedPage) -> str:
    try:
        pages = payload["query"]["pages"]
        if not isinstance(pages, list) or len(pages) != 1:
            raise ValueError("Expected exactly one API page")
        record = pages[0]
        if record["pageid"] != page.page_id:
            raise ValueError("Wikipedia page identity mismatch")
        revisions = record["revisions"]
        if len(revisions) != 1 or revisions[0]["revid"] != page.revision:
            raise ValueError("Wikipedia revision mismatch")
        revision = revisions[0]
        slot = revision["slots"]["main"]
        if slot["contentmodel"] != "wikitext" or slot["contentformat"] != "text/x-wiki":
            raise ValueError("Expected wikitext main slot")
        content = slot["content"]
        if not isinstance(content, str):
            raise ValueError("Expected wikitext string")
        encoded = content.encode("utf-8")
        sha1 = hashlib.sha1(encoded).hexdigest()
        accepted_sha1 = {sha1, _base36(int(sha1, 16)).zfill(31)}
        if revision["sha1"] not in accepted_sha1:
            raise ValueError("Wikipedia SHA1 hash mismatch")
        if hashlib.sha256(encoded).hexdigest() != page.sha256:
            raise ValueError("Pinned Wikipedia SHA256 hash mismatch")
        return content
    except (KeyError, TypeError, IndexError) as error:
        raise ValueError("Malformed MediaWiki API snapshot") from error


def _plain_text(wikitext: str) -> str:
    try:
        import mwparserfromhell
    except ModuleNotFoundError as error:
        raise ImportError(
            "Wikipedia extraction requires the wikipedia extra"
        ) from error

    code = mwparserfromhell.parse(wikitext)
    # Remove complete constructs before stripping markup, including captions and
    # template arguments. Never follow transclusions or download linked media.
    for node in list(code.filter_templates(recursive=True)):
        if code.contains(node):
            code.remove(node, recursive=True)
    for node in list(code.filter_tags(recursive=True)):
        if str(node.tag).strip().lower() not in {
            "b",
            "i",
            "strong",
            "em",
            "small",
            "sup",
            "sub",
            "br",
            "p",
            "poem",
            "blockquote",
        }:
            if code.contains(node):
                code.remove(node, recursive=True)
    for node in list(code.filter_wikilinks(recursive=True)):
        target = str(node.title).strip().lstrip(":").lower()
        if re.match(
            r"(?:file|image|media|archivo|imagen|category|categoría)\s*:", target
        ):
            if code.contains(node):
                code.remove(node, recursive=True)
    for node in list(code.filter_external_links(recursive=True)):
        if code.contains(node):
            code.remove(node, recursive=True)
    text = code.strip_code(normalize=True, collapse=True)
    text = re.sub(r"(?m)^[ \t]*[*#;:]+[ \t]*", "- ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def decode_snapshot(payload: object, page: PinnedPage) -> SourceSnapshot:
    """Decode an API object; custom pins are for synthetic tests only."""
    wikitext = _verified_wikitext(payload, page)
    body = _plain_text(wikitext)
    if not body:
        raise ValueError("Wikipedia extraction produced an empty body")
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    permalink = (
        f"https://{page.language}.wikipedia.org/w/index.php?oldid={page.revision}"
    )
    history = f"https://{page.language}.wikipedia.org/w/index.php?curid={page.page_id}&action=history"
    license_url = "https://creativecommons.org/licenses/by-sa/4.0/"

    def footer(start: int, end: int) -> str:
        return (
            f"---\nTitle: {page.title}\nSource: {permalink}\n"
            f"Attribution: Wikipedia contributors; history: {history}\n"
            f"License: CC BY-SA 4.0 ({license_url})\n"
            "Adaptation: plain text extraction; templates, media, references and external links removed; split into parts.\n"
            f"Wikitext SHA256: {page.sha256}\nDerived body SHA256: {body_hash}\n"
            f"Body lines (1-based, inclusive): {start}-{end}\n"
        )

    parts = project_document(
        f"wikipedia/{page.language}/{page.page_id}.md", body, footer
    )
    documents = tuple(document for document, _, _ in parts)
    return SourceSnapshot(
        source=f"wikipedia:{page.language}",
        revision=str(page.revision),
        extractor="wikipedia-mwparserfromhell-v1",
        documents=documents,
        manifest={
            "title": page.title,
            "language": page.language,
            "page_id": page.page_id,
            "revision": str(page.revision),
            "source_url": permalink,
            "history_url": history,
            "license": "CC BY-SA 4.0",
            "license_url": license_url,
            "wikitext_sha256": page.sha256,
            "body_sha256": body_hash,
            "line_basis": "extracted_text",
            "parts": [
                {
                    "path": document.path,
                    "start_line": start,
                    "end_line": end,
                    "sha256": document.sha256,
                }
                for document, start, end in parts
            ],
        },
    )


def load_wikipedia(language: str, snapshot_path: Path | None = None) -> SourceSnapshot:
    """Load a bounded snapshot from disk or the fixed Wikipedia API endpoint."""
    if language not in PINNED_PAGES:
        raise ValueError("Wikipedia language must be 'es' or 'en'")
    page = PINNED_PAGES[language]
    if snapshot_path is not None:
        with Path(snapshot_path).open("rb") as stream:
            raw = stream.read(MAX_SNAPSHOT_BYTES + 1)
    else:
        query = urlencode(
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "revisions",
                "revids": page.revision,
                "rvprop": "ids|sha1|content|contentmodel",
                "rvslots": "main",
            }
        )
        url = f"https://{language}.wikipedia.org/w/api.php?{query}"
        request = Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        with urlopen(request, timeout=30) as response:
            if response.geturl() != url:
                raise ValueError("Wikipedia API redirect rejected")
            raw = response.read(MAX_SNAPSHOT_BYTES + 1)
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Wikipedia snapshot exceeds size limit")
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise ValueError("Invalid Wikipedia JSON snapshot") from error
    return decode_snapshot(payload, page)
