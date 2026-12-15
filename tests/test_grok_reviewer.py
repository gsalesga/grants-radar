import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contextlib
import io
import json
import tempfile
import urllib.error
from datetime import date
from unittest import mock

from grants_radar import grok_reviewer as gr
from grants_radar.cli import main
from grants_radar.config import DEFAULT_CONFIG
from grants_radar.schema import validate_records

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "examples", "fictional_grants.json")
TODAY = date(2026, 3, 2)
FAKE_KEY = "fake-key-for-tests-only"


class FakeResponse:
    """Stands in for the object returned by urllib.request.urlopen."""

    def __init__(self, body):
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def api_reply(content):
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


GOOD = {"eligibility": 90, "interest": 80, "urgency": 70, "effort": 30, "decision": "pursue",
        "reasons": ["Fictional reply: strong fit"]}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


GRANT = {"id": "BDNS-000001", "source": "bdns", "title": "Fictional digitalization vouchers",
         "organization": "Example Foundation", "regions": ["National"], "url": "https://example.org/1",
         "published": "2026-02-10", "open_date": "2026-02-15", "close_date": "2026-04-30",
         "deadline_text": None, "budget": 250000, "beneficiaries": ["SME"], "purpose": "Digital transformation",
         "segments": ["x"], "raw_open_flag": True, "first_seen": "2026-03-02", "last_seen": "2026-03-02"}


class PromptAndParsingTest(unittest.TestCase):
    def test_payload_has_grant_profile_and_no_secrets(self):
        payload = gr.build_payload(GRANT, DEFAULT_CONFIG, TODAY, "some-model")
        self.assertEqual(payload["model"], "some-model")
        self.assertEqual(payload["messages"][0]["role"], "system")
        user = json.loads(payload["messages"][1]["content"])
        self.assertEqual(user["grant"]["id"], "BDNS-000001")
        self.assertEqual(user["profile"]["name"], "Example SME profile")
        self.assertNotIn("first_seen", user["grant"])
        self.assertEqual(user["days_left"], 59)
        self.assertNotIn("Authorization", json.dumps(payload))

    def test_long_text_is_clipped(self):
        grant = dict(GRANT, purpose="x" * 5000)
        user = json.loads(gr.build_messages(grant, DEFAULT_CONFIG, TODAY)[1]["content"])
        self.assertLessEqual(len(user["grant"]["purpose"]), gr.MAX_TEXT + 3)

    def test_model_resolution_order(self):
        self.assertEqual(gr.resolve_model(None, {}), gr.DEFAULT_MODEL)
        self.assertEqual(gr.resolve_model(None, {"GRANTS_RADAR_XAI_MODEL": "env-model"}), "env-model")
        self.assertEqual(gr.resolve_model("cli-model", {"GRANTS_RADAR_XAI_MODEL": "env-model"}), "cli-model")

    def test_parse_valid_reply_matches_schema_and_recomputes_score(self):
        evaluation = gr.parse_response(api_reply(json.dumps(GOOD)), GRANT, DEFAULT_CONFIG, TODAY, "a" * 64)
        self.assertEqual(validate_records([evaluation], "evaluation", "e"), [])
        self.assertEqual(evaluation["reviewer"], "ai")
        # 0.4*90 + 0.3*80 + 0.2*70 + 0.1*(100-30) = 81
        self.assertEqual(evaluation["score"], 81)
        self.assertEqual(evaluation["grant_sha256"], "a" * 64)

    def test_parse_accepts_fenced_json(self):
        reply = "```json\n" + json.dumps(GOOD) + "\n```"
        evaluation = gr.parse_response(api_reply(reply), GRANT, DEFAULT_CONFIG, TODAY, "b" * 64)
        self.assertEqual(evaluation["interest"], GOOD["interest"])

    def test_payload_asks_for_structured_outputs(self):
        payload = gr.build_payload(GRANT, DEFAULT_CONFIG, TODAY, "some-model")
        fmt = payload["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertEqual(fmt["json_schema"]["name"], "grant_review")
        self.assertTrue(fmt["json_schema"]["strict"])
        schema = fmt["json_schema"]["schema"]
        self.assertEqual(schema, gr.load_schema("review_result"))
        self.assertEqual(sorted(schema["required"]), ["decision", "effort", "eligibility", "interest", "reasons", "urgency"])
        self.assertFalse(schema["additionalProperties"])

    def test_reply_outside_the_fixed_format_is_rejected(self):
        bad = [dict(GOOD, interest=250), dict(GOOD, urgency=-5), dict(GOOD, interest=80.5),
               dict(GOOD, extra="x"), dict(GOOD, reasons=[]), dict(GOOD, reasons=["r"] * 7),
               dict(GOOD, decision=None)]
        for data in bad:
            with self.subTest(data=data):
                with self.assertRaises(gr.GrokResponseError) as caught:
                    gr.parse_response(api_reply(json.dumps(data)), GRANT, DEFAULT_CONFIG, TODAY, "b" * 64)
                self.assertIn("review_result.schema.json", str(caught.exception))

    def test_ineligible_forces_discard_and_zero_score(self):
        evaluation = gr.parse_response(api_reply(json.dumps(dict(GOOD, eligibility=0))), GRANT,
                                       DEFAULT_CONFIG, TODAY, "c" * 64)
        self.assertEqual((evaluation["score"], evaluation["decision"]), (0, "discard"))

    def test_malformed_replies_raise_response_error(self):
        bad = ["not json at all", "[1, 2]", "", json.dumps(dict(GOOD, decision="maybe")),
               json.dumps({k: v for k, v in GOOD.items() if k != "effort"}),
               json.dumps(dict(GOOD, reasons=[1, 2])), json.dumps(dict(GOOD, urgency="high"))]
        for content in bad:
            with self.subTest(content=content[:30]):
                with self.assertRaises(gr.GrokResponseError):
                    gr.parse_response(api_reply(content), GRANT, DEFAULT_CONFIG, TODAY, "d" * 64)
        with self.assertRaises(gr.GrokResponseError):
            gr.parse_response({"unexpected": True}, GRANT, DEFAULT_CONFIG, TODAY, "d" * 64)


class CallApiTest(unittest.TestCase):
    def test_request_is_well_formed_and_key_goes_only_in_header(self):
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["request"], captured["timeout"] = request, timeout
            return FakeResponse(api_reply("{}"))

        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", fake_urlopen):
            gr.call_api({"model": "m"}, FAKE_KEY, timeout=7)
        request = captured["request"]
        self.assertEqual(request.full_url, "https://api.x.ai/v1/chat/completions")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), f"Bearer {FAKE_KEY}")
        self.assertNotIn(FAKE_KEY.encode(), request.data)
        self.assertEqual(captured["timeout"], 7)

    def test_http_and_network_errors_do_not_leak_the_key(self):
        def http_error(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

        def url_error(request, timeout=None):
            raise urllib.error.URLError(f"boom {FAKE_KEY}")

        for opener, expected in ((http_error, "HTTP 401"), (url_error, "URLError")):
            with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", opener):
                with self.assertRaises(gr.GrokReviewError) as ctx:
                    gr.call_api({}, FAKE_KEY)
            self.assertIn(expected, str(ctx.exception))
            self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_non_json_body(self):
        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen",
                        lambda request, timeout=None: FakeResponse(b"<html>nope</html>")):
            with self.assertRaises(gr.GrokResponseError):
                gr.call_api({}, FAKE_KEY)


class ReviewCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for key in ("XAI_API_KEY", "GRANTS_RADAR_XAI_MODEL"):
            os.environ.pop(key, None)
        self.cli("init")
        self.cli("fetch", "--offline-fixture", FIXTURE)
        self.cli("pre")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def cli(self, *args):
        return run("--dir", self.dir, "--today", "2026-03-02", *args)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def read(self, path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def load(self, path):
        return json.loads(self.read(path))

    def test_dry_run_prints_payloads_without_network_or_key(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("network access in --dry-run")

        before = os.listdir(self.path("data"))
        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", forbidden):
            code, out, _ = self.cli("--json", "review", "--provider", "xai", "--dry-run", "--limit", "2",
                                    "--model", "demo-model")
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual((result["status"], result["selected"], result["pending"], result["model"]),
                         ("dry-run", 2, 4, "demo-model"))
        self.assertEqual(result["requests"][0]["payload"]["model"], "demo-model")
        self.assertEqual(sorted(os.listdir(self.path("data"))), sorted(before))
        self.assertEqual(self.load(self.path("data", "evaluations.json"))["evaluations"], [])

    def test_dry_run_uses_model_from_environment(self):
        os.environ["GRANTS_RADAR_XAI_MODEL"] = "env-model"
        _, out, _ = self.cli("--json", "review", "--provider", "xai", "--dry-run")
        self.assertEqual(json.loads(out)["model"], "env-model")

    def test_dir_flag_is_accepted_after_the_subcommand(self):
        code, out, _ = run("--today", "2026-03-02", "--json", "review", "--dir", self.dir,
                           "--provider", "xai", "--dry-run", "--limit", "1")
        self.assertEqual((code, json.loads(out)["selected"]), (0, 1))

    def test_missing_api_key_fails_clearly_before_any_request(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("request sent without a key")

        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", forbidden):
            code, _, err = self.cli("review", "--provider", "xai")
        self.assertEqual(code, 2)
        self.assertIn("XAI_API_KEY is not set", err)
        self.assertEqual(self.load(self.path("data", "evaluations.json"))["evaluations"], [])

    def test_review_requires_a_queue(self):
        os.remove(self.path("reports", "review_queue.json"))
        code, _, err = self.cli("review", "--provider", "xai", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("run 'pre' first", err)

    def test_full_flow_review_post_validate(self):
        os.environ["XAI_API_KEY"] = FAKE_KEY
        seen = []

        def fake_urlopen(request, timeout=None):
            payload = json.loads(request.data)
            seen.append(payload["model"])
            return FakeResponse(api_reply(json.dumps(GOOD)))

        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", fake_urlopen):
            code, out, err = self.cli("--json", "review", "--provider", "xai", "--limit", "3")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual((result["reviewed"], result["selected"], result["failed"]), (3, 3, []))
        self.assertEqual(seen, [gr.DEFAULT_MODEL] * 3)
        self.assertNotIn(FAKE_KEY, out)
        saved = self.load(self.path("data", "evaluations.json"))["evaluations"]
        self.assertEqual(len(saved), 3)
        self.assertTrue(all(e["reviewer"] == "ai" for e in saved))
        self.assertEqual(self.cli("validate")[1].strip(), "valid")
        code, out, _ = self.cli("--json", "post")
        self.assertEqual((code, json.loads(out)["status"]), (0, "ok"))
        self.assertEqual(self.cli("validate")[1].strip(), "valid")
        code, out, _ = self.cli("--json", "pre")
        self.assertEqual(json.loads(out)["queued"], 1)
        runs = self.load(self.path("data", "run_log.json"))["runs"]
        self.assertIn("review", [r["command"] for r in runs])
        self.assertNotIn(FAKE_KEY, self.read(self.path("data", "run_log.json")))

    def test_malformed_reply_skips_that_grant_and_keeps_the_rest(self):
        os.environ["XAI_API_KEY"] = FAKE_KEY
        replies = iter(["this is not JSON", json.dumps(GOOD)])
        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen",
                        lambda request, timeout=None: FakeResponse(api_reply(next(replies)))):
            code, out, err = self.cli("--json", "review", "--provider", "xai", "--limit", "2")
        self.assertEqual(code, 2)
        result = json.loads(out)
        self.assertEqual((result["status"], result["reviewed"], len(result["failed"])), ("partial", 1, 1))
        self.assertIn(result["failed"][0]["grant_id"], err)
        saved = self.load(self.path("data", "evaluations.json"))["evaluations"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(self.cli("validate")[1].strip(), "valid")

    def test_api_failure_aborts_without_saving(self):
        os.environ["XAI_API_KEY"] = FAKE_KEY

        def http_error(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", http_error):
            code, _, err = self.cli("review", "--provider", "xai")
        self.assertEqual(code, 2)
        self.assertIn("HTTP 429", err)
        self.assertNotIn(FAKE_KEY, err)
        self.assertEqual(self.load(self.path("data", "evaluations.json"))["evaluations"], [])

    def test_api_failure_midway_keeps_completed_reviews(self):
        os.environ["XAI_API_KEY"] = FAKE_KEY
        calls = []

        def flaky(request, timeout=None):
            calls.append(1)
            if len(calls) == 2:
                raise urllib.error.HTTPError(request.full_url, 500, "Server Error", {}, None)
            return FakeResponse(api_reply(json.dumps(GOOD)))

        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen", flaky):
            code, _, err = self.cli("review", "--provider", "xai", "--limit", "3")
        self.assertEqual((code, len(calls)), (2, 2))
        self.assertIn("HTTP 500", err)
        self.assertEqual(len(self.load(self.path("data", "evaluations.json"))["evaluations"]), 1)
        self.assertEqual(self.cli("validate")[1].strip(), "valid")
        self.assertEqual(self.load(self.path("data", "run_log.json"))["runs"][-1]["status"], "error")

    def test_review_replaces_an_existing_ai_evaluation(self):
        os.environ["XAI_API_KEY"] = FAKE_KEY
        with mock.patch("grants_radar.grok_reviewer.urllib.request.urlopen",
                        lambda request, timeout=None: FakeResponse(api_reply(json.dumps(GOOD)))):
            self.cli("review", "--provider", "xai", "--limit", "1")
            self.cli("pre", "--force")
            self.cli("review", "--provider", "xai", "--limit", "1")
        saved = self.load(self.path("data", "evaluations.json"))["evaluations"]
        self.assertEqual(len({e["grant_id"] for e in saved}), len(saved))
        self.assertEqual(len(saved), 2)

    def test_deterministic_pipeline_needs_no_key(self):
        self.assertEqual(self.cli("post")[0], 0)  # deterministic path works without any key


if __name__ == "__main__":
    unittest.main()
