import datetime as dt
import json
import unittest

import fetch_data as f


def chart(last, when, closes):
    return json.dumps({"chart": {"result": [{
        "meta": {"regularMarketPrice": last, "regularMarketTime": when, "gmtoffset": 0},
        "timestamp": [t for t, _ in closes],
        "indicators": {"quote": [{"close": [c for _, c in closes]}]}}]}})


class Tests(unittest.TestCase):
    D = 86400

    def test_change_uses_previous_day_not_todays_bar(self):
        q = f.parse_quote(chart(102, 10 * self.D + 50, [(8 * self.D, 90), (9 * self.D, 100), (10 * self.D, 102)]))
        self.assertEqual(q["chg_pct"], 2.0)

    def test_yield_change_in_bp_and_null_close_skipped(self):
        q = f.parse_quote(chart(4.25, 10 * self.D, [(8 * self.D, 4.20), (9 * self.D, None)]), True)
        self.assertEqual(q["chg_bp"], 5.0)

    def test_fred_skips_missing(self):
        r = f.parse_fred(b"observation_date,DGS2\n2026-12-23,3.9\n2026-12-24,4.0\n2026-12-25,.\n")
        self.assertEqual(r, {"last": 4.0, "date": "2026-12-24", "prev": 3.9})

    def test_feed_newest_first_and_drops_old(self):
        item = "<item><title>%s</title><pubDate>%s</pubDate><description>&lt;p&gt;Hi&lt;/p&gt;</description></item>"
        rss = "<rss><channel>" + item % ("old", "Mon, 02 Nov 2026 10:00:00 GMT") + item % ("a", "Mon, 28 Dec 2026 10:00:00 GMT") \
            + item % ("b", "Tue, 29 Dec 2026 10:00:00 GMT") + "</channel></rss>"
        eps = f.parse_feed(rss.encode(), dt.datetime(2026, 12, 29, 12, tzinfo=dt.timezone.utc))
        self.assertEqual([e["title"] for e in eps], ["b", "a"])
        self.assertEqual(eps[0]["text"], "Hi")

    def test_treasury_change_and_slope(self):
        t = f.parse_treasury(b'Date,"3 Mo","2 Yr","5 Yr","10 Yr","30 Yr"\n12/28/2026,4.5,4.85,4.87,5.04,5.44\n12/24/2026,4.46,4.80,4.86,5.04,5.43\n')
        self.assertEqual((t["chg_bp"]["2 Yr"], t["2s10s_bp"], t["2s10s_prev_bp"]), (5.0, 19.0, 24.0))

    def test_ms_page(self):
        page = b"<h1>Thoughts on the Market</h1><h2>A New Chance</h2><p>December 14, 2026</p>Blurb View Audio Transcript<b>Transcript</b> Mike: Hello."
        e = f.parse_ms_episode(page, "u")
        self.assertEqual((e["title"], e["published"], e["source_text"], e["text"]),
                         ("A New Chance", "Mon 2026-12-14", "full transcript", "Mike: Hello."))

    def test_lessons_advance_on_weekdays_and_wrap(self):
        s = f.LESSON_START  # a Wednesday
        got = [f.lesson_number(s + dt.timedelta(d), 60) for d in (0, 1, 2, 5, 84)]
        self.assertEqual(got, [1, 2, 3, 4, 1])


if __name__ == "__main__":
    unittest.main()
