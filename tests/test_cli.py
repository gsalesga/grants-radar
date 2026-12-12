import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contextlib
import io
import json
import subprocess
import tempfile

from grants_radar import __version__
from grants_radar.cli import main
from grants_radar.config import DEFAULT_CONFIG, DEFAULT_SOURCES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "examples", "fictional_grants.json")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        return run("--dir", self.dir, "--today", "2026-03-02", *args)

    def test_full_command_sequence(self):
        self.assertEqual(self.cli("init")[0], 0)
        code, out, _ = self.cli("--json", "fetch", "--offline-fixture", FIXTURE)
        self.assertEqual((code, json.loads(out)["added"]), (0, 7))
        code, out, _ = self.cli("pre")
        self.assertEqual(code, 0)
        self.assertIn("item(s) to review", out)
        self.assertIn("unchanged", self.cli("pre")[1])
        code, out, _ = self.cli("--json", "post")
        self.assertEqual(json.loads(out)["status"], "ok")
        self.assertIn("unchanged", self.cli("post")[1])
        code, out, _ = self.cli("alerts")
        self.assertIn("[critical] BDNS-000001 deadline_critical", out)
        self.assertEqual(self.cli("validate")[1].strip(), "valid")
        code, out, _ = self.cli("--json", "render-dashboard")
        self.assertTrue(os.path.exists(json.loads(out)["output"]))

    def test_validate_returns_1_on_invalid_data(self):
        self.cli("init")
        with open(os.path.join(self.dir, "data", "tracking.json"), "w") as fh:
            json.dump({"items": [{"grant_id": "BDNS-1", "status": "unknown"}]}, fh)
        code, out, _ = self.cli("validate")
        self.assertEqual(code, 1)
        self.assertIn("invalid:", out)

    def test_errors_exit_with_2(self):
        code, _, err = self.cli("pre")
        self.assertEqual(code, 2)
        self.assertIn("config file not found", err)
        self.cli("init")
        self.assertEqual(self.cli("fetch", "--offline-fixture", "/nonexistent.json")[0], 2)
        self.assertEqual(self.cli("render-dashboard")[0], 2)

    def test_env_dir(self):
        os.environ["GRANTS_RADAR_DIR"] = self.dir
        try:
            self.assertEqual(run("init")[0], 0)
        finally:
            del os.environ["GRANTS_RADAR_DIR"]
        self.assertTrue(os.path.exists(os.path.join(self.dir, "config.json")))

    def test_example_files_match_defaults(self):
        with open(os.path.join(ROOT, "config.example.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), DEFAULT_CONFIG)
        with open(os.path.join(ROOT, "sources.example.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), DEFAULT_SOURCES)

    def test_module_entry_point(self):
        proc = subprocess.run([sys.executable, "-m", "grants_radar", "--version"], cwd=ROOT,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn(__version__, proc.stdout)


if __name__ == "__main__":
    unittest.main()
