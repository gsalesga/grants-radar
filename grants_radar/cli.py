"""Command line interface: python3 -m grants_radar <command> [options]."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date

from . import __version__
from .config import ConfigError
from .pipeline import (PipelineError, current_alerts, fetch, init, post, pre, render_dashboard,
                       resolve_paths, validate_all)
from .util import parse_date


def _today(value: str | None) -> date:
    raw = value or os.environ.get("GRANTS_RADAR_TODAY")
    if not raw:
        return date.today()
    parsed = parse_date(raw)
    if parsed is None:
        raise SystemExit(f"invalid date: {raw!r} (use YYYY-MM-DD)")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="grants-radar",
                                     description="Deterministic, auditable radar for public grant calls.")
    parser.add_argument("--version", action="version", version=f"grants-radar {__version__}")
    parser.add_argument("--dir", help="working directory (env GRANTS_RADAR_DIR, default: .)")
    parser.add_argument("--config", help="config file (env GRANTS_RADAR_CONFIG, default: <dir>/config.json)")
    parser.add_argument("--sources", help="sources file (env GRANTS_RADAR_SOURCES, default: <dir>/sources.json)")
    parser.add_argument("--today", help="reference date YYYY-MM-DD (env GRANTS_RADAR_TODAY, default: today)")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="create the working directory with example config and sources")
    p.add_argument("--force", action="store_true", help="overwrite config.json and sources.json")
    p = sub.add_parser("fetch", help="collect calls from the BDNS API and official feeds")
    p.add_argument("--offline-fixture", help="read a local fixture instead of the network")
    p.add_argument("--since", help="BDNS registration date lower bound YYYY-MM-DD")
    p = sub.add_parser("pre", help="score with rules and write the review queue")
    p.add_argument("--force", action="store_true", help="ignore the input fingerprint")
    p = sub.add_parser("post", help="validate, sync tracking, alerts and dashboard")
    p.add_argument("--force", action="store_true", help="regenerate outputs even if unchanged")
    sub.add_parser("validate", help="validate data files against the JSON schemas")
    sub.add_parser("alerts", help="print current alerts")
    p = sub.add_parser("render-dashboard", help="render reports/dashboard.json as static HTML")
    p.add_argument("--output", help="HTML output path (default: reports/dashboard.html)")
    return parser


def _emit(args, payload: dict, text: str) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else text)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    paths = resolve_paths(args.dir, args.config, args.sources)
    try:
        if args.command == "init":
            result = init(paths, force=args.force)
            _emit(args, result, f"initialised {paths.root} ({len(result['created'])} file(s) created)")
        elif args.command == "fetch":
            since = parse_date(args.since) if args.since else None
            result = fetch(paths, _today(args.today), offline_fixture=args.offline_fixture, since=since)
            _emit(args, result, f"fetch: {result['received']} received, {result['added']} new, "
                                f"{result['updated']} updated, {result['total']} total")
        elif args.command == "pre":
            result = pre(paths, _today(args.today), force=args.force)
            _emit(args, result, f"pre: {result['status']}, {result['queued']} item(s) to review")
        elif args.command == "post":
            result = post(paths, _today(args.today), force=args.force)
            _emit(args, result, f"post: {result['status']}, {result['alerts']} alert(s), "
                                f"dashboard sha256 {result['dashboard_sha256'][:12]}")
        elif args.command == "validate":
            errors = validate_all(paths)
            _emit(args, {"valid": not errors, "errors": errors},
                  "valid" if not errors else "\n".join(["invalid:"] + errors))
            return 0 if not errors else 1
        elif args.command == "alerts":
            alerts = current_alerts(paths, _today(args.today))
            lines = [f"[{a['severity']}] {a['grant_id']} {a['type']}: {a['message']}" for a in alerts]
            _emit(args, {"alerts": alerts}, "\n".join(lines) if lines else "no alerts")
        elif args.command == "render-dashboard":
            target = render_dashboard(paths, args.output)
            _emit(args, {"status": "ok", "output": target}, f"dashboard written to {target}")
    except (ConfigError, PipelineError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
