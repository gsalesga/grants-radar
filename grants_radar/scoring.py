"""Rule-based eligibility and 0-100 scoring, driven only by the config file.

score = w_eligibility * eligibility + w_interest * interest
      + w_urgency * urgency + w_effort * (100 - effort)

A grant with eligibility 0 or a past deadline always scores 0 and is
discarded. Rules give a first pass; an AI or human reviewer may override the
decision during the review step.
"""
from __future__ import annotations

from datetime import date

from .util import fingerprint, parse_date

VOLATILE_GRANT_KEYS = ("first_seen", "last_seen")


def grant_fingerprint(grant: dict) -> str:
    """SHA-256 of the grant content, ignoring bookkeeping fields."""
    return fingerprint({k: v for k, v in grant.items() if k not in VOLATILE_GRANT_KEYS})


def _round(value: float) -> int:
    return int(value + 0.5)


def _text(grant: dict) -> str:
    parts = [grant.get("title") or "", grant.get("purpose") or "", " ".join(grant.get("beneficiaries") or [])]
    return " ".join(parts).lower()


def eligibility(grant: dict, profile: dict, text: str | None = None) -> tuple[int, list]:
    text = text if text is not None else _text(grant)
    for keyword in profile.get("exclude_keywords", []):
        if keyword.lower() in text:
            return 0, [f"excluded keyword: {keyword}"]
    budget = grant.get("budget")
    if budget is not None and budget < (profile.get("min_budget") or 0):
        return 0, ["budget below profile minimum"]
    reasons = []
    wanted_regions = [r.lower() for r in profile.get("regions", [])]
    regions = [r.lower() for r in grant.get("regions") or []]
    if not regions:
        region_points = 25
        reasons.append("region unknown")
    elif any(w in r for r in regions for w in wanted_regions):
        region_points = 50
        reasons.append("region match")
    else:
        return 0, ["region outside profile"]
    wanted_types = [b.lower() for b in profile.get("beneficiary_types", [])]
    beneficiaries = [b.lower() for b in grant.get("beneficiaries") or []]
    if not beneficiaries:
        beneficiary_points = 25
        reasons.append("beneficiaries unknown")
    elif any(w in b for b in beneficiaries for w in wanted_types):
        beneficiary_points = 50
        reasons.append("beneficiary match")
    else:
        return 0, ["beneficiary type outside profile"]
    return region_points + beneficiary_points, reasons


def interest(grant: dict, config: dict, text: str | None = None) -> tuple[int, list]:
    text = text if text is not None else _text(grant)
    points = 0.0
    reasons = []
    for keyword, weight in sorted(config["profile"].get("include_keywords", {}).items()):
        if keyword.lower() in text:
            points += float(weight)
            reasons.append(f"keyword: {keyword}")
    saturation = float(config.get("interest_saturation") or 1)
    return min(100, _round(points / saturation * 100)), reasons


def days_left(grant: dict, today: date) -> int | None:
    close = parse_date(grant.get("close_date"))
    return (close - today).days if close else None


def urgency(grant: dict, config: dict, today: date) -> tuple[int, list]:
    rules = config["urgency"]
    left = days_left(grant, today)
    if left is None:
        return int(rules.get("unknown_deadline", 30)), ["deadline unknown"]
    if left < 0:
        return 0, ["deadline passed"]
    for limit, points in sorted(rules.get("bands", []), key=lambda band: band[0]):
        if left <= limit:
            return int(points), [f"{left} days left"]
    return int(rules.get("default", 25)), [f"{left} days left"]


def effort(grant: dict, config: dict, text: str | None = None) -> tuple[int, list]:
    text = text if text is not None else _text(grant)
    rules = config["effort"]
    hits = {k: v for k, v in rules.get("keywords", {}).items() if k.lower() in text}
    if not hits:
        return int(rules.get("default", 50)), []
    keyword = max(sorted(hits), key=lambda k: hits[k])
    return int(hits[keyword]), [f"effort keyword: {keyword}"]


def decide(score: int, eligible: bool, thresholds: dict) -> str:
    if not eligible or score < thresholds["watch"]:
        return "discard"
    return "pursue" if score >= thresholds["pursue"] else "watch"


def evaluate(grant: dict, config: dict, today: date) -> dict:
    """Rule-based evaluation that matches grants_radar/schemas/evaluation.schema.json."""
    text = _text(grant)
    elig, r1 = eligibility(grant, config["profile"], text)
    inter, r2 = interest(grant, config, text)
    urg, r3 = urgency(grant, config, today)
    eff, r4 = effort(grant, config, text)
    weights = config["weights"]
    left = days_left(grant, today)
    closed = left is not None and left < 0
    if elig == 0 or closed:
        score = 0
    else:
        score = _round(weights["eligibility"] * elig + weights["interest"] * inter
                       + weights["urgency"] * urg + weights["effort"] * (100 - eff))
    return {
        "grant_id": grant["id"],
        "eligibility": elig,
        "interest": inter,
        "urgency": urg,
        "effort": eff,
        "score": score,
        "decision": decide(score, elig > 0 and not closed, config["thresholds"]),
        "reasons": r1 + r2 + r3 + r4,
        "reviewer": "rules",
        "evaluated_on": today.isoformat(),
        "grant_sha256": grant_fingerprint(grant),
    }
