#!/usr/bin/env python3
"""
Builds data/digest.json for The AI Five builder page.

    top5 + pool       the day's top AI stories, mixed across categories (pool = next-best, for swaps)
    good + good_pool  good news in AI
    feeds             which feeds worked and which failed

Run by GitHub Actions (.github/workflows/update.yml). Also safe to run locally:

    pip install feedparser requests
    python scripts/build_digest.py
    python scripts/build_digest.py --fixture tests/raw_fixture.json    # no network

Optional: set the ANTHROPIC_API_KEY secret and it also writes a one-line "Founder angle"
for each story and a subject-line hook. Without the key, the page just has empty angle boxes.
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; AI-Five/1.0; +https://github.com/israelsanchezdev)"}
OUT = Path("data/digest.json")
EXCLUDE_FILE = Path("data/exclude.txt")

NEWS_HOURS = 36      # news older than this is ignored (Mondays use MONDAY_HOURS)
MONDAY_HOURS = 84    # Monday issue also covers Friday evening and the weekend
GOOD_HOURS = 24 * 7  # good news moves slower
TOP_N, POOL_N = 5, 10
GOOD_N, GOOD_POOL_N = 3, 8
MAX_PER_CAT = 2
FLOOR = 0.5          # a category leader must score at least this fraction of the top story

# ---- Feeds. The first group is the same set your AI Threat Monitor already uses. ----
NEWS_FEEDS = [
    {"url": "https://www.theverge.com/ai-artificial-intelligence/rss/index.xml", "source": "The Verge", "ai_only": True},
    {"url": "https://venturebeat.com/category/ai/feed/", "source": "VentureBeat", "ai_only": True},
    {"url": "https://www.wired.com/feed/tag/ai/latest/rss", "source": "Wired", "ai_only": True},
    {"url": "https://www.technologyreview.com/topic/artificial-intelligence/feed/", "source": "MIT Tech Review", "ai_only": True},
    {"url": "https://techcrunch.com/category/artificial-intelligence/feed/", "source": "TechCrunch", "ai_only": True},
    {"url": "https://feeds.arstechnica.com/arstechnica/technology-lab", "source": "Ars Technica"},
    {"url": "https://cyberscoop.com/feed/", "source": "CyberScoop"},
    {"url": "https://www.darkreading.com/rss.xml", "source": "Dark Reading"},
    {"url": "https://incidentdatabase.ai/rss.xml", "source": "AI Incident DB", "ai_only": True},
]
# ---- Added for good news. These URLs are not yet confirmed from a live run: if one is wrong,
# ---- the page footer and the Action log say so, and the rest keep working.
GOOD_FEEDS = [
    {"url": "https://news.mit.edu/rss/topic/artificial-intelligence2", "source": "MIT News", "ai_only": True, "positive": True},
    {"url": "https://blog.google/technology/ai/rss/", "source": "Google AI Blog", "ai_only": True, "positive": True},
    {"url": "https://deepmind.google/blog/rss.xml", "source": "Google DeepMind", "ai_only": True, "positive": True},
    {"url": "https://www.sciencedaily.com/rss/computers_math/artificial_intelligence.xml", "source": "ScienceDaily", "ai_only": True, "positive": True},
    {"url": "https://www.goodnewsnetwork.org/feed/", "source": "Good News Network", "positive": True},
]
ALL_FEEDS = NEWS_FEEDS + GOOD_FEEDS
AI_ONLY = {f["source"] for f in ALL_FEEDS if f.get("ai_only")}
POSITIVE_SOURCES = {f["source"] for f in GOOD_FEEDS if f.get("positive")}
GOOD_SKIP_SOURCES = {"AI Incident DB", "Dark Reading", "CyberScoop"}  # these report problems, not good news

PUBLICATIONS = {
    "apnews.com": "AP", "cyberscoop.com": "CyberScoop", "fedscoop.com": "FedScoop", "wired.com": "Wired",
    "darkreading.com": "Dark Reading", "technologyreview.com": "MIT Technology Review",
    "techcrunch.com": "TechCrunch", "nytimes.com": "The New York Times", "arstechnica.com": "Ars Technica",
    "theverge.com": "The Verge", "venturebeat.com": "VentureBeat", "cbsnews.com": "CBS News",
    "abcnews.com": "ABC News", "reuters.com": "Reuters", "bbc.com": "BBC", "news.mit.edu": "MIT News",
    "blog.google": "Google", "deepmind.google": "Google DeepMind", "sciencedaily.com": "ScienceDaily",
    "goodnewsnetwork.org": "Good News Network", "nbcmiami.com": "NBC Miami", "wsvn.com": "WSVN",
    "houstonchronicle.com": "Houston Chronicle", "telemundo51.com": "Telemundo 51",
    "complexdiscovery.com": "ComplexDiscovery",
}
SOURCE_WEIGHT = {"AI Incident DB": 3, "MIT Tech Review": 2, "Wired": 2, "Ars Technica": 2, "The Verge": 2}

# A trailing * means "this word and anything that continues it". Everything else is a whole word.
AI_TERMS = [
    "ai", "a.i.", "artificial intelligence", "machine learning", "llm*", "large language model*",
    "chatgpt", "openai", "anthropic", "deepmind", "gemini", "claude", "gpt*", "llama", "grok", "copilot",
    "deepseek", "generative", "genai", "neural network*", "chatbot*", "deepfake*", "ai-generated",
    "ai-powered", "ai-driven", "agentic", "ai agent*", "frontier model*", "foundation model*",
]
CRIT_KW = ["zero-day*", "0-day*", "breach*", "exploited", "cve-*", "jailbreak*", "data leak*", "ransomware", "stolen"]
HIGH_KW = ["vulnerabilit*", "exploit*", "dangerous", "harmful", "injection*", "bypass*", "threat*", "misuse*",
           "malware", "hack*", "attack*", "scam*", "fraud*"]
MED_KW = ["regulat*", "legislat*", "ban", "bans", "banned", "investigat*", "warning*", "lawsuit*", "sued",
          "executive order*", "compliance", "probe*"]
SEC_KW = ["jailbreak*", "exploit*", "vulnerabilit*", "cve-*", "attack*", "injection*", "bypass*", "hack*", "breach*",
          "malware", "adversarial", "ransomware", "zero-day*", "phishing", "cyber*", "stolen", "credential*"]
SAF_KW = ["alignment", "safety", "harmful", "misuse*", "dangerous", "deceptive", "agi", "guardrail*", "red team*",
          "hallucinat*", "deepfake*", "disinformation", "misinformation"]
POL_KW = ["regulat*", "law", "laws", "lawmaker*", "policy", "policies", "government*", "eu ai act", "ftc", "congress",
          "senate", "executive order*", "legislat*", "ban", "bans", "court*", "lawsuit*", "sued", "copyright"]
MODEL_KW = ["release*", "launch*", "unveil*", "announc*", "new model*", "rolls out", "debut*", "open-source*",
            "open source", "open-weight*", "benchmark*"]
SEV_ORDER = ["crit", "high", "med", "low", "info"]
SEV_POINTS = {"crit": 25, "high": 20, "med": 15, "low": 10, "info": 5}

# ---- Good news ----
GOOD_STRONG = ["breakthrough*", "cure*", "diagnos*", "early detection", "saves lives", "save lives", "saved lives",
               "life-saving", "discover*", "antibiotic*", "drug discovery", "protein*", "accessib*", "restor*",
               "sign language", "wildfire*", "flood*", "crop*", "farmer*", "malaria", "cancer", "rare disease*",
               "climate", "clean energy", "weather forecast*", "literacy", "tutor*", "blind", "deaf", "disabilit*",
               "paralyz*", "alzheimer*", "diabet*", "vaccine*", "conservation", "endangered"]
GOOD_MILD = ["helps", "helped", "improv*", "faster", "free", "open-source", "open source", "solv*", "advance*",
             "award*", "wins", "new study", "researchers"]
GOOD_BAD = ["attack*", "hack*", "breach*", "lawsuit*", "sued", "fraud*", "scam*", "deepfake*", "ban", "banned",
            "fired", "layoff*", "lays off", "killed", "death*", "dies", "suicide", "abuse*", "harass*", "bubble",
            "crash*", "scandal", "warns", "risk*", "threat*", "fear*", "backlash", "controvers*",
            "investigat*", "probe", "malware", "ransom*", "stole*", "leak*", "porn*", "csam", "child sexual",
            "sexual*", "military", "weapon*", "warfare", "surveillance", "layoffs", "jobs lost", "kill*"]
GOOD_TOPICS = [
    ("Health", ["cancer", "disease*", "diagnos*", "drug*", "medical", "patient*", "health*", "antibiotic*", "malaria",
                "vaccine*", "alzheimer*", "diabet*", "clinic*"]),
    ("Science", ["protein*", "discover*", "physics", "math*", "biology", "space", "materials", "chemistry"]),
    ("Climate", ["climate", "wildfire*", "flood*", "weather", "energy", "crop*", "farmer*", "conservation", "endangered"]),
    ("Accessibility", ["accessib*", "blind", "deaf", "sign language", "disabilit*", "paralyz*", "translat*"]),
    ("Education", ["tutor*", "student*", "teach*", "school*", "literacy", "learning"]),
]

STOPWORDS = set("""a an and are as at be by for from has have how in into is it its of on or that the
their this to was were what when which who why will with after about over new says said say could
would can may more than just not now out up you your our we they them his her he she been being
amid via vs ai post appeared first one also""".split())


def term_regex(terms):
    parts = []
    for t in terms:
        if t.endswith("*"):
            parts.append(r"(?<![a-z0-9])" + re.escape(t[:-1]) + r"[a-z0-9-]*")
        else:
            parts.append(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")
    return re.compile("|".join(parts))


RX_AI, RX_CRIT, RX_HIGH, RX_MED = map(term_regex, (AI_TERMS, CRIT_KW, HIGH_KW, MED_KW))
RX_SEC, RX_SAF, RX_POL, RX_MODEL = map(term_regex, (SEC_KW, SAF_KW, POL_KW, MODEL_KW))
RX_STRONG, RX_MILD, RX_BAD = map(term_regex, (GOOD_STRONG, GOOD_MILD, GOOD_BAD))
RX_TOPICS = [(name, term_regex(terms)) for name, terms in GOOD_TOPICS]


# ---------------------------------------------------------------- text helpers
def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def clean_desc(d, limit=240):
    d = html.unescape(d or "")
    d, was_cut = re.subn(r"\s*\.\.\.\s*\(https?://incidentdatabase\.ai/cite/\d*\s*$", "", d)
    d = re.sub(r"\s*The post .*? appeared first on .*$", "", d, flags=re.S)
    d = re.sub(r"\s+", " ", d).strip()
    if was_cut:
        last = max(d.rfind(". "), d.rfind("? "), d.rfind("! "))
        if last > 60:
            d = d[: last + 1]
    if len(d) <= limit:
        return d
    cut = d[:limit]
    sent = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if sent > 80:
        return cut[: sent + 1]
    return cut[: cut.rfind(" ")].rstrip(",;:") + "…"


def publication(item):
    host = urlparse(item.get("link", "")).netloc.lower().removeprefix("www.")
    for dom, name in PUBLICATIONS.items():
        if host == dom or host.endswith("." + dom):
            return name
    src = item.get("source") or ""
    return src if src and src != "AI Incident DB" else host


def tokens(text):
    t = re.sub(r"['’]s\b", "", text.lower())
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9\-]*", t):
        w = w.strip("-")
        if len(w) > 2 and w not in STOPWORDS:
            out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


def same_story(a, b):
    if a["link"] and a["link"] == b["link"]:
        return True
    ta, tb = a["_tok"], b["_tok"]
    shared = len(ta & tb)
    ratio = shared / max(1, min(len(ta), len(tb)))
    return (shared >= 5 and ratio >= 0.4) or (shared >= 4 and ratio >= 0.6)


def parse_date(entry):
    for attr in ("published", "updated"):
        val = getattr(entry, attr, None) or (entry.get(attr) if hasattr(entry, "get") else None)
        if val:
            try:
                d = parsedate_to_datetime(val)
                return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
            except Exception:
                try:
                    d = datetime.fromisoformat(val.replace("Z", "+00:00"))
                    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
                except Exception:
                    pass
    return None


# ---------------------------------------------------------------- fetching
def entries_from(parsed, source, limit=30):
    out = []
    for e in parsed.entries[:limit]:
        pub = parse_date(e)
        out.append({
            "title": clean(e.get("title", "")),
            "desc": clean(e.get("summary", e.get("description", "")))[:400],
            "link": e.get("link", ""),
            "date": pub.isoformat() if pub else "",
            "source": source,
        })
    return out


def fetch_all():
    import feedparser  # imported here so --fixture runs without it

    raw, ok, failed = [], [], []
    for cfg in ALL_FEEDS:
        try:
            d = feedparser.parse(cfg["url"], request_headers=HEADERS)
            status = d.get("status", 200)
            if status >= 400 or not d.entries:
                raise RuntimeError(f"HTTP {status}, {len(d.entries)} entries")
            raw += entries_from(d, cfg["source"])
            ok.append(cfg["source"])
        except Exception as e:
            failed.append({"name": cfg["source"], "error": str(e)[:120]})
            print(f"Feed failed ({cfg['source']}): {e}", file=sys.stderr)
    return raw, ok, failed


# ---------------------------------------------------------------- classify and score
def classify(title, desc):
    t = (title + " " + desc).lower()
    if RX_SEC.search(t): cat = "AI Security"
    elif RX_SAF.search(t): cat = "AI Safety"
    elif RX_POL.search(t): cat = "AI Policy"
    elif RX_MODEL.search(t): cat = "Model Releases"
    else: cat = "Industry"
    tl = title.lower()
    if RX_CRIT.search(tl): sev = "crit"
    elif RX_HIGH.search(tl): sev = "high"
    elif RX_CRIT.search(t) or RX_HIGH.search(t) or RX_MED.search(t): sev = "med"
    elif cat in ("AI Security", "AI Safety"): sev = "low"
    else: sev = "info"
    return cat, sev


def is_ai(item):
    if item["source"] in AI_ONLY:
        return True
    return bool(RX_AI.search((item["title"] + " " + item["desc"]).lower()))


def age_hours(item, now):
    if not item["date"]:
        return 24.0
    try:
        return (now - datetime.fromisoformat(item["date"])).total_seconds() / 3600
    except ValueError:
        return 24.0


def news_window(now):
    from zoneinfo import ZoneInfo
    return MONDAY_HOURS if now.astimezone(ZoneInfo("America/Chicago")).weekday() == 0 else NEWS_HOURS


def build_news(raw, now, bad_rx):
    window = news_window(now)
    items = []
    for it in raw:
        if not it["title"] or not it["link"] or (bad_rx and bad_rx.search(it["title"])):
            continue
        if it["source"] in POSITIVE_SOURCES:  # good-news feeds are for the Good News section only
            continue
        age = age_hours(it, now)
        if age > window or not is_ai(it):
            continue
        cat, sev = classify(it["title"], it["desc"])
        items.append({**it, "cat": cat, "sev": sev, "_age": age, "_tok": tokens(it["title"] + " " + it["desc"][:160])})

    items.sort(key=lambda x: (SEV_ORDER.index(x["sev"]), -SOURCE_WEIGHT.get(x["source"], 0)))
    clusters = []
    for it in items:
        for c in clusters:
            if any(same_story(it, m) for m in c):
                c.append(it)
                break
        else:
            clusters.append([it])

    out = []
    for c in clusters:
        lead = c[0]
        srcs = {m["source"] for m in c}
        newest = min(m["_age"] for m in c)
        score = (SEV_POINTS[lead["sev"]] + 8 * min(len(srcs) - 1, 3) + max(SOURCE_WEIGHT.get(s, 0) for s in srcs)
                 + max(0.0, 12 * (1 - newest / window)))
        out.append(story(lead, score, len(srcs)))
    out.sort(key=lambda x: -x["score"])
    return out


def good_score(it, age):
    title, desc = it["title"].lower(), it["desc"].lower()
    if RX_BAD.search(title) or it["source"] in GOOD_SKIP_SOURCES:
        return None
    t_hits = len(set(m.group(0) for m in RX_STRONG.finditer(title)))
    d_hits = len(set(m.group(0) for m in RX_STRONG.finditer(desc)))
    if t_hits == 0 and d_hits < 2:  # one stray word in the summary is not enough
        return None
    s = 3 * t_hits + 1.5 * d_hits
    s += 0.5 * min(3, len(RX_MILD.findall(title + " " + desc)))
    s -= 5 * len(RX_BAD.findall(desc))
    if it["source"] in POSITIVE_SOURCES:
        s += 3
    s += max(0.0, 4 * (1 - age / GOOD_HOURS))
    return s


def topic_for(it):
    t = (it["title"] + " " + it["desc"]).lower()
    best, best_n = "AI for good", 0
    for name, rx in RX_TOPICS:
        n = len(rx.findall(t))
        if n > best_n:
            best, best_n = name, n
    return best


def build_good(raw, now, bad_rx, taken_links):
    items = []
    for it in raw:
        if not it["title"] or not it["link"] or it["link"] in taken_links or (bad_rx and bad_rx.search(it["title"])):
            continue
        age = age_hours(it, now)
        if age > GOOD_HOURS or not is_ai(it):
            continue
        sc = good_score(it, age)
        if sc is None or sc < 4:
            continue
        items.append({**it, "_tok": tokens(it["title"] + " " + it["desc"][:160]), "_sc": sc})
    items.sort(key=lambda x: -x["_sc"])
    kept = []
    for it in items:
        if not any(same_story(it, k) for k in kept):
            kept.append(it)
    out = []
    for it in kept:
        s = story(it, it["_sc"], 1)
        s["topic"] = topic_for(it)
        out.append(s)
    return out


def story(it, score, n_sources):
    return {
        "title": it["title"],
        "desc": clean_desc(it["desc"]),
        "link": it["link"],
        "publication": publication(it),
        "date": it["date"],
        "cat": it.get("cat", ""),
        "score": round(score, 1),
        "sources": n_sources,
        "angle": "",
    }


def select(pool, n):
    """Headline = best story. Then the best story from each other category (if it clears FLOOR),
    then fill by score with at most MAX_PER_CAT per category (relaxed only if we must)."""
    pool = sorted(pool, key=lambda i: -i["score"])
    if not pool:
        return []
    chosen, counts = [pool[0]], {pool[0]["cat"]: 1}
    top = pool[0]["score"]

    def add(it):
        chosen.append(it)
        counts[it["cat"]] = counts.get(it["cat"], 0) + 1

    for it in pool[1:]:
        if len(chosen) >= n:
            break
        if it["cat"] not in counts and it["score"] >= FLOOR * top:
            add(it)
    for cap in (MAX_PER_CAT, 99):
        for it in pool:
            if len(chosen) >= n:
                break
            if it not in chosen and counts.get(it["cat"], 0) < cap:
                add(it)
    return [chosen[0]] + sorted(chosen[1:], key=lambda i: -i["score"])


# ---------------------------------------------------------------- optional: AI-written angles
def load_previous():
    try:
        return json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_angles(top, good, prev):
    """Fills in 'angle' for each story and a subject 'hook'. Needs ANTHROPIC_API_KEY; otherwise a no-op.
    Angles are cached by link so the API is only called when new stories enter the lists."""
    cache = {}
    for key in ("top5", "pool", "good", "good_pool"):
        for s in prev.get(key, []):
            if s.get("angle"):
                cache[s["link"]] = s["angle"]
    stories = top + good
    for s in stories:
        s["angle"] = cache.get(s["link"], "")
    hook, hook_for = prev.get("hook", ""), prev.get("hook_for", "")
    if top and hook_for != top[0]["link"]:
        hook = ""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    need = [s for s in stories if not s["angle"]]
    if not key or not (need or (top and not hook)):
        return hook, top[0]["link"] if top and hook else ""
    try:
        listing = "\n".join(f"{i+1}. [{'GOOD NEWS' if s in good else 'NEWS'}] {s['title']} — {s['desc']}"
                            for i, s in enumerate(stories))
        prompt = (
            "You write one-line 'Founder angle' notes for a daily newsletter read by indie founders and solo "
            "developers. For each numbered story below, write ONE sentence (max 30 words) on what a small-team "
            "founder should take from it or do about it. For GOOD NEWS stories, say why it matters or what it "
            "makes possible. Use only facts in the title and summary; do not add facts, numbers or names. "
            "Then write a subject-line hook (max 55 characters, concrete, not clickbait) for story 1.\n"
            'Return ONLY JSON like {"angles": ["...", "..."], "hook": "..."} with one angle per story, in order.\n\n'
            + listing
        )
        body = json.dumps({"model": os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"), "max_tokens": 1500,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            text = json.loads(r.read())["content"][0]["text"]
        data = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        for s, a in zip(stories, data.get("angles", [])):
            if not s["angle"] and isinstance(a, str):
                s["angle"] = a.strip()
        if isinstance(data.get("hook"), str) and data["hook"].strip():
            hook = data["hook"].strip()
    except Exception as e:
        print(f"Angle writing skipped: {e}", file=sys.stderr)
    return hook, top[0]["link"] if top and hook else ""


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", help="read raw items from a JSON file instead of fetching feeds")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    now = datetime.now(timezone.utc)

    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            now = datetime.fromisoformat(raw.get("now", now.isoformat()))
            raw = raw["items"]
        ok, failed = ["(fixture)"], []
    else:
        raw, ok, failed = fetch_all()
        if not ok:
            sys.exit("Every feed failed; leaving the existing digest untouched.")

    patterns = []
    if EXCLUDE_FILE.exists():
        patterns = [ln.strip() for ln in EXCLUDE_FILE.read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.strip().startswith("#")]
    bad_rx = re.compile("|".join(patterns), re.I) if patterns else None

    news = build_news(raw, now, bad_rx)
    top = select(news, TOP_N)
    top_links = {s["link"] for s in top}
    pool = [s for s in news if s["link"] not in top_links][:POOL_N]
    good_all = build_good(raw, now, bad_rx, top_links)
    good, good_pool = good_all[:GOOD_N], good_all[GOOD_N:GOOD_N + GOOD_POOL_N]

    prev = load_previous() if not args.fixture else {}
    hook, hook_for = write_angles(top, good, prev)
    for s in pool + good_pool:  # keep cached angles on swap candidates too
        for key in ("top5", "pool", "good", "good_pool"):
            for p in prev.get(key, []):
                if p["link"] == s["link"] and p.get("angle"):
                    s["angle"] = p["angle"]

    digest = {"updated": now.isoformat(), "news_window_hours": news_window(now), "hook": hook, "hook_for": hook_for,
              "top5": top, "pool": pool, "good": good, "good_pool": good_pool,
              "feeds": {"ok": ok, "failed": failed}}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(digest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Top {len(top)}: " + " | ".join(f"[{s['cat']}] {s['title'][:50]}" for s in top))
    print(f"Good news: {len(good)} (+{len(good_pool)} spare). Feeds ok: {len(ok)}, failed: {len(failed)}")


if __name__ == "__main__":
    main()
