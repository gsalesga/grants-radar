import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import date

from grants_radar.alerts import build_alerts
from grants_radar.config import default_config
from grants_radar.scoring import grant_fingerprint

TODAY = date(2026, 3, 2)


def grant(gid, close, flag=None, title="Example"):
    return {"id": gid, "title": title, "close_date": close, "raw_open_flag": flag}


def review(gid, decision="pursue", on="2026-03-01", sha=None, reviewer="ai"):
    return {"grant_id": gid, "decision": decision, "evaluated_on": on, "reviewer": reviewer, "grant_sha256": sha}


class AlertsTest(unittest.TestCase):
    def setUp(self):
        self.config = default_config()

    def kinds(self, grants, evaluations=(), tracking=()):
        return [(a["grant_id"], a["type"]) for a in build_alerts(list(grants), list(evaluations), list(tracking),
                                                                self.config, TODAY)]

    def test_deadline_bands_follow_thresholds(self):
        grants = [grant("BDNS-1", "2026-03-04"), grant("BDNS-2", "2026-03-12"), grant("BDNS-3", "2026-06-01")]
        self.assertEqual(self.kinds(grants), [("BDNS-1", "deadline_critical"), ("BDNS-2", "deadline_warning")])
        self.config["thresholds"]["deadline_warning_days"] = 120
        self.assertIn(("BDNS-3", "deadline_warning"), self.kinds(grants))

    def test_discarded_and_submitted_are_silent(self):
        grants = [grant("BDNS-1", "2026-03-04"), grant("BDNS-2", "2026-03-04")]
        evaluations = [review("BDNS-1", decision="discard")]
        tracking = [{"grant_id": "BDNS-2", "status": "submitted"}]
        self.assertEqual(self.kinds(grants, evaluations, tracking), [])

    def test_expired_while_pursuing(self):
        g = grant("BDNS-1", "2026-02-20")
        tracking = [{"grant_id": "BDNS-1", "status": "pursuing"}]
        self.assertEqual(self.kinds([g], [], tracking), [("BDNS-1", "expired_while_pursuing")])

    def test_unreliable_open_flag(self):
        self.assertEqual(self.kinds([grant("BDNS-1", "2026-01-31", flag=True)]),
                         [("BDNS-1", "unreliable_open_flag")])
        self.assertEqual(self.kinds([grant("BDNS-1", "2026-06-30", flag=True)]), [])

    def test_stale_and_outdated_reviews(self):
        g = grant("BDNS-1", None)
        fresh = review("BDNS-1", sha=grant_fingerprint(g))
        self.assertEqual(self.kinds([g], [fresh]), [])
        stale = review("BDNS-1", on="2025-11-01", sha=grant_fingerprint(g))
        self.assertEqual(self.kinds([g], [stale]), [("BDNS-1", "stale_review")])
        outdated = review("BDNS-1", sha="0" * 64)
        self.assertEqual(self.kinds([g], [outdated]), [("BDNS-1", "review_outdated")])

    def test_sorted_by_severity_then_days(self):
        grants = [grant("BDNS-3", "2026-03-10"), grant("BDNS-2", "2026-03-05"), grant("BDNS-1", "2026-03-03")]
        alerts = build_alerts(grants, [], [], self.config, TODAY)
        self.assertEqual([a["grant_id"] for a in alerts], ["BDNS-1", "BDNS-2", "BDNS-3"])
        self.assertEqual(alerts[0]["days_left"], 1)


if __name__ == "__main__":
    unittest.main()
