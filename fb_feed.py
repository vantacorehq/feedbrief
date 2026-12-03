"""Downloads and parses an RSS 2.0 or Atom feed (standard library only)."""

import html
import math
import re
import xml.etree.ElementTree as ET

import requests

DEFAULT_FEED = "https://www.coindesk.com/arc/outboundfeeds/rss/"
MAX_FEED_BYTES = 5 * 1024 * 1024
FEED_CHUNK_BYTES = 64 * 1024
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; feedbrief/1.0)"}

_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


def clean_text(raw: str) -> str:
    """Removes HTML tags and entities and collapses whitespace."""
    return _SPACES.sub(" ", html.unescape(_TAGS.sub(" ", raw or ""))).strip()


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _text(element) -> str:
    return "".join(element.itertext()).strip()


def _entry_to_article(entry) -> dict:
    title = link = ""
    summary_candidates = {}
    for child in entry:
        name = _local(child.tag)
        if name == "title":
            title = _text(child)
        elif name == "link":
            if child.get("href"):  # Atom
                if not link and child.get("rel", "alternate") == "alternate":
                    link = child.get("href").strip()
            elif not link:  # RSS
                link = _text(child)
        elif name in ("description", "summary", "content", "encoded"):
            summary_candidates.setdefault(name, _text(child))

    summary = ""
    for name in ("description", "summary", "content", "encoded"):
        if summary_candidates.get(name):
            summary = summary_candidates[name]
            break
    return {"title": clean_text(title), "link": link.strip(), "summary": clean_text(summary)}


def parse_feed(content) -> list:
    """Returns a list of {title, link, summary}, in the order of the feed."""
    if isinstance(content, str):
        raw = content.encode("utf-8")
    elif isinstance(content, (bytes, bytearray)):
        raw = bytes(content)
    else:
        raise ValueError("feed content must be text or bytes")
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError(f"feed exceeds {MAX_FEED_BYTES} bytes")
    if re.search(rb"<!\\s*(?:DOCTYPE|ENTITY)\\b", raw, re.IGNORECASE):
        raise ValueError("DTD and entity declarations are not allowed in feeds")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise ValueError(f"Could not parse the feed as XML: {e}")

    kind = _local(root.tag)
    if kind == "rss":
        entries = [el for el in root.iter() if _local(el.tag) == "item"]
    elif kind == "feed":
        entries = [el for el in root if _local(el.tag) == "entry"]
    else:
        raise ValueError("Unsupported feed format (expected RSS 2.0 or Atom)")

    return [_entry_to_article(entry) for entry in entries]


def fetch_articles(url: str, timeout: float = 15, session=None) -> list:
    """Download and parse a feed with a strict response-size limit."""
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive number")
    client = session if session is not None else requests
    response = client.get(
        url,
        headers=HEADERS,
        timeout=timeout,
        stream=True,
    )
    try:
        response.raise_for_status()
        content_length = response.headers.get("Content-Length", "")
        if str(content_length).isdigit() and int(content_length) > MAX_FEED_BYTES:
            raise ValueError(f"feed exceeds {MAX_FEED_BYTES} bytes")
        content = bytearray()
        for chunk in response.iter_content(chunk_size=FEED_CHUNK_BYTES):
            if not chunk:
                continue
            if len(content) + len(chunk) > MAX_FEED_BYTES:
                raise ValueError(f"feed exceeds {MAX_FEED_BYTES} bytes")
            content.extend(chunk)
        return parse_feed(bytes(content))
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()
