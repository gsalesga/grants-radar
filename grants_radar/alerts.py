"""Deadline, expiry and data-quality alerts.

Alert types:
  deadline_critical       close date within thresholds.deadline_critical_days
  deadline_warning        close date within thresholds.deadline_warning_days
  expired_while_pursuing  deadline passed while the grant is tracked as "pursuing"
  stale_review            AI/human review older than thresholds.stale_review_days
  review_outdated         grant content changed after the review (SHA-256 mismatch)
  unreliable_open_flag    BDNS says "open" but the close date has passed
"""
from __future__ import annotations

from datetime import date

from .scoring import days_left, grant_fingerprint
from .util import parse_date

SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}
SKIP_STATUSES = ("discarded", "submitted")


def _alert(kind: str, severity: str, grant: dict, left, message: str) -> dict:
    return {"type": kind, "severity": severity, "grant_id": grant["id"], "title": grant.get("title", ""),
            "days_left": left, "message": message}


def build_alerts(grants: list, evaluations: list, tracking: list, config: dict, today: date) -> list:
    thresholds = config["thresholds"]
    by_eval = {e["grant_id"]: e for e in evaluations}
    by_status = {t["grant_id"]: t.get("status", "new") for t in tracking}
    alerts = []
    for grant in grants:
        left = days_left(grant, today)
        if grant.get("raw_open_flag") is True and left is not None and left < 0:
            alerts.append(_alert("unreliable_open_flag", "info", grant, left,
                                 "Source flags the call as open but its close date has passed."))
        status = by_status.get(grant["id"], "new")
        if status in SKIP_STATUSES:
            continue
        evaluation = by_eval.get(grant["id"])
        if evaluation and evaluation.get("decision") == "discard":
            continue
        if left is not None:
            if left < 0 and status == "pursuing":
                alerts.append(_alert("expired_while_pursuing", "critical", grant, left,
                                     "Deadline passed while the grant was being pursued."))
            elif 0 <= left <= thresholds["deadline_critical_days"]:
                alerts.append(_alert("deadline_critical", "critical", grant, left, f"Closes in {left} day(s)."))
            elif 0 <= left <= thresholds["deadline_warning_days"]:
                alerts.append(_alert("deadline_warning", "warning", grant, left, f"Closes in {left} day(s)."))
        if evaluation and evaluation.get("reviewer") in ("ai", "human"):
            reviewed = parse_date(evaluation.get("evaluated_on"))
            if reviewed and (today - reviewed).days > thresholds["stale_review_days"]:
                alerts.append(_alert("stale_review", "warning", grant, left,
                                     f"Last review on {reviewed.isoformat()}; review it again."))
            if evaluation.get("grant_sha256") and evaluation["grant_sha256"] != grant_fingerprint(grant):
                alerts.append(_alert("review_outdated", "warning", grant, left,
                                     "The grant changed after it was reviewed."))
    alerts.sort(key=lambda a: (SEVERITY_RANK[a["severity"]], a["days_left"] is None,
                               a["days_left"] if a["days_left"] is not None else 0, a["grant_id"], a["type"]))
    return alerts
