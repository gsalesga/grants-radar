import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from grants_radar.dashboard import render_html


def dashboard(**kw):
    base = {"version": "0.1.0", "today": "2026-03-02", "profile": "Example", "notice": "Fictional notice",
            "kpis": {"grants": 1, "pursue": 1, "watch": 0, "pursuing": 1, "critical_alerts": 1, "alerts": 1},
            "alerts": [{"type": "deadline_critical", "severity": "critical", "grant_id": "BDNS-000001",
                        "title": "Example", "days_left": 3, "message": "Closes in 3 day(s)."}],
            "grants": [{"id": "BDNS-000001", "title": "<b>Example & Co</b>", "organization": "Example Foundation",
                        "source": "bdns", "url": "https://example.org/x", "close_date": "2026-03-05",
                        "deadline_text": None, "days_left": 3, "score": 86, "decision": "pursue",
                        "reviewer": "ai", "status": "pursuing", "reasons": ["region match"]}]}
    base.update(kw)
    return base


class DashboardTest(unittest.TestCase):
    def test_self_contained_and_escaped(self):
        html = render_html(dashboard())
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("&lt;b&gt;Example &amp; Co&lt;/b&gt;", html)
        self.assertNotIn("<b>Example", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<link", html)
        self.assertIn('href="https://example.org/x"', html)
        self.assertIn("width:86%", html)

    def test_unsafe_urls_are_not_linked(self):
        d = dashboard()
        d["grants"][0]["url"] = "javascript:alert(1)"
        self.assertNotIn("javascript:", render_html(d))

    def test_deterministic_and_empty_states(self):
        self.assertEqual(render_html(dashboard()), render_html(dashboard()))
        html = render_html(dashboard(alerts=[], grants=[]))
        self.assertIn("No alerts.", html)
        self.assertIn("No grants yet.", html)

    def test_unknown_deadline_shows_text(self):
        d = dashboard()
        d["grants"][0].update(close_date=None, days_left=None, deadline_text="Until budget is exhausted")
        self.assertIn("Until budget is exhausted", render_html(d))


if __name__ == "__main__":
    unittest.main()
