#!/usr/bin/env python3
"""End-to-end offline demo with fictional data (no network access).

Steps: init -> fetch (offline fixture) -> pre -> pre again (unchanged) ->
fictional AI review -> post -> post again (unchanged) -> alerts -> validate ->
render-dashboard.

The reference date is fixed (2026-03-02) so the demo is reproducible.
Usage: python3 examples/fictional_workflow.py [--keep DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "examples", "fictional_grants.json")
TODAY = "2026-03-02"

# Fictional reviewer decisions standing in for the AI/human review step.
FICTIONAL_REVIEWS = {
    "BDNS-000002": {"decision": "pursue", "reasons": ["Fictional review: strong fit despite consortium effort"]},
    "BDNS-000006": {"decision": "watch", "reasons": ["Fictional review: wait for the regulatory bases"]},
}


def cli(work: str, *args: str) -> dict:
    env = dict(os.environ, PYTHONPATH=ROOT, GRANTS_RADAR_TODAY=TODAY)
    for key in ("GRANTS_RADAR_DIR", "GRANTS_RADAR_CONFIG", "GRANTS_RADAR_SOURCES",
                "GRANTS_RADAR_DATA_DIR", "GRANTS_RADAR_REPORTS_DIR"):
        env.pop(key, None)
    proc = subprocess.run([sys.executable, "-m", "grants_radar", "--dir", work, "--json", *args],
                          capture_output=True, text=True, env=env, cwd=ROOT)
    if proc.returncode != 0:
        raise SystemExit(f"command {args} failed ({proc.returncode}): {proc.stderr or proc.stdout}")
    return json.loads(proc.stdout)


def sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def check(step: int, label: str, condition: bool) -> None:
    print(f"[{step:02d}] {'OK  ' if condition else 'FAIL'} {label}")
    if not condition:
        raise SystemExit(1)


def run(work: str) -> None:
    r = cli(work, "init")
    check(1, f"init created {len(r['created'])} files", len(r["created"]) >= 6)
    r = cli(work, "fetch", "--offline-fixture", FIXTURE)
    check(2, f"fetch: {r['received']} fictional grants received", r["received"] == 7 and r["added"] == 7)
    r = cli(work, "pre")
    check(3, f"pre: {r['queued']} grants queued for review, {r['discarded_by_rules']} discarded by rules",
          r["status"] == "ok" and r["queued"] == 4 and r["discarded_by_rules"] == 3)
    r = cli(work, "pre")
    check(4, "pre again with the same inputs: unchanged (SHA-256)", r["status"] == "unchanged")

    with open(os.path.join(work, "reports", "review_queue.json"), encoding="utf-8") as fh:
        queue = json.load(fh)
    evaluations = []
    for item in queue["items"]:
        evaluation = dict(item["rules_evaluation"], reviewer="ai")
        override = FICTIONAL_REVIEWS.get(evaluation["grant_id"])
        if override:
            evaluation.update(decision=override["decision"], reasons=evaluation["reasons"] + override["reasons"])
        evaluations.append(evaluation)
    with open(os.path.join(work, "data", "evaluations.json"), "w", encoding="utf-8") as fh:
        json.dump({"evaluations": evaluations}, fh, indent=2)
    check(5, f"fictional AI review saved for {len(evaluations)} grants", len(evaluations) == 4)

    r = cli(work, "post")
    check(6, f"post: dashboard published, {r['alerts']} alerts, {r['kpis']['pursue']} to pursue",
          r["status"] == "ok" and r["kpis"]["pursue"] == 2)
    html = os.path.join(work, "reports", "dashboard.html")
    before = sha(html)
    r = cli(work, "post")
    check(7, "post again without changes: unchanged, HTML not regenerated",
          r["status"] == "unchanged" and sha(html) == before)
    r = cli(work, "pre")
    check(8, f"pre after review: {r['queued']} grants left in the queue", r["status"] == "ok" and r["queued"] == 0)
    r = cli(work, "alerts")
    types = sorted({a["type"] for a in r["alerts"]})
    check(9, f"alerts: {', '.join(types)}",
          {"deadline_critical", "deadline_warning", "unreliable_open_flag"} <= set(types))
    r = cli(work, "validate")
    check(10, "validate: all data files match the JSON schemas", r["valid"] is True)
    r = cli(work, "render-dashboard")
    with open(r["output"], encoding="utf-8") as fh:
        page = fh.read()
    check(11, "render-dashboard: self-contained HTML",
          "BDNS-000001" in page and "<script" not in page and "http-equiv" not in page)
    print("Demo finished: 11/11 steps OK.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", help="keep the working directory here instead of a temp folder")
    args = parser.parse_args()
    if args.keep:
        os.makedirs(args.keep, exist_ok=True)
        run(os.path.abspath(args.keep))
        print(f"Working directory kept in {os.path.abspath(args.keep)}")
    else:
        with tempfile.TemporaryDirectory(prefix="grants-radar-demo-") as work:
            run(work)
    return 0


if __name__ == "__main__":
    sys.exit(main())
