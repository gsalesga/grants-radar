"""Deterministic weekly coordinator: fetch -> pre -> (AI/human review) -> post.

Every step is fingerprinted with SHA-256:
* "pre" hashes its inputs (grants, reviews, scoring config and the reference
  date). If nothing relevant changed, the review queue is not regenerated.
* "post" hashes the dashboard content. If it matches the last published
  fingerprint, dashboard.json, alerts.json and dashboard.html are left untouched.
Every command appends an entry to data/run_log.json.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from . import __version__
from .alerts import build_alerts
from .bdns import BdnsClient, normalize, normalize_sweep
from .config import (DATA_NOTICE, default_config, default_sources, load_config, load_sources,
                     scoring_view)
from .dashboard import render_html
from .feeds import collect, matches, parse_feed, to_grant
from .schema import validate_records
from .scoring import days_left, evaluate, grant_fingerprint
from .util import fingerprint, load_json, now_utc, save_json, save_text

REVIEWERS = ("ai", "human")


class PipelineError(RuntimeError):
    pass


@dataclass
class Paths:
    root: str
    config: str
    sources: str
    data: str
    reports: str

    def data_file(self, name: str) -> str:
        return os.path.join(self.data, name)

    def report_file(self, name: str) -> str:
        return os.path.join(self.reports, name)

    @property
    def grants(self): return self.data_file("grants.json")
    @property
    def evaluations(self): return self.data_file("evaluations.json")
    @property
    def tracking(self): return self.data_file("tracking.json")
    @property
    def state(self): return self.data_file("state.json")
    @property
    def run_log(self): return self.data_file("run_log.json")
    @property
    def queue(self): return self.report_file("review_queue.json")
    @property
    def dashboard_json(self): return self.report_file("dashboard.json")
    @property
    def dashboard_html(self): return self.report_file("dashboard.html")
    @property
    def alerts_json(self): return self.report_file("alerts.json")


def resolve_paths(directory=None, config=None, sources=None, env=None) -> Paths:
    """CLI flags win over GRANTS_RADAR_* environment variables, which win over defaults."""
    env = os.environ if env is None else env
    root = os.path.abspath(directory or env.get("GRANTS_RADAR_DIR") or ".")
    return Paths(
        root=root,
        config=os.path.abspath(config or env.get("GRANTS_RADAR_CONFIG") or os.path.join(root, "config.json")),
        sources=os.path.abspath(sources or env.get("GRANTS_RADAR_SOURCES") or os.path.join(root, "sources.json")),
        data=os.path.abspath(env.get("GRANTS_RADAR_DATA_DIR") or os.path.join(root, "data")),
        reports=os.path.abspath(env.get("GRANTS_RADAR_REPORTS_DIR") or os.path.join(root, "reports")),
    )


# ------------------------------------------------------------------ storage
def load_grants(paths: Paths) -> list:
    return (load_json(paths.grants, {"grants": []}) or {}).get("grants", [])


def load_evaluations(paths: Paths) -> list:
    return (load_json(paths.evaluations, {"evaluations": []}) or {}).get("evaluations", [])


def load_tracking(paths: Paths) -> list:
    return (load_json(paths.tracking, {"items": []}) or {}).get("items", [])


def load_state(paths: Paths) -> dict:
    return load_json(paths.state, {}) or {}


def log_run(paths: Paths, entry: dict) -> dict:
    log = load_json(paths.run_log, {"runs": []}) or {"runs": []}
    record = {"run_id": uuid.uuid4().hex[:12], "version": __version__, **entry, "finished_at": now_utc()}
    log["runs"].append(record)
    save_json(paths.run_log, log)
    return record


# ------------------------------------------------------------------ init
def init(paths: Paths, force: bool = False) -> dict:
    created = []
    for folder in (paths.root, paths.data, paths.reports):
        os.makedirs(folder, exist_ok=True)
    for path, content in ((paths.config, default_config()), (paths.sources, default_sources())):
        if force or not os.path.exists(path):
            save_json(path, content)
            created.append(path)
    for path, content in ((paths.grants, {"grants": []}), (paths.evaluations, {"evaluations": []}),
                          (paths.tracking, {"items": []}), (paths.run_log, {"runs": []})):
        if not os.path.exists(path):
            save_json(path, content)
            created.append(path)
    return {"status": "ok", "created": [os.path.relpath(p, paths.root) for p in created]}


# ------------------------------------------------------------------ fetch
def _load_fixture(path: str) -> tuple[list, dict]:
    fixture = load_json(path)
    if fixture is None:
        raise PipelineError(f"fixture not found: {path}")
    base = os.path.dirname(os.path.abspath(path))
    grants = [normalize(item["search"], item.get("detail"), item.get("segments", ["fixture"]))
              for item in fixture.get("bdns", [])]
    meta = {"fixture": os.path.basename(path), "bdns": len(grants)}
    for feed in fixture.get("feeds", []):
        with open(os.path.join(base, feed["xml"]), "rb") as fh:
            items = parse_feed(fh.read())
        source = {"id": feed["source"], "region": feed.get("region"), "organization": feed.get("organization")}
        kept = [to_grant(i, source) for i in items if matches(i, feed.get("match_keywords"))]
        grants.extend(kept)
        meta[f"feed:{feed['source']}"] = len(kept)
    return grants, meta


def merge_grants(existing: list, incoming: list, today: date) -> tuple[list, int, int]:
    by_id = {g["id"]: g for g in existing}
    added = updated = 0
    for grant in incoming:
        previous = by_id.get(grant["id"])
        record = dict(grant)
        if previous is None:
            record["first_seen"] = today.isoformat()
            added += 1
        else:
            record["first_seen"] = previous.get("first_seen", today.isoformat())
            record["segments"] = sorted(set(previous.get("segments", [])) | set(grant.get("segments", [])))
            if grant_fingerprint(record) != grant_fingerprint(previous):
                updated += 1
        record["last_seen"] = today.isoformat()
        by_id[grant["id"]] = record
    return [by_id[k] for k in sorted(by_id)], added, updated


def fetch(paths: Paths, today: date, offline_fixture: str | None = None, since: date | None = None,
          client: BdnsClient | None = None, feed_transport=None) -> dict:
    started = now_utc()
    if offline_fixture:
        incoming, meta = _load_fixture(offline_fixture)
    else:
        sources = load_sources(paths.sources)
        incoming, meta = [], {}
        bdns_cfg = sources.get("bdns", {})
        if bdns_cfg.get("enabled", True):
            client = client or BdnsClient(base_url=bdns_cfg.get("base_url") or "https://www.infosubvenciones.es/bdnstrans/api")
            window = since or (today - timedelta(days=int(bdns_cfg.get("lookback_days", 30))))
            found, seg_meta = client.sweep(bdns_cfg.get("segments", []), since=window,
                                           page_size=int(bdns_cfg.get("page_size", 50)),
                                           max_pages=int(bdns_cfg.get("max_pages", 10)),
                                           fetch_details=bool(bdns_cfg.get("fetch_details", True)))
            incoming.extend(normalize_sweep(found))
            meta["bdns"] = seg_meta
        feed_grants, feed_meta = collect(sources.get("feeds", []), transport=feed_transport)
        incoming.extend(feed_grants)
        meta["feeds"] = feed_meta
    merged, added, updated = merge_grants(load_grants(paths), incoming, today)
    save_json(paths.grants, {"_notice": DATA_NOTICE, "grants": merged})
    summary = {"status": "ok", "received": len(incoming), "added": added, "updated": updated,
               "total": len(merged), "sources": meta}
    log_run(paths, {"command": "fetch", "started_at": started, "today": today.isoformat(), "status": "ok",
                    "input_sha256": None, "output_sha256": fingerprint([grant_fingerprint(g) for g in merged]),
                    "counts": {"received": len(incoming), "added": added, "updated": updated, "total": len(merged)}})
    return summary


# ------------------------------------------------------------------ pre
def _reviewed(evaluations: list) -> dict:
    return {e["grant_id"]: e for e in evaluations if e.get("reviewer") in REVIEWERS}


def pre(paths: Paths, today: date, force: bool = False) -> dict:
    started = now_utc()
    config = load_config(paths.config)
    grants = load_grants(paths)
    evaluations = load_evaluations(paths)
    input_sha = fingerprint({
        "grants": sorted(grant_fingerprint(g) for g in grants),
        "evaluations": evaluations,
        "scoring": scoring_view(config),
        "today": today.isoformat(),
    })
    state = load_state(paths)
    if not force and state.get("pre_input_sha256") == input_sha and os.path.exists(paths.queue):
        queue = load_json(paths.queue, {})
        summary = {"status": "unchanged", "queued": len(queue.get("items", [])), "input_sha256": input_sha}
        log_run(paths, {"command": "pre", "started_at": started, "today": today.isoformat(), "status": "unchanged",
                        "input_sha256": input_sha, "output_sha256": state.get("pre_output_sha256"),
                        "counts": {"queued": summary["queued"]}})
        return summary
    reviewed = _reviewed(evaluations)
    items, discarded = [], 0
    for grant in grants:
        rules = evaluate(grant, config, today)
        if rules["decision"] == "discard":
            discarded += 1
            continue
        review = reviewed.get(grant["id"])
        if review and review.get("grant_sha256") == rules["grant_sha256"]:
            continue
        items.append({"grant": grant, "rules_evaluation": rules,
                      "previous_review": review})
    items.sort(key=lambda i: (-i["rules_evaluation"]["score"], i["grant"]["id"]))
    queue = {
        "generated_for": today.isoformat(),
        "input_sha256": input_sha,
        "instructions": ("For each item, confirm or override 'decision' (pursue | watch | discard), "
                         "adjust sub-scores if needed, add 'reasons', set 'reviewer' to 'ai' or 'human', "
                         "keep 'grant_sha256' and save the result in data/evaluations.json. "
                         "Then run 'post'."),
        "items": items,
    }
    output_sha = fingerprint(queue)
    save_json(paths.queue, queue)
    state.update({"pre_input_sha256": input_sha, "pre_output_sha256": output_sha})
    save_json(paths.state, state)
    log_run(paths, {"command": "pre", "started_at": started, "today": today.isoformat(), "status": "ok",
                    "input_sha256": input_sha, "output_sha256": output_sha,
                    "counts": {"grants": len(grants), "queued": len(items), "discarded_by_rules": discarded}})
    return {"status": "ok", "queued": len(items), "discarded_by_rules": discarded, "input_sha256": input_sha}


# ------------------------------------------------------------------ validate
def validate_all(paths: Paths) -> list:
    errors = []
    grants = load_grants(paths)
    evaluations = load_evaluations(paths)
    tracking = load_tracking(paths)
    errors += validate_records(grants, "grant", "grants")
    errors += validate_records(evaluations, "evaluation", "evaluations")
    errors += validate_records(tracking, "tracking", "tracking")
    errors += validate_records((load_json(paths.run_log, {"runs": []}) or {}).get("runs", []), "run_log", "run_log")
    ids = [g.get("id") for g in grants]
    if len(ids) != len(set(ids)):
        errors.append("grants: duplicated ids")
    known = set(ids)
    for label, records in (("evaluations", evaluations), ("tracking", tracking)):
        seen = set()
        for record in records:
            gid = record.get("grant_id")
            if gid not in known:
                errors.append(f"{label}: unknown grant_id {gid!r}")
            if gid in seen:
                errors.append(f"{label}: duplicated grant_id {gid!r}")
            seen.add(gid)
    return errors


# ------------------------------------------------------------------ post
def final_evaluations(grants: list, evaluations: list, config: dict, today: date) -> list:
    reviewed = _reviewed(evaluations)
    out = []
    for grant in grants:
        review = reviewed.get(grant["id"])
        out.append(review if review else evaluate(grant, config, today))
    return out


def sync_tracking(grants: list, evaluations: list, tracking: list, today: date) -> tuple[list, bool]:
    by_id = {t["grant_id"]: dict(t) for t in tracking}
    by_eval = {e["grant_id"]: e for e in evaluations}
    changed = False
    for grant in grants:
        item = by_id.get(grant["id"])
        if item is None:
            item = {"grant_id": grant["id"], "status": "new", "updated_on": today.isoformat(), "notes": ""}
            by_id[grant["id"]] = item
            changed = True
        status = item["status"]
        evaluation = by_eval.get(grant["id"])
        decision = evaluation["decision"] if evaluation else None
        left = days_left(grant, today)
        new_status = status
        if left is not None and left < 0 and status in ("new", "reviewing"):
            new_status = "closed"
        elif decision == "pursue" and status in ("new", "reviewing"):
            new_status = "pursuing"
        elif decision == "pursue" and status == "discarded" and evaluation.get("reviewer") in REVIEWERS:
            new_status = "pursuing"
        elif decision == "watch" and status == "new":
            new_status = "reviewing"
        elif decision == "discard" and status in ("new", "reviewing"):
            new_status = "discarded"
        if new_status != status:
            item["status"] = new_status
            item["updated_on"] = today.isoformat()
            changed = True
    return [by_id[k] for k in sorted(by_id)], changed


def build_dashboard(grants: list, evaluations: list, tracking: list, alerts: list, config: dict, today: date) -> dict:
    by_eval = {e["grant_id"]: e for e in evaluations}
    by_status = {t["grant_id"]: t["status"] for t in tracking}
    rows = []
    for grant in grants:
        e = by_eval[grant["id"]]
        rows.append({
            "id": grant["id"], "title": grant["title"], "organization": grant["organization"],
            "source": grant["source"], "url": grant.get("url"), "close_date": grant.get("close_date"),
            "deadline_text": grant.get("deadline_text"), "days_left": days_left(grant, today),
            "score": e["score"], "decision": e["decision"], "reviewer": e["reviewer"],
            "status": by_status.get(grant["id"], "new"), "reasons": e.get("reasons", []),
        })
    rows.sort(key=lambda r: (-r["score"], r["id"]))
    count = lambda key, value: sum(1 for r in rows if r[key] == value)  # noqa: E731
    return {
        "version": __version__,
        "today": today.isoformat(),
        "profile": config["profile"].get("name", "profile"),
        "notice": DATA_NOTICE,
        "kpis": {
            "grants": len(rows),
            "pursue": count("decision", "pursue"),
            "watch": count("decision", "watch"),
            "discard": count("decision", "discard"),
            "pursuing": count("status", "pursuing"),
            "critical_alerts": sum(1 for a in alerts if a["severity"] == "critical"),
            "alerts": len(alerts),
        },
        "alerts": alerts,
        "grants": rows,
    }


def post(paths: Paths, today: date, force: bool = False) -> dict:
    started = now_utc()
    errors = validate_all(paths)
    if errors:
        log_run(paths, {"command": "post", "started_at": started, "today": today.isoformat(), "status": "error",
                        "input_sha256": None, "output_sha256": None, "counts": {"errors": len(errors)},
                        "message": errors[0]})
        raise PipelineError(f"validation failed with {len(errors)} error(s); first: {errors[0]}")
    config = load_config(paths.config)
    grants = load_grants(paths)
    evaluations = final_evaluations(grants, load_evaluations(paths), config, today)
    tracking, tracking_changed = sync_tracking(grants, evaluations, load_tracking(paths), today)
    if tracking_changed:
        save_json(paths.tracking, {"items": tracking})
    alerts = build_alerts(grants, evaluations, tracking, config, today)
    dashboard = build_dashboard(grants, evaluations, tracking, alerts, config, today)
    output_sha = fingerprint(dashboard)
    state = load_state(paths)
    outputs = (paths.dashboard_json, paths.dashboard_html, paths.alerts_json)
    if not force and state.get("dashboard_sha256") == output_sha and all(os.path.exists(p) for p in outputs):
        status = "unchanged"
    else:
        save_json(paths.dashboard_json, dashboard)
        save_json(paths.alerts_json, {"today": today.isoformat(), "alerts": alerts})
        save_text(paths.dashboard_html, render_html(dashboard))
        state["dashboard_sha256"] = output_sha
        state["published_on"] = today.isoformat()
        save_json(paths.state, state)
        status = "ok"
    log_run(paths, {"command": "post", "started_at": started, "today": today.isoformat(), "status": status,
                    "input_sha256": state.get("pre_input_sha256"), "output_sha256": output_sha,
                    "counts": {"grants": len(grants), "alerts": len(alerts)}})
    return {"status": status, "alerts": len(alerts), "dashboard_sha256": output_sha, "kpis": dashboard["kpis"]}


# ------------------------------------------------------------------ alerts / dashboard
def current_alerts(paths: Paths, today: date) -> list:
    config = load_config(paths.config)
    grants = load_grants(paths)
    evaluations = final_evaluations(grants, load_evaluations(paths), config, today)
    tracking, _ = sync_tracking(grants, evaluations, load_tracking(paths), today)
    return build_alerts(grants, evaluations, tracking, config, today)


def render_dashboard(paths: Paths, output: str | None = None) -> str:
    dashboard = load_json(paths.dashboard_json)
    if dashboard is None:
        raise PipelineError("reports/dashboard.json not found: run 'post' first")
    target = os.path.abspath(output) if output else paths.dashboard_html
    save_text(target, render_html(dashboard))
    return target
