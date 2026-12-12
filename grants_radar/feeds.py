"""RSS 2.0 / Atom collector for official gazettes and bulletins.

Feeds only give a title, a link and a date, so feed items become grant
records with unknown deadline and beneficiaries; the reviewer fills the gaps.
Offline mode: pass "fixtures" (source id -> XML bytes) instead of fetching.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Callable, Iterable

from .util import http_get, iso, parse_date, sha256_text

ATOM = "{http://www.w3.org/2005/Atom}"

Transport = Callable[[str, float], bytes]


def _text(element) -> str | None:
    if element is None or element.text is None:
        return None
    value = " ".join(element.text.split())
    return value or None


def _date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return iso(parsedate_to_datetime(value).date())
    except (TypeError, ValueError, IndexError):
        return iso(parse_date(value))


def parse_feed(xml_bytes: bytes) -> list:
    """Return items as dicts: title, link, guid, published (ISO date) and summary."""
    root = ET.fromstring(xml_bytes)
    items = []
    if root.tag == f"{ATOM}feed":
        for entry in root.findall(f"{ATOM}entry"):
            link_el = entry.find(f"{ATOM}link")
            link = link_el.get("href") if link_el is not None else None
            items.append({
                "title": _text(entry.find(f"{ATOM}title")),
                "link": link,
                "guid": _text(entry.find(f"{ATOM}id")) or link,
                "published": _date(_text(entry.find(f"{ATOM}updated")) or _text(entry.find(f"{ATOM}published"))),
                "summary": _text(entry.find(f"{ATOM}summary")),
            })
    else:
        for entry in root.iter("item"):
            link = _text(entry.find("link"))
            items.append({
                "title": _text(entry.find("title")),
                "link": link,
                "guid": _text(entry.find("guid")) or link,
                "published": _date(_text(entry.find("pubDate"))),
                "summary": _text(entry.find("description")),
            })
    return items


def matches(item: dict, keywords: Iterable[str] | None) -> bool:
    keywords = [k.lower() for k in (keywords or []) if k]
    if not keywords:
        return True
    text = f"{item.get('title') or ''} {item.get('summary') or ''}".lower()
    return any(k in text for k in keywords)


def to_grant(item: dict, source: dict) -> dict:
    key = item.get("guid") or item.get("link") or item.get("title") or ""
    region = source.get("region")
    return {
        "id": "FEED-" + sha256_text(f"{source['id']}|{key}")[:12],
        "source": f"feed:{source['id']}",
        "title": item.get("title") or "(untitled)",
        "organization": source.get("organization") or source["id"],
        "regions": [region] if region else [],
        "url": item.get("link"),
        "published": item.get("published"),
        "open_date": None,
        "close_date": None,
        "deadline_text": None,
        "budget": None,
        "beneficiaries": [],
        "purpose": item.get("summary"),
        "segments": [source["id"]],
        "raw_open_flag": None,
    }


def collect(sources: Iterable[dict], transport: Transport | None = None,
            fixtures: dict | None = None, timeout: float = 30) -> tuple[list, dict]:
    fetch = transport or (lambda url, t: http_get(url, timeout=t, accept="application/rss+xml, application/atom+xml, */*"))
    fixtures = fixtures or {}
    grants: list = []
    meta: dict = {}
    for source in sources:
        sid = source["id"]
        offline = sid in fixtures
        if not offline and not source.get("enabled", True):
            continue
        try:
            raw = fixtures[sid] if offline else fetch(source["url"], timeout)
            items = parse_feed(raw)
        except (OSError, ET.ParseError, ValueError) as exc:
            meta[sid] = {"error": str(exc)}
            continue
        kept = [to_grant(i, source) for i in items if matches(i, source.get("match_keywords"))]
        meta[sid] = {"items": len(items), "kept": len(kept)}
        grants.extend(kept)
    return sorted(grants, key=lambda g: g["id"]), meta
