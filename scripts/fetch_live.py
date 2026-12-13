"""Builds live.json for the Waferline site: news headlines, arXiv papers and chip stock prices.

Runs on GitHub Actions on a schedule (see .github/workflows/refresh.yml), so the app stays current with the PC off.
Standard library only. A source that fails keeps its previous data from the existing live.json.
"""
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

UA = "Mozilla/5.0 (Waferline live feed)"
GN = "https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="

FEEDS = {
    "semi": (GN + urllib.parse.quote('semiconductor OR chipmaker OR TSMC OR ASML OR "chip fab" when:1d'), 10),
    "labs": (GN + urllib.parse.quote('(imec OR "CEA-Leti" OR "IBM Research" OR transistor OR lithography OR "chip research") '
                                     '(breakthrough OR researchers) semiconductor when:7d'), 6),
    "jobs": (GN + urllib.parse.quote('semiconductor (hiring OR jobs OR recruitment OR talent OR workforce) '
                                     '(fab OR engineers OR plant) -JEE -IIT when:7d'), 6),
    "world": ("https://feeds.bbci.co.uk/news/world/rss.xml", 8),
}
ARXIV = ("http://export.arxiv.org/api/query?sortBy=submittedDate&sortOrder=descending&max_results=8&search_query="
         + urllib.parse.quote('(cat:physics.app-ph OR cat:cond-mat.mes-hall OR cat:cond-mat.mtrl-sci) AND '
                              '(abs:transistor OR abs:lithography OR abs:"semiconductor device" OR abs:wafer OR abs:MOSFET)'))
STOCKS = [("^SOX", "SOX"), ("NVDA", "NVDA"), ("TSM", "TSMC"), ("^NSEI", "NIFTY"), ("^GSPC", "S&P 500"),
          ("ASML", "ASML"), ("MU", "MU"), ("AMD", "AMD"), ("INTC", "INTC")]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rss(url, limit, seen):
    root = ET.fromstring(get(url))
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        src = (item.findtext("source") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        key = re.sub(r"\W+", "", title.lower())[:80]
        if not title or key in seen:
            continue
        seen.add(key)
        entry = {"t": title, "url": (item.findtext("link") or "").strip(), "src": src or "BBC News"}
        try:
            entry["time"] = iso(parsedate_to_datetime(item.findtext("pubDate")))
        except (TypeError, ValueError):
            pass
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def arxiv():
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(get(ARXIV))
    out = []
    for e in root.findall("a:entry", ns):
        authors = [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)]
        out.append({
            "t": " ".join((e.findtext("a:title", "", ns)).split()),
            "url": e.findtext("a:id", "", ns).replace("http://", "https://"),
            "src": "arXiv · " + (authors[0] + (" et al." if len(authors) > 1 else "") if authors else ""),
            "time": e.findtext("a:published", "", ns),
        })
    return out


def quote(sym, label):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(sym) + "?range=1d&interval=1d"
    meta = json.loads(get(url))["chart"]["result"][0]["meta"]
    price = meta["regularMarketPrice"]
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    pct = meta.get("regularMarketChangePercent")
    if pct is None and prev:
        pct = (price - prev) / prev * 100
    return {"sym": sym, "label": label, "price": round(price, 2), "pct": round(pct or 0, 2)}


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    sections, seen, ok = {}, set(), 0
    for key, (url, limit) in FEEDS.items():
        try:
            sections[key] = rss(url, limit, seen)
            ok += 1
        except Exception as e:  # keep yesterday's items for this section
            print(f"{key}: {e}", file=sys.stderr)
            sections[key] = old.get("sections", {}).get(key, [])
    try:
        sections["arxiv"] = arxiv()
        ok += 1
    except Exception as e:
        print(f"arxiv: {e}", file=sys.stderr)
        sections["arxiv"] = old.get("sections", {}).get("arxiv", [])
    stocks = []
    for sym, label in STOCKS:
        try:
            stocks.append(quote(sym, label))
        except Exception as e:
            print(f"{sym}: {e}", file=sys.stderr)
    if not stocks:
        stocks = old.get("stocks", [])
    data = {"updated": iso(datetime.now(timezone.utc)), "sections": sections, "stocks": stocks}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"{ok}/5 feeds, {len(stocks)} quotes, " + ", ".join(f"{k}={len(v)}" for k, v in sections.items()))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "live.json"))
