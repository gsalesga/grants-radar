"""Client for the public API of Spain's National Grants Database (BDNS).

API base: https://www.infosubvenciones.es/bdnstrans/api

Known limitations (keep them in mind when reading results):

* The "abierto" (open) flag is NOT reliable on its own. Calls stay flagged as
  open after their deadline, and some open calls are not flagged. grants-radar
  stores it as "raw_open_flag" and always derives status from the dates.
* Many calls give the deadline only as free text (for example "15 business
  days from the day after publication"). In that case close_date is null and
  the text is kept in "deadline_text" for a human or AI reviewer.
* Beneficiary tagging is inconsistent across awarding bodies. Filtering the
  search by beneficiary type can silently drop relevant calls, so prefer broad
  segments and let the scoring profile decide.
* The API is public but has no formal versioned contract. Field names may
  change; the client retries politely and records per-segment errors instead
  of failing the whole sweep.
* Titles and texts are in Spanish (or a co-official language), so keyword
  segments should use Spanish search terms.
"""
from __future__ import annotations

import json
import time
import urllib.parse
from datetime import date
from typing import Callable, Iterable

from .util import http_get, iso, parse_date

DEFAULT_BASE_URL = "https://www.infosubvenciones.es/bdnstrans/api"
PUBLIC_CALL_URL = "https://www.infosubvenciones.es/bdnstrans/GE/es/convocatorias/{number}"

Transport = Callable[[str, float], bytes]


class BdnsError(RuntimeError):
    """Raised when the API cannot be reached or returns invalid JSON."""


def _default_transport(url: str, timeout: float) -> bytes:
    return http_get(url, timeout=timeout, accept="application/json")


class BdnsClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        transport: Transport | None = None,
        timeout: float = 60,
        retries: int = 3,
        backoff: float = 2.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.transport = transport or _default_transport
        self.timeout = timeout
        self.retries = max(1, retries)
        self.backoff = backoff
        self.sleep = sleep

    def _get(self, path: str, params: dict) -> dict:
        url = f"{self.base_url}{path}?{urllib.parse.urlencode(params)}"
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                payload = json.loads(self.transport(url, self.timeout).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("unexpected JSON payload")
                return payload
            except (OSError, ValueError) as exc:  # URLError is an OSError
                last_error = exc
                if attempt < self.retries - 1:
                    self.sleep(self.backoff * (attempt + 1))
        raise BdnsError(f"BDNS request failed after {self.retries} attempts: {url}") from last_error

    def search(self, params: dict, page_size: int = 50, max_pages: int = 10) -> tuple[list, int | None]:
        """Paginated search over /convocatorias/busqueda (newest first)."""
        items: list = []
        total = None
        for page in range(max_pages):
            query = {"vpd": "GE", "order": "fechaRecepcion", "direccion": "desc", **params,
                     "page": page, "pageSize": page_size}
            data = self._get("/convocatorias/busqueda", query)
            content = data.get("content") or []
            items.extend(content)
            total = data.get("totalElements", total)
            if data.get("last", True) or not content:
                break
        return items, total

    def detail(self, number: str) -> dict:
        """Full record of one call (dates, beneficiaries, regions, budget...)."""
        return self._get("/convocatorias", {"numConv": number, "vpd": "GE"})

    def sweep(
        self,
        segments: Iterable[dict],
        since: date | None = None,
        page_size: int = 50,
        max_pages: int = 10,
        fetch_details: bool = False,
    ) -> tuple[dict, dict]:
        """Run every configured segment, deduplicate by call number and keep
        the list of segments that found each call."""
        found: dict = {}
        meta: dict = {}
        for segment in segments:
            seg_id = segment["id"]
            params = dict(segment.get("params") or {})
            if since:
                params["fechaDesde"] = since.strftime("%d/%m/%Y")
            try:
                items, total = self.search(params, page_size, max_pages)
            except BdnsError as exc:
                meta[seg_id] = {"error": str(exc)}
                continue
            meta[seg_id] = {"received": len(items), "total": total}
            for item in items:
                number = str(item.get("numeroConvocatoria") or "").strip()
                if not number:
                    continue
                entry = found.setdefault(number, {"search": item, "segments": []})
                if seg_id not in entry["segments"]:
                    entry["segments"].append(seg_id)
        if fetch_details:
            for number, entry in found.items():
                try:
                    entry["detail"] = self.detail(number)
                except BdnsError as exc:
                    entry["detail_error"] = str(exc)
        return found, meta


def _names(values) -> list:
    out = []
    for value in values or []:
        if isinstance(value, dict) and value.get("descripcion"):
            out.append(str(value["descripcion"]).strip())
        elif isinstance(value, str) and value.strip():
            out.append(value.strip())
    return out


def normalize(search: dict, detail: dict | None = None, segments: Iterable[str] = ()) -> dict:
    """Map raw BDNS fields to the grant schema (grants_radar/schemas/grant.schema.json)."""
    detail = detail or {}
    number = str(search.get("numeroConvocatoria") or detail.get("codigoBDNS") or "").strip()
    if not number.isalnum():
        raise ValueError(f"invalid BDNS call number: {number!r}")
    organization = next((search[k] for k in ("nivel3", "nivel2", "nivel1") if search.get(k)), "Unknown")
    budget = detail.get("presupuestoTotal")
    open_flag = detail.get("abierto")
    return {
        "id": f"BDNS-{number}",
        "source": "bdns",
        "title": str(search.get("descripcion") or detail.get("descripcion") or "").strip() or "(untitled)",
        "organization": str(organization).strip(),
        "regions": _names(detail.get("regiones")),
        "url": detail.get("sedeElectronica") or PUBLIC_CALL_URL.format(number=number),
        "published": iso(parse_date(search.get("fechaRecepcion"))),
        "open_date": iso(parse_date(detail.get("fechaInicioSolicitud"))),
        "close_date": iso(parse_date(detail.get("fechaFinSolicitud"))),
        "deadline_text": detail.get("textFin") or None,
        "budget": float(budget) if isinstance(budget, (int, float)) and not isinstance(budget, bool) else None,
        "beneficiaries": _names(detail.get("tiposBeneficiarios")),
        "purpose": detail.get("descripcionFinalidad") or None,
        "segments": sorted(set(segments)),
        "raw_open_flag": open_flag if isinstance(open_flag, bool) else None,
    }


def normalize_sweep(found: dict) -> list:
    grants = []
    for entry in found.values():
        try:
            grants.append(normalize(entry["search"], entry.get("detail"), entry.get("segments", [])))
        except ValueError:
            continue
    return sorted(grants, key=lambda g: g["id"])
