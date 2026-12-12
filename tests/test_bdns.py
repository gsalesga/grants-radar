import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import json
from datetime import date
from urllib.parse import parse_qs, urlparse

from grants_radar.bdns import BdnsClient, BdnsError, normalize, normalize_sweep


class FakeTransport:
    """Returns queued JSON payloads (or raises queued exceptions) and records URLs."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def __call__(self, url, timeout):
        self.urls.append(url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return json.dumps(item).encode("utf-8")


def page(numbers, last):
    return {"content": [{"numeroConvocatoria": n, "descripcion": f"Call {n}", "fechaRecepcion": "2026-02-01",
                         "nivel1": "STATE", "nivel3": "Example Foundation"} for n in numbers],
            "last": last, "totalElements": 3}


class BdnsClientTest(unittest.TestCase):
    def test_search_paginates_until_last_page(self):
        fake = FakeTransport([page(["000001", "000002"], False), page(["000003"], True)])
        client = BdnsClient(transport=fake, sleep=lambda s: None)
        items, total = client.search({"tipoAdministracion": "C"}, page_size=2)
        self.assertEqual([i["numeroConvocatoria"] for i in items], ["000001", "000002", "000003"])
        self.assertEqual(total, 3)
        query = parse_qs(urlparse(fake.urls[1]).query)
        self.assertEqual(query["page"], ["1"])
        self.assertEqual(query["pageSize"], ["2"])
        self.assertEqual(query["vpd"], ["GE"])
        self.assertTrue(fake.urls[0].startswith("https://www.infosubvenciones.es/bdnstrans/api/convocatorias/busqueda?"))

    def test_search_respects_max_pages(self):
        fake = FakeTransport([page(["000001"], False), page(["000002"], False)])
        items, _ = BdnsClient(transport=fake).search({}, page_size=1, max_pages=2)
        self.assertEqual(len(items), 2)
        self.assertEqual(len(fake.urls), 2)

    def test_retries_then_succeeds(self):
        sleeps = []
        fake = FakeTransport([OSError("timeout"), page(["000001"], True)])
        client = BdnsClient(transport=fake, retries=3, backoff=1.5, sleep=sleeps.append)
        items, _ = client.search({})
        self.assertEqual(len(items), 1)
        self.assertEqual(sleeps, [1.5])

    def test_raises_after_all_retries(self):
        fake = FakeTransport([OSError("down")] * 2)
        client = BdnsClient(transport=fake, retries=2, sleep=lambda s: None)
        with self.assertRaises(BdnsError):
            client.detail("000001")

    def test_invalid_json_is_an_error(self):
        client = BdnsClient(transport=lambda url, t: b"<html>", retries=1)
        with self.assertRaises(BdnsError):
            client.search({})

    def test_sweep_deduplicates_and_records_segments(self):
        fake = FakeTransport([page(["000001", "000002"], True), page(["000002"], True),
                              {"abierto": True, "fechaFinSolicitud": "2026-03-01"},
                              {"abierto": False, "fechaFinSolicitud": "2026-04-01"}])
        client = BdnsClient(transport=fake, sleep=lambda s: None)
        segments = [{"id": "seg-a", "params": {"tipoAdministracion": "C"}},
                    {"id": "seg-b", "params": {"descripcion": "energy"}}]
        found, meta = client.sweep(segments, since=date(2026, 1, 15), fetch_details=True)
        self.assertEqual(sorted(found), ["000001", "000002"])
        self.assertEqual(found["000002"]["segments"], ["seg-a", "seg-b"])
        self.assertEqual(meta["seg-a"], {"received": 2, "total": 3})
        self.assertIn("fechaDesde=15%2F01%2F2026", fake.urls[0])
        self.assertIn("detail", found["000001"])

    def test_sweep_keeps_going_when_a_segment_fails(self):
        fake = FakeTransport([OSError("down"), page(["000009"], True)])
        client = BdnsClient(transport=fake, retries=1, sleep=lambda s: None)
        found, meta = client.sweep([{"id": "bad"}, {"id": "good"}])
        self.assertIn("error", meta["bad"])
        self.assertEqual(list(found), ["000009"])


class NormalizeTest(unittest.TestCase):
    def test_maps_fields_and_keeps_raw_open_flag(self):
        grant = normalize(
            {"numeroConvocatoria": "000007", "descripcion": " Example call ", "fechaRecepcion": "2026-02-01",
             "nivel1": "STATE", "nivel2": "EXAMPLE MINISTRY", "nivel3": "Example Foundation"},
            {"abierto": True, "fechaInicioSolicitud": "01/02/2026", "fechaFinSolicitud": "2026-03-01",
             "tiposBeneficiarios": [{"descripcion": "SME"}], "regiones": [{"descripcion": "National"}],
             "presupuestoTotal": 1000, "textFin": None},
            segments=["b", "a", "a"])
        self.assertEqual(grant["id"], "BDNS-000007")
        self.assertEqual(grant["title"], "Example call")
        self.assertEqual(grant["organization"], "Example Foundation")
        self.assertEqual(grant["open_date"], "2026-02-01")
        self.assertEqual(grant["close_date"], "2026-03-01")
        self.assertEqual(grant["segments"], ["a", "b"])
        self.assertIs(grant["raw_open_flag"], True)
        self.assertEqual(grant["budget"], 1000.0)
        self.assertTrue(grant["url"].endswith("/convocatorias/000007"))

    def test_missing_detail_gives_unknown_fields(self):
        grant = normalize({"numeroConvocatoria": "000008", "descripcion": "x"})
        self.assertIsNone(grant["close_date"])
        self.assertIsNone(grant["raw_open_flag"])
        self.assertEqual(grant["beneficiaries"], [])

    def test_invalid_number_rejected_and_skipped_in_sweep(self):
        with self.assertRaises(ValueError):
            normalize({"numeroConvocatoria": "../etc"})
        grants = normalize_sweep({"x": {"search": {"numeroConvocatoria": ""}, "segments": []},
                                  "1": {"search": {"numeroConvocatoria": "000001", "descripcion": "ok"}, "segments": []}})
        self.assertEqual([g["id"] for g in grants], ["BDNS-000001"])


if __name__ == "__main__":
    unittest.main()
