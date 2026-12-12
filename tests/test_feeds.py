import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from grants_radar.feeds import collect, matches, parse_feed, to_grant

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Demo</title>
<item><title>Fictional grant for training</title><link>https://example.org/a</link>
<guid>A-1</guid><pubDate>Mon, 23 Feb 2026 08:00:00 +0100</pubDate><description>Aid for SMEs</description></item>
<item><title>Unrelated notice</title><link>https://example.org/b</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Demo</title>
<entry><title>Fictional aid programme</title><link href="https://example.org/c"/><id>urn:demo:c</id>
<updated>2026-02-24T10:00:00Z</updated><summary>Example summary</summary></entry></feed>"""


class FeedsTest(unittest.TestCase):
    def test_parse_rss(self):
        items = parse_feed(RSS)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["published"], "2026-02-23")
        self.assertEqual(items[0]["guid"], "A-1")
        self.assertEqual(items[1]["guid"], "https://example.org/b")

    def test_parse_atom(self):
        items = parse_feed(ATOM)
        self.assertEqual(items[0]["link"], "https://example.org/c")
        self.assertEqual(items[0]["published"], "2026-02-24")

    def test_keyword_filter(self):
        item = {"title": "Fictional GRANT", "summary": None}
        self.assertTrue(matches(item, ["grant"]))
        self.assertFalse(matches(item, ["voucher"]))
        self.assertTrue(matches(item, []))

    def test_to_grant_is_stable(self):
        source = {"id": "demo", "region": "National"}
        a = to_grant({"title": "x", "guid": "A-1"}, source)
        b = to_grant({"title": "changed title", "guid": "A-1"}, source)
        self.assertEqual(a["id"], b["id"])
        self.assertRegex(a["id"], r"^FEED-[0-9a-f]{12}$")
        self.assertEqual(a["source"], "feed:demo")
        self.assertEqual(a["regions"], ["National"])

    def test_collect_offline_and_errors(self):
        sources = [{"id": "demo", "url": "https://example.org/rss", "match_keywords": ["grant", "aid"]},
                   {"id": "broken", "url": "https://example.org/broken"},
                   {"id": "disabled", "url": "https://example.org/off", "enabled": False}]
        calls = []

        def transport(url, timeout):
            calls.append(url)
            return b"<not-xml"

        grants, meta = collect(sources, transport=transport, fixtures={"demo": RSS})
        self.assertEqual(len(grants), 1)
        self.assertEqual(meta["demo"], {"items": 2, "kept": 1})
        self.assertIn("error", meta["broken"])
        self.assertNotIn("disabled", meta)
        self.assertEqual(calls, ["https://example.org/broken"])


if __name__ == "__main__":
    unittest.main()
