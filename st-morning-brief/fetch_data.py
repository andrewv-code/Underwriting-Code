#!/usr/bin/env python3
"""Pull market levels and podcast episodes for the S&T morning brief.

Prints one JSON object. Standard library only. A source that fails is listed
under "errors"; its numbers are left out, never guessed.
"""
import csv
import datetime as dt
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from html import unescape
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
MS_SHOW = "Morgan Stanley: Thoughts on the Market"
MS_PAGE = "https://www.morganstanley.com/insights/podcasts/thoughts-on-the-market"
TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
            "{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
LESSON_START = dt.date(2026, 12, 30)

# group -> {label: Yahoo symbol}
MARKETS = {
    "US futures": {"S&P 500 fut": "ES=F", "Nasdaq 100 fut": "NQ=F", "Dow fut": "YM=F", "Russell 2000 fut": "RTY=F"},
    "US cash": {"S&P 500": "^GSPC", "Nasdaq Comp": "^IXIC", "Russell 2000": "^RUT", "VIX": "^VIX"},
    "Asia": {"Nikkei 225": "^N225", "Hang Seng": "^HSI", "Shanghai Comp": "000001.SS", "KOSPI": "^KS11", "ASX 200": "^AXJO"},
    "Europe": {"Euro Stoxx 50": "^STOXX50E", "DAX": "^GDAXI", "FTSE 100": "^FTSE", "CAC 40": "^FCHI"},
    "Rates (yield, %)": {"US 5Y": "^FVX", "US 10Y": "^TNX", "US 30Y": "^TYX"},
    "FX": {"DXY": "DX-Y.NYB", "EURUSD": "EURUSD=X", "USDJPY": "JPY=X", "GBPUSD": "GBPUSD=X", "USDCNH": "CNH=X"},
    "Commodities": {"WTI": "CL=F", "Brent": "BZ=F", "Gold": "GC=F", "Copper": "HG=F", "Nat gas": "NG=F"},
    "Crypto": {"Bitcoin": "BTC-USD"},
}
FRED = {
    "10Y real yield (%)": "DFII10",
    "10Y breakeven (%)": "T10YIE", "Fed funds upper (%)": "DFEDTARU", "SOFR (%)": "SOFR",
    "IG OAS (pp)": "BAMLC0A0CM", "HY OAS (pp)": "BAMLH0A0HYM2",
    "Unemployment (%)": "UNRATE", "Jobless claims": "ICSA",
}
# Apple's directory gives each show's current feed, so a moved feed still works.
PODCASTS = {
    "Goldman Sachs: The Markets": 1683802600,
    "Goldman Sachs: Exchanges": 948913991,
}


def get(url, tries=2):
    # Yahoo and the bank sites want a browser-style agent; FRED drops one.
    agent = "curl/8.5.0" if "stlouisfed" in url else "Mozilla/5.0"
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": agent}), timeout=15) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2)


def parse_quote(raw, is_yield=False):
    """Last price against the previous daily close."""
    res = json.loads(raw)["chart"]["result"][0]
    meta = res["meta"]
    last, when = meta["regularMarketPrice"], meta["regularMarketTime"]
    zone = dt.timezone(dt.timedelta(seconds=meta.get("gmtoffset", 0)))
    day = lambda ts: dt.datetime.fromtimestamp(ts, zone).date()
    closes = zip(res["timestamp"], res["indicators"]["quote"][0]["close"])
    prior = [c for ts, c in closes if c is not None and day(ts) < day(when)]
    out = {"last": round(last, 4), "as_of_et": dt.datetime.fromtimestamp(when, NY).strftime("%a %Y-%m-%d %H:%M")}
    if prior:
        prev = prior[-1]
        out["prev_close"] = round(prev, 4)
        if is_yield:
            out["chg_bp"] = round((last - prev) * 100, 1)
        else:
            out["chg_pct"] = round((last / prev - 1) * 100, 2)
    return out


def parse_fred(raw):
    rows = [(r[0], float(r[1])) for r in list(csv.reader(io.StringIO(raw.decode())))[1:] if r[1] not in (".", "")]
    out = {"last": rows[-1][1], "date": rows[-1][0]}
    if len(rows) > 1:
        out["prev"] = rows[-2][1]
    return out


def parse_treasury(raw):
    """Official daily curve: latest close, change in bp, and the 2s10s slope."""
    rows = list(csv.DictReader(io.StringIO(raw.decode())))[:2]
    new, old = [{k: float(r[k]) for k in ("3 Mo", "2 Yr", "5 Yr", "10 Yr", "30 Yr")} for r in rows]
    slope = lambda r: round((r["10 Yr"] - r["2 Yr"]) * 100, 1)
    return {"date": rows[0]["Date"], "prev_date": rows[1]["Date"], "yield_pct": new,
            "chg_bp": {k: round((new[k] - old[k]) * 100, 1) for k in new},
            "2s10s_bp": slope(new), "2s10s_prev_bp": slope(old)}


def page_text(raw):
    s = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", raw.decode(errors="ignore"))
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_ms_episode(raw, link):
    """Title, date and full transcript from a Morgan Stanley episode page."""
    m = re.search(r"Thoughts on the Market (.{3,150}?) (\w+ \d{1,2}, 20\d\d) (.*)", page_text(raw))
    if not m:
        raise ValueError(f"unexpected page layout: {link}")
    title, date, rest = m.groups()
    _, found, transcript = rest.partition("Transcript Transcript ")
    return {"title": title, "published": dt.datetime.strptime(date, "%B %d, %Y").strftime("%a %Y-%m-%d"),
            "link": link, "source_text": "full transcript" if found else "episode page, no transcript found",
            "text": (transcript or rest)[:12000]}


def fetch_ms(today, limit=8, days=14):
    raw = get(MS_PAGE).decode(errors="ignore")
    paths = dict.fromkeys(re.findall(r'"(/insights/podcasts/thoughts-on-the-market/[a-z0-9-]+)"', raw))
    links = ["https://www.morganstanley.com" + p for p in list(paths)[:limit]]
    with ThreadPoolExecutor(limit) as pool:
        eps = list(pool.map(lambda u: parse_ms_episode(get(u), u), links))
    cutoff = str(today - dt.timedelta(days=days))
    return sorted((e for e in eps if e["published"][4:] >= cutoff), key=lambda e: e["published"][4:], reverse=True)


def parse_feed(raw, now, days=21, limit=3):
    """Recent episodes, newest first."""
    eps = []
    for item in ET.fromstring(raw).iter("item"):
        published = parsedate_to_datetime(item.findtext("pubDate"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=dt.timezone.utc)
        if (now - published).days > days:
            continue
        body = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or item.findtext("description") or ""
        text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", body))).strip()
        eps.append((published, {
            "title": item.findtext("title"),
            "published": published.astimezone(NY).strftime("%a %Y-%m-%d"),
            "link": item.findtext("link") or "",
            "source_text": "episode description only",
            "text": text.split("The opinions and views expressed")[0][:3000],
        }))
    return [e for _, e in sorted(eps, key=lambda e: e[0], reverse=True)[:limit]]


def lesson_number(today, total):
    """1-based lesson for this weekday; wraps round at the end of the list."""
    days = (today - LESSON_START).days
    weekdays = sum((LESSON_START + dt.timedelta(d)).weekday() < 5 for d in range(max(days, 0)))
    return weekdays % total + 1


def main():
    now = dt.datetime.now(NY)
    out = {"generated_et": now.strftime("%A %Y-%m-%d %H:%M"), "markets": {}, "fred": {}, "podcasts": {}, "errors": []}

    def quote(job):
        group, label, sym = job
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=10d&interval=1d"
        return parse_quote(get(url), group.startswith("Rates"))

    def fred(job):
        start = now.date() - dt.timedelta(days=100)
        return parse_fred(get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={job[2]}&cosd={start}"))

    def treasury(job):
        year = now.year
        raw = get(TREASURY.format(y=year))
        if raw.count(b"\n") < 3:  # first sessions of January
            raw = raw.rstrip() + b"\n" + get(TREASURY.format(y=year - 1)).split(b"\n", 1)[1]
        return parse_treasury(raw)

    def podcast(job):
        if job[2] == MS_PAGE:
            return fetch_ms(now.date())
        found = json.loads(get(f"https://itunes.apple.com/lookup?id={job[2]}"))["results"][0]
        return parse_feed(get(found["feedUrl"]), now)

    def run(fn, jobs, bucket):
        def safe(job):
            try:
                return job, fn(job), None
            except Exception as e:
                return job, None, f"{job[1]}: {type(e).__name__}: {e}"
        with ThreadPoolExecutor(4) as pool:
            for (group, label, _), value, err in pool.map(safe, jobs):
                if err:
                    out["errors"].append(err)
                elif group:
                    bucket.setdefault(group, {})[label] = value
                else:
                    bucket[label] = value

    run(quote, [(g, l, s) for g, m in MARKETS.items() for l, s in m.items()], out["markets"])
    run(fred, [(None, l, s) for l, s in FRED.items()], out["fred"])
    run(treasury, [(None, "US Treasury official close", "")], out)
    run(podcast, [(None, MS_SHOW, MS_PAGE)] + [(None, l, s) for l, s in PODCASTS.items()], out["podcasts"])

    lessons = re.findall(r"^\d+\. (.+)$", open(__file__.replace("fetch_data.py", "LESSONS.md")).read(), re.M)
    n = lesson_number(now.date(), len(lessons))
    out["lesson"] = {"number": n, "of": len(lessons), "topic": lessons[n - 1]}
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
