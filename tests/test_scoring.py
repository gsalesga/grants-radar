import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import date

from grants_radar.config import default_config
from grants_radar.scoring import (decide, effort, eligibility, evaluate, grant_fingerprint, interest,
                                  urgency)

TODAY = date(2026, 3, 2)


def grant(**kw):
    base = {"id": "BDNS-000001", "source": "bdns", "title": "Fictional digitalization vouchers",
            "organization": "Example Foundation", "regions": ["National"], "url": None,
            "published": None, "open_date": None, "close_date": "2026-03-05", "deadline_text": None,
            "budget": 1000.0, "beneficiaries": ["SME"], "purpose": None, "segments": [], "raw_open_flag": None}
    base.update(kw)
    return base


class ScoringTest(unittest.TestCase):
    def setUp(self):
        self.config = default_config()

    def test_eligibility_rules(self):
        profile = self.config["profile"]
        self.assertEqual(eligibility(grant(), profile)[0], 100)
        self.assertEqual(eligibility(grant(regions=[]), profile)[0], 75)
        self.assertEqual(eligibility(grant(regions=[], beneficiaries=[]), profile)[0], 50)
        self.assertEqual(eligibility(grant(regions=["RegionB"]), profile)[0], 0)
        self.assertEqual(eligibility(grant(beneficiaries=["Universities"]), profile)[0], 0)
        self.assertEqual(eligibility(grant(title="Fisheries aid"), profile)[0], 0)
        profile["min_budget"] = 5000
        self.assertEqual(eligibility(grant(), profile)[0], 0)

    def test_interest_saturates_at_100(self):
        self.assertEqual(interest(grant(), self.config)[0], 60)
        self.assertEqual(interest(grant(title="digitalization and innovation and training"), self.config)[0], 100)
        self.assertEqual(interest(grant(title="other"), self.config)[0], 0)

    def test_urgency_bands(self):
        c = self.config
        self.assertEqual(urgency(grant(close_date="2026-03-05"), c, TODAY)[0], 100)
        self.assertEqual(urgency(grant(close_date="2026-03-12"), c, TODAY)[0], 75)
        self.assertEqual(urgency(grant(close_date="2026-04-01"), c, TODAY)[0], 50)
        self.assertEqual(urgency(grant(close_date="2026-12-31"), c, TODAY)[0], 25)
        self.assertEqual(urgency(grant(close_date=None), c, TODAY)[0], 30)
        self.assertEqual(urgency(grant(close_date="2026-03-01"), c, TODAY)[0], 0)

    def test_effort_uses_highest_matching_keyword(self):
        self.assertEqual(effort(grant(title="voucher for a consortium"), self.config)[0], 85)
        self.assertEqual(effort(grant(title="plain"), self.config)[0], 50)

    def test_evaluate_full_score(self):
        e = evaluate(grant(), self.config, TODAY)
        # 0.4*100 + 0.3*60 + 0.2*100 + 0.1*(100-20) = 86
        self.assertEqual(e["score"], 86)
        self.assertEqual(e["decision"], "pursue")
        self.assertEqual(e["reviewer"], "rules")
        self.assertEqual(e["grant_sha256"], grant_fingerprint(grant()))

    def test_closed_or_ineligible_scores_zero(self):
        self.assertEqual(evaluate(grant(close_date="2026-02-01"), self.config, TODAY)["score"], 0)
        self.assertEqual(evaluate(grant(regions=["RegionB"]), self.config, TODAY)["decision"], "discard")

    def test_weights_and_thresholds_come_from_config(self):
        self.config["weights"] = {"eligibility": 1.0, "interest": 0.0, "urgency": 0.0, "effort": 0.0}
        self.config["thresholds"]["pursue"] = 101
        e = evaluate(grant(), self.config, TODAY)
        self.assertEqual(e["score"], 100)
        self.assertEqual(e["decision"], "watch")

    def test_decide(self):
        t = {"pursue": 70, "watch": 40}
        self.assertEqual(decide(70, True, t), "pursue")
        self.assertEqual(decide(69, True, t), "watch")
        self.assertEqual(decide(39, True, t), "discard")
        self.assertEqual(decide(90, False, t), "discard")

    def test_fingerprint_ignores_bookkeeping(self):
        self.assertEqual(grant_fingerprint(grant(first_seen="2026-01-01")), grant_fingerprint(grant(last_seen="x")))
        self.assertNotEqual(grant_fingerprint(grant()), grant_fingerprint(grant(close_date="2026-03-06")))


if __name__ == "__main__":
    unittest.main()
