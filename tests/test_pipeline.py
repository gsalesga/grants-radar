import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import json
import tempfile
from datetime import date

from grants_radar import pipeline
from grants_radar.bdns import BdnsClient
from grants_radar.util import load_json, save_json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "examples", "fictional_grants.json")
TODAY = date(2026, 3, 2)


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.paths = pipeline.resolve_paths(self.tmp.name, env={})
        pipeline.init(self.paths)
        pipeline.fetch(self.paths, TODAY, offline_fixture=FIXTURE)

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_is_idempotent(self):
        self.assertEqual(pipeline.init(self.paths)["created"], [])

    def test_env_vars_and_flags(self):
        env = {"GRANTS_RADAR_DIR": "/srv/radar", "GRANTS_RADAR_CONFIG": "/etc/radar.json",
               "GRANTS_RADAR_REPORTS_DIR": "/srv/out"}
        p = pipeline.resolve_paths(env=env)
        self.assertEqual(p.root, os.path.abspath("/srv/radar"))
        self.assertEqual(p.config, os.path.abspath("/etc/radar.json"))
        self.assertEqual(p.reports, os.path.abspath("/srv/out"))
        self.assertEqual(p.data, os.path.join(os.path.abspath("/srv/radar"), "data"))
        self.assertEqual(pipeline.resolve_paths("/flag", env=env).root, os.path.abspath("/flag"))

    def test_fetch_merges_without_duplicates(self):
        again = pipeline.fetch(self.paths, date(2026, 3, 3), offline_fixture=FIXTURE)
        self.assertEqual((again["added"], again["updated"], again["total"]), (0, 0, 7))
        grants = pipeline.load_grants(self.paths)
        self.assertEqual(grants[0]["first_seen"], "2026-03-02")
        self.assertEqual(grants[0]["last_seen"], "2026-03-03")

    def test_pre_fingerprint_detects_changes(self):
        first = pipeline.pre(self.paths, TODAY)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(pipeline.pre(self.paths, TODAY)["status"], "unchanged")
        # a new fetch only touches bookkeeping fields: still unchanged
        pipeline.fetch(self.paths, TODAY, offline_fixture=FIXTURE)
        self.assertEqual(pipeline.pre(self.paths, TODAY)["status"], "unchanged")
        # a real content change is detected
        data = load_json(self.paths.grants)
        data["grants"][0]["close_date"] = "2026-03-20"
        save_json(self.paths.grants, data)
        self.assertEqual(pipeline.pre(self.paths, TODAY)["status"], "ok")
        # so is a config change and a new reference date
        self.assertEqual(pipeline.pre(self.paths, date(2026, 3, 3))["status"], "ok")
        config = load_json(self.paths.config)
        config["thresholds"]["watch"] = 10
        save_json(self.paths.config, config)
        self.assertEqual(pipeline.pre(self.paths, date(2026, 3, 3))["status"], "ok")
        self.assertEqual(pipeline.pre(self.paths, date(2026, 3, 3), force=True)["status"], "ok")

    def test_post_idempotent_and_regenerates_on_change(self):
        pipeline.pre(self.paths, TODAY)
        first = pipeline.post(self.paths, TODAY)
        self.assertEqual(first["status"], "ok")
        mtime = os.path.getmtime(self.paths.dashboard_html)
        second = pipeline.post(self.paths, TODAY)
        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(first["dashboard_sha256"], second["dashboard_sha256"])
        self.assertEqual(os.path.getmtime(self.paths.dashboard_html), mtime)
        os.remove(self.paths.dashboard_html)
        self.assertEqual(pipeline.post(self.paths, TODAY)["status"], "ok")
        self.assertEqual(pipeline.post(self.paths, date(2026, 3, 3))["status"], "ok")
        self.assertEqual(pipeline.post(self.paths, date(2026, 3, 3), force=True)["status"], "ok")

    def test_review_flow_and_tracking(self):
        queue_items = (pipeline.pre(self.paths, TODAY), load_json(self.paths.queue)["items"])[1]
        evaluations = [dict(i["rules_evaluation"], reviewer="human") for i in queue_items]
        save_json(self.paths.evaluations, {"evaluations": evaluations})
        pipeline.post(self.paths, TODAY)
        status = {t["grant_id"]: t["status"] for t in pipeline.load_tracking(self.paths)}
        self.assertEqual(status["BDNS-000001"], "pursuing")
        self.assertEqual(status["BDNS-000003"], "discarded")
        self.assertEqual(status["BDNS-000005"], "closed")
        self.assertEqual(pipeline.pre(self.paths, TODAY)["queued"], 0)
        # once the grant changes, its review is outdated and it is queued again
        data = load_json(self.paths.grants)
        for g in data["grants"]:
            if g["id"] == "BDNS-000001":
                g["close_date"] = "2026-03-20"
        save_json(self.paths.grants, data)
        self.assertEqual(pipeline.pre(self.paths, TODAY)["queued"], 1)
        types = {a["type"] for a in pipeline.current_alerts(self.paths, TODAY)}
        self.assertIn("review_outdated", types)

    def test_post_refuses_invalid_data(self):
        save_json(self.paths.evaluations, {"evaluations": [{"grant_id": "BDNS-999999"}]})
        with self.assertRaises(pipeline.PipelineError):
            pipeline.post(self.paths, TODAY)
        errors = pipeline.validate_all(self.paths)
        self.assertTrue(any("unknown grant_id" in e for e in errors))
        runs = load_json(self.paths.run_log)["runs"]
        self.assertEqual(runs[-1]["status"], "error")

    def test_run_log_is_append_only_and_valid(self):
        pipeline.pre(self.paths, TODAY)
        pipeline.post(self.paths, TODAY)
        runs = load_json(self.paths.run_log)["runs"]
        self.assertEqual([r["command"] for r in runs], ["fetch", "pre", "post"])
        self.assertEqual(pipeline.validate_all(self.paths), [])

    def test_live_fetch_uses_injected_client(self):
        sources = load_json(self.paths.sources)
        sources["feeds"] = []
        save_json(self.paths.sources, sources)
        responses = [{"content": [{"numeroConvocatoria": "000777", "descripcion": "Mock call", "nivel3": "Example Foundation"}],
                      "last": True, "totalElements": 1}, {"content": [], "last": True},
                     {"abierto": False, "fechaFinSolicitud": "2026-04-01"}]
        client = BdnsClient(transport=lambda url, t: json.dumps(responses.pop(0)).encode(), sleep=lambda s: None)
        result = pipeline.fetch(self.paths, TODAY, client=client)
        self.assertEqual(result["added"], 1)
        self.assertIn("BDNS-000777", {g["id"] for g in pipeline.load_grants(self.paths)})

    def test_render_dashboard_requires_post(self):
        with self.assertRaises(pipeline.PipelineError):
            pipeline.render_dashboard(self.paths)
        pipeline.post(self.paths, TODAY)
        target = pipeline.render_dashboard(self.paths, os.path.join(self.tmp.name, "copy.html"))
        self.assertTrue(os.path.exists(target))


if __name__ == "__main__":
    unittest.main()
