"""Shared helpers: hashing, canonical JSON, dates, HTTP and atomic file IO."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.request
from datetime import date, datetime, timezone

from . import __version__

USER_AGENT = f"grants-radar/{__version__} (+https://github.com/gsalesga/grants-radar)"


def sha256_text(data) -> str:
    """Return the hex SHA-256 digest of a str or bytes value."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def canonical(obj) -> str:
    """Stable JSON serialisation used for every fingerprint."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def fingerprint(obj) -> str:
    return sha256_text(canonical(obj))


def load_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _atomic_write(path: str, text: str) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def save_json(path: str, obj) -> None:
    _atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def save_text(path: str, text: str) -> None:
    _atomic_write(path, text)


_DMY = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


def parse_date(value) -> date | None:
    """Parse ISO (YYYY-MM-DD...) or Spanish style (DD/MM/YYYY) dates; return None if unknown."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    match = _DMY.match(text)
    if match:
        try:
            return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError:
            return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def http_get(url: str, timeout: float = 60, accept: str = "*/*") -> bytes:
    """Default transport: a plain GET with an identifying User-Agent."""
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https URLs from config)
        return response.read()
