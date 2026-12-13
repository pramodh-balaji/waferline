"""Builds live.json for the Waferline site: news headlines, arXiv papers, chip stock prices, podcasts
(YouTube channels and audio feeds), real fab job listings and a 30-day buzz list.

Job listings use the Workday careers API the way career-ops (github.com/career-ops-hq/career-ops) scans portals.
The buzz list follows last30days (github.com/mvanhorn/last30days-skill): rank what people engaged with over the
last 30 days, here Hacker News points and YouTube views, which need no keys.

Runs on GitHub Actions on a schedule (see .github/workflows/refresh.yml), so the app stays current with the PC off.
Standard library only. A source that fails keeps its previous data from the existing live.json.
"""
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

UA = "Mozilla/5.0 (Waferline live feed)"
GN = "https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="
BING = "https://www.bing.com/news/search?format=rss&count=30&q="  # has a short summary for each story

BING_FEEDS = {  # Bing returns nothing for OR-queries, so each section merges a few simple searches
    "semi": ["semiconductor", "TSMC chip", "chipmaker", "ASML lithography", "chip fab plant"],
    "labs": ["semiconductor research breakthrough", "chip lithography transistor research", "imec research chip"],
    "jobs": ["semiconductor hiring engineers", "chip fab jobs workforce"],
}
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


YT_CHANNELS = [  # (channel id, name)
    ("UC1LpsuAUaKoMzzJSEt5WImw", "Asianometry"), ("UC1r0DG-KEPyqOeW6o79PByw", "TechTechPotato"),
    ("UCf_KhBXw5TIV0A7butjgFhg", "SemiAnalysis"), ("UCORX3Cl7ByidjEgzSCgv9Yw", "Anastasi In Tech"),
    ("UC3aD-gfmHV_MhMmcwyIu1wA", "Chip Stock Investor"), ("UCdp4_l1vPmpN-gDbUwhaRUQ", "Branch Education"),
]
AUDIO_FEEDS = [  # (rss url, show name): audio episodes can keep playing with the screen off
    ("https://feeds.transistor.fm/the-circuit", "The Circuit"),
    ("https://semiwiki.com/feed/podcast/", "SemiWiki"),
    ("https://rss.libsyn.com/shows/575800/destinations/4986820.xml", "Inside Chips"),
    ("https://feeds.megaphone.fm/CHTAL4990341033", "ChinaTalk"),
    ("https://siemens.fm/backend/rss/podcast/0/363423cb464ab8c8dde6569c86eeb84134dad86fd080274aabdcd3e00712cb29/details.rss",
     "The Future of Semiconductors"),
]
WORKDAY = [  # (host, tenant, site, company)
    ("nvidia.wd5.myworkdayjobs.com", "nvidia", "NVIDIAExternalCareerSite", "NVIDIA"),
    ("intel.wd1.myworkdayjobs.com", "intel", "External", "Intel"),
    ("micron.wd1.myworkdayjobs.com", "micron", "External", "Micron"),
    ("amat.wd1.myworkdayjobs.com", "amat", "External", "Applied Materials"),
    ("kla.wd1.myworkdayjobs.com", "kla", "Search", "KLA"),
]
JOB_TERMS = ["process engineer", "yield engineer", "lithography", "equipment engineer", "India"]
CHIP_WORDS = re.compile(r"chip|semicon|TSMC|fab\b|fabs\b|lithograph|ASML|wafer|Intel|Nvidia|transistor|foundr|Micron|EUV|HBM|DRAM|Samsung|SK hynix|silicon", re.I)
INDIA = re.compile(r"India|Bangalore|Bengaluru|Hyderabad|Chennai|Noida|Pune|Gujarat|Sanand|Dholera", re.I)
WORKDAY += [("globalfoundries.wd1.myworkdayjobs.com", "globalfoundries", "External", "GlobalFoundries")]
JOB_TERMS += ["Singapore", "Germany", "Ireland", "Netherlands"]
GREENHOUSE = [("tenstorrent", "Tenstorrent"), ("graphcore", "Graphcore"), ("lightmatter", "Lightmatter"), ("psiquantum", "PsiQuantum")]
SMARTRECRUITERS = [("BoschGroup", "Bosch Semiconductors", "semiconductor")]
TECH_ROLE = re.compile(r"engineer|scientist|technician|physicist|process|design|verification|research|fab|packag|yield|litho|manufactur", re.I)
REGIONS = [
    ("Singapore", re.compile(r"Singapore|\bSGP\b|, SG\b", re.I)),
    ("India", INDIA),
    ("Europe", re.compile(r"Germany|Dresden|Munich|M\u00fcnchen|Reutlingen|Ireland|Leixlip|Dublin|Netherlands|Eindhoven|Veldhoven|Belgium|Leuven|"
                          r"France|Grenoble|Crolles|Italy|Agrate|Catania|Austria|Villach|Graz|United Kingdom|\bUK\b|England|Bristol|"
                          r"Cambridge, UK|Scotland|Serbia|Belgrade|Poland|Spain|Sweden|Finland|Denmark|Switzerland|Israel|Hungary|Budapest|"
                          r"Romania|Milano|Milan|Nijmegen|Heimstetten|\b(DEU|FRA|NLD|ITA|IRL|GBR|AUT|BEL|HUN|ROU|POL|ESP)\b|"
                          r", (DE|FR|NL|IT|IE|GB|AT|BE|HU|RO|PL|ES|SE|FI|CH)\b", re.I)),
    ("US", re.compile(r"^US\b|United States|USA|\b(CA|TX|OR|AZ|NY|ID|MA|WA|NM|VT|FL|CO|NC|UT|MN|PA|VA|DC)\b|California|Texas|Oregon|"
                      r"Arizona|New York|Idaho|Boise|Massachusetts|Washington|New Mexico|Vermont|Santa Clara|San Jose|Austin|Hillsboro|"
                      r"Chandler|Phoenix|Malta|Albany|Boston|Mountain View|Roseville|Palo Alto", re.I)),
]


def region_of(loc, title=""):
    """Region from the location; the title is only a fallback, and never for US state codes (OR, ID, CA are words)."""
    for name, rx in REGIONS:
        if rx.search(loc):
            return name
    for name, rx in REGIONS[:3]:
        if rx.search(title):
            return name
    return "US" if re.search(r"United States|\bUSA\b", title) else "Other"


def get(url, data=None, headers=None):
    h = {"User-Agent": UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def brief(text, n=200):
    """Plain-text summary: drop HTML and feed boilerplate, cut at a sentence or word boundary."""
    t = html.unescape(re.sub(r"<[^>]+>", " ", text))
    t = re.sub(r"The post .* appeared first on .*$", "", t)
    t = " ".join(t.split())
    if len(t) <= n:
        return t
    cut = t[:n]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > n * 0.5 else cut[: cut.rfind(" ")] + "…"


def bing(queries, limit, seen):
    """Round-robin merge of several Bing News searches, newest first within each."""
    lists = []
    for q in queries:
        try:
            lists.append(rss(BING + urllib.parse.quote(q), limit, seen))
        except Exception as e:
            print(f"bing {q}: {e}", file=sys.stderr)
    merged = [x for group in zip(*[l + [None] * (limit - len(l)) for l in lists]) for x in group if x] if lists else []
    merged.sort(key=lambda x: x.get("time", ""), reverse=True)
    return merged[:limit]


def rss(url, limit, seen):
    root = ET.fromstring(get(url))
    out = []
    for item in root.iter("item"):
        title = html.unescape((item.findtext("title") or "").strip())
        src = (item.findtext("source") or "").strip()
        for child in item:  # Bing puts the publisher in <News:Source>
            if child.tag.endswith("}Source") and child.text:
                src = child.text.strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        key = re.sub(r"\W+", "", title.lower())[:80]
        if not title or key in seen:
            continue
        seen.add(key)
        link = (item.findtext("link") or "").strip()
        if "bing.com/news/apiclick" in link:  # unwrap Bing's redirect to the publisher's own page
            link = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
        entry = {"t": title, "url": link, "src": src or "BBC News"}
        desc = brief(item.findtext("description") or "")
        if desc and not desc.startswith(title[:40]):
            entry["d"] = desc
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
            "d": brief(e.findtext("a:summary", "", ns), 220),
        })
    return out


def quote(sym, label):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(sym) + "?range=1mo&interval=1d"
    res = json.loads(get(url))["chart"]["result"][0]
    meta = res["meta"]
    closes = [round(c, 2) for c in res["indicators"]["quote"][0]["close"] if c is not None]
    price = meta["regularMarketPrice"]
    prev = closes[-2] if len(closes) > 1 else meta.get("chartPreviousClose")
    pct = (price - prev) / prev * 100 if prev else 0
    month = (price - closes[0]) / closes[0] * 100 if closes else 0
    return {"sym": sym, "label": label, "price": round(price, 2), "pct": round(pct, 2), "month": round(month, 1),
            "spark": closes, "cur": meta.get("currency", "")}


def youtube():
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "m": "http://search.yahoo.com/mrss/"}
    out = []
    for cid, name in YT_CHANNELS:
        try:
            root = ET.fromstring(get("https://www.youtube.com/feeds/videos.xml?channel_id=" + cid))
        except Exception as e:
            print(f"yt {name}: {e}", file=sys.stderr)
            continue
        for e in root.findall("a:entry", ns)[:6]:
            vid = e.findtext("yt:videoId", "", ns)
            stats = e.find("m:group/m:community/m:statistics", ns)
            out.append({"t": e.findtext("a:title", "", ns), "vid": vid, "src": name,
                        "url": "https://www.youtube.com/watch?v=" + vid, "time": e.findtext("a:published", "", ns),
                        "views": int(stats.get("views", 0)) if stats is not None else 0})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out


def audio():
    out = []
    for url, name in AUDIO_FEEDS:
        try:
            root = ET.fromstring(get(url))
        except Exception as e:
            print(f"audio {name}: {e}", file=sys.stderr)
            continue
        n = 0
        for item in root.iter("item"):
            enc = item.find("enclosure")
            if enc is None or not enc.get("url"):
                continue
            ep = {"t": (item.findtext("title") or "").strip(), "src": name, "audio": enc.get("url"),
                  "url": (item.findtext("link") or enc.get("url")).strip()}
            dur = item.findtext("{http://www.itunes.com/dtds/podcast-1.0.dtd}duration")
            if dur:
                ep["dur"] = dur.strip()
            try:
                ep["time"] = iso(parsedate_to_datetime(item.findtext("pubDate")))
            except (TypeError, ValueError):
                pass
            out.append(ep)
            n += 1
            if n >= 3:
                break
    out.sort(key=lambda x: x.get("time", ""), reverse=True)
    return out


def jobs():
    out, seen = [], set()
    for host, tenant, site, company in WORKDAY:
        for term in JOB_TERMS:
            body = json.dumps({"appliedFacets": {}, "limit": 10, "offset": 0, "searchText": term}).encode()
            d = None
            for wait in (2, 8, 20):  # Workday answers 429 when asked too fast: pace and retry
                time.sleep(wait)
                try:
                    d = json.loads(get(f"https://{host}/wday/cxs/{tenant}/{site}/jobs", body,
                                       {"Content-Type": "application/json", "Accept": "application/json"}))
                    break
                except Exception as e:
                    print(f"jobs {company} {term}: {e}", file=sys.stderr)
            if d is None:
                continue
            for j in d.get("jobPostings", []):
                path = j.get("externalPath", "")
                if not path or path in seen:
                    continue
                seen.add(path)
                loc = j.get("locationsText", "")
                title = j.get("title", "")
                out.append({"t": title, "org": company, "loc": loc, "posted": j.get("postedOn", ""),
                            "region": region_of(loc, title), "india": bool(INDIA.search(loc + " " + title)),
                            "url": f"https://{host}/{site}{path}"})
    return out


def board_jobs():
    """Greenhouse and SmartRecruiters job APIs, which allow automated readers (they also work from GitHub's servers)."""
    out = []
    for board, company in GREENHOUSE:
        try:
            data = json.loads(get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"))
        except Exception as e:
            print(f"greenhouse {board}: {e}", file=sys.stderr)
            continue
        for j in data.get("jobs", []):
            title, loc = j.get("title", ""), (j.get("location") or {}).get("name", "")
            if TECH_ROLE.search(title):
                out.append({"t": title, "org": company, "loc": loc, "posted": (j.get("updated_at") or "")[:10],
                            "region": region_of(loc, title), "india": bool(INDIA.search(loc)), "url": j.get("absolute_url", "")})
    for cid, company, q in SMARTRECRUITERS:
        try:
            data = json.loads(get(f"https://api.smartrecruiters.com/v1/companies/{cid}/postings?limit=100&q={urllib.parse.quote(q)}"))
        except Exception as e:
            print(f"smartrecruiters {cid}: {e}", file=sys.stderr)
            continue
        for p in data.get("content", []):
            l = p.get("location") or {}
            loc = ", ".join(x for x in (l.get("city"), l.get("country", "").upper()) if x)
            country = {"DE": "Germany", "US": "United States", "SG": "Singapore", "IN": "India"}.get(l.get("country", "").upper(), "")
            out.append({"t": p.get("name", ""), "org": company, "loc": loc, "posted": (p.get("releasedDate") or "")[:10],
                        "region": region_of(loc + " " + country), "india": l.get("country", "").lower() == "in",
                        "url": f"https://jobs.smartrecruiters.com/{cid}/{p.get('id')}"})
    return out


def all_jobs(path):
    """Workday blocks GitHub's servers, so the PC fetches it (jobs_workday.json) and the cloud merges that file in."""
    wd_path = os.path.join(os.path.dirname(os.path.abspath(path)), "jobs_workday.json")
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("WAFERLINE_SKIP_WORKDAY"):
        try:
            with open(wd_path, encoding="utf-8") as f:
                wd = json.load(f)
        except (OSError, ValueError):
            wd = []
    else:
        wd = jobs()
        if wd:
            with open(wd_path, "w", encoding="utf-8") as f:
                json.dump(wd, f, ensure_ascii=False)
    return wd + board_jobs()


def buzz():
    since = int(datetime.now(timezone.utc).timestamp()) - 30 * 86400
    items = []
    for q in ("semiconductor", "TSMC", "chip fab", "lithography", "ASML"):
        url = ("https://hn.algolia.com/api/v1/search?tags=story&hitsPerPage=30&numericFilters=created_at_i>%d&query=%s"
               % (since, urllib.parse.quote(q)))
        for h in json.loads(get(url)).get("hits", []):
            if h.get("points", 0) >= 20 and CHIP_WORDS.search(h.get("title") or ""):
                items.append({"t": h["title"], "score": h["points"], "src": f"Hacker News · {h['points']} points",
                              "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
                              "time": h.get("created_at")})
    uniq = {i["t"]: i for i in items}
    return sorted(uniq.values(), key=lambda x: x["score"], reverse=True)[:10]


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    sections, seen, ok = {}, set(), 0
    for key, (url, limit) in FEEDS.items():
        try:
            items = bing(BING_FEEDS.get(key, []), limit, seen)
        except Exception as e:
            print(f"bing {key}: {e}", file=sys.stderr)
            items = []
        try:
            sections[key] = items if len(items) >= limit // 2 else items + rss(url, limit - len(items), seen)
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
    for key, fn in (("podcasts", youtube), ("audio", audio), ("joblist", lambda: all_jobs(path)), ("buzz", buzz)):
        try:
            sections[key] = fn()
            if sections[key]:
                ok += 1
        except Exception as e:
            print(f"{key}: {e}", file=sys.stderr)
        if not sections.get(key):
            sections[key] = old.get("sections", {}).get(key, [])
    # last30days-style: most-watched chip videos of the past 30 days join the buzz list
    cutoff = iso(datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - 30 * 86400, timezone.utc))
    top = sorted((v for v in sections["podcasts"] if v.get("time", "") >= cutoff), key=lambda v: v["views"], reverse=True)[:5]
    sections["buzz"] = sections["buzz"] + [{"t": v["t"], "url": v["url"], "time": v["time"],
                                            "src": f"YouTube · {v['src']} · {v['views']:,} views"} for v in top]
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
    print(f"{ok}/9 feeds, {len(stocks)} quotes, " + ", ".join(f"{k}={len(v)}" for k, v in sections.items()))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "live.json"))
