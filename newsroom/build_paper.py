#!/usr/bin/env python3
"""Build The Morning Edition as 480x800 one-bit BMP pages for the Xteink X4.

    python3 newsroom/build_paper.py --out site

Writes site/paper/1.bmp ... N.bmp, site/paper/paper.json and site/paper/preview.png.
Set ANTHROPIC_API_KEY for Claude to pick and summarize stories; without it the
freshest stories (with keyword boosts) are used with their feed summaries.
Needs Pillow.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
try:
    import tomllib
except ImportError:          # Python < 3.11 (older Raspberry Pi OS)
    import tomli as tomllib
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from build_edition import compass, http_get, parse_feed, strip_html  # noqa: E402
from render_paper import render, render_cover  # noqa: E402
from sun import clock, sunrise_sunset  # noqa: E402

from PIL import Image  # noqa: E402


def log(msg):
    print(msg, file=sys.stderr)


def short_clock(t: dt.datetime) -> str:
    return f"{t.hour % 12 or 12}:{t:%M}{'a' if t.hour < 12 else 'p'}"


# --------------------------------------------------------------------------- news

def parse_links_page(html_bytes, page_url, pattern, source, section) -> list[dict]:
    """Stories from a 'latest news' web page: links whose URL contains `pattern`."""
    html_text = html_bytes.decode("utf-8", "replace")
    origin = re.match(r"https?://[^/]+", page_url).group(0)
    out, seen = [], set()
    for href, inner in re.findall(r'<a\b[^>]*?href="([^"#]+)"[^>]*>(.*?)</a>', html_text, flags=re.S | re.I):
        if pattern not in href:
            continue
        url = href if href.startswith("http") else origin + href
        title = strip_html(inner)
        if len(title.split()) < 4 or url in seen:
            continue
        seen.add(url)
        published = None
        m = re.search(r"/(20\d\d)-(\d\d)-(\d\d)/", url)
        if m:
            published = dt.datetime(int(m[1]), int(m[2]), int(m[3]), 12, tzinfo=ZoneInfo("America/Los_Angeles"))
        out.append({"title": title, "link": url, "summary": "", "published": published,
                    "source": source, "section": section})
    if not out:  # help diagnose a changed page layout
        hrefs = re.findall(r'href=["\']([^"\']+)["\']', html_text)
        log(f"  ? {source}: {len(html_text)} bytes, {len(hrefs)} links, none matched {pattern!r}; sample:")
        for h in [h for h in hrefs if not h.startswith(("#", "javascript"))][20:45]:
            log(f"      {h[:110]}")
    return out


def parse_wordpress(raw, source, section) -> list[dict]:
    """Posts from a WordPress site's REST API (wp-json/wp/v2/posts)."""
    out = []
    for post in json.loads(raw):
        title = strip_html(post.get("title", {}).get("rendered", ""))
        if not title:
            continue
        published = None
        if post.get("date_gmt"):
            published = dt.datetime.fromisoformat(post["date_gmt"]).replace(tzinfo=dt.timezone.utc)
        out.append({"title": title, "link": post.get("link", ""),
                    "summary": strip_html(post.get("excerpt", {}).get("rendered", ""))[:600],
                    "published": published, "source": source, "section": section})
    return out


def gather(profile, now_utc) -> list[dict]:
    out, seen = [], set()
    for sec in profile["section"]:
        hours = sec.get("lookback_hours", profile["paper"].get("lookback_hours", 30))
        cutoff = now_utc - dt.timedelta(hours=hours)
        for feed in sec["feeds"]:
            try:
                raw = http_get(feed["url"], "text/html, application/rss+xml, application/atom+xml, */*")
                if feed.get("type") == "wordpress":
                    items = parse_wordpress(raw, feed["name"], sec["name"])
                elif feed.get("type") == "links":
                    items = parse_links_page(raw, feed["url"], feed.get("pattern", "/story/"), feed["name"], sec["name"])
                else:
                    items = parse_feed(raw, feed["name"], sec["name"])
            except Exception as exc:
                log(f"  ! {feed['name']} ({feed['url'][:60]}): {exc}")
                continue
            if feed.get("world_to"):
                rx = re.compile(profile["paper"].get("world_pattern", "world"), re.I)
                n_w = 0
                for it in items:
                    # World if the headline names a place/leader abroad, or the opening
                    # names two different ones (one passing mention isn't enough)
                    body = {m.group(0).lower() for m in rx.finditer(it["summary"][:300])}
                    if rx.search(it["title"]) or len(body) >= 2 or \
                            any(rx.search(c) for c in it.get("categories", [])):
                        it["section"] = feed["world_to"]
                        n_w += 1
                cats = sorted({c for it in items for c in it.get("categories", [])})
                log(f"    {feed['name']}: {n_w} routed to {feed['world_to']}; categories seen: {cats[:25]}")
            kept = 0
            for it in items:
                if it["published"] and it["published"] < cutoff:
                    continue
                key = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:80]
                if key in seen:
                    continue
                seen.add(key)
                it["kind"] = feed.get("kind", "")
                it["priority"] = feed.get("priority", 0)
                out.append(it)
                kept += 1
            log(f"  {sec['name'][:18]:<18} {feed['name']:<18} {kept:>3} fresh / {len(items)}")
    for i, s in enumerate(out):
        s["id"] = i
    return out


SKIP_PARA = re.compile(r"(sign up|newsletter|subscribe|copyright|©|all rights reserved|support (our|local)|"
                       r"donate|cookies|advertis|click here|read more|follow us|getty images|ap photo|"
                       r"this story (was|is)|editor's note|listen\b|\bpodcast\b|you can (read|listen))", re.I)


JUNK_SENT = re.compile(r"(this post is updated|last updated at|it was last updated|does not offer or accept|anyone who makes such an offer|not an npr employee|hide caption|toggle caption|image provided by|"
                       r"\bis shown\b|\bare shown\b|\bpictured\b|\(ap photo|photo by|file photo|"
                       r"^updated\b|^this article|^watch:|^listen:|^read more|has been updated)", re.I)


def clean_sentences(text: str) -> str:
    text = re.split(r"(?i)\b(?:hide|toggle) caption\b", text)[-1].strip()  # NPR: caption, credit, then story
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\u201c\"(])", text)
    return " ".join(s for s in parts if not JUNK_SENT.search(s.strip())).strip()


def article_paragraphs(url: str, html_text: str = "", words: int = 55) -> list[str]:
    """The article's opening paragraphs, about `words` long. [] if not found.
    Uses `html_text` (e.g. full text from the feed) when given, else fetches `url`."""
    page = html_text
    if not page:
        if not url or "news.google.com" in url:
            return []
        try:
            page = http_get(url, "text/html").decode("utf-8", "replace")
        except Exception:
            return []
    page = re.sub(r"(?is)<(script|style|noscript|figure|figcaption|aside|header|footer|nav|form)\b.*?</\1>", " ", page)
    m = None if html_text else re.search(r"(?is)<(article|main)\b.*?</\1>", page)
    scope = m.group(0) if m else page
    paras = []
    for raw in re.findall(r"(?is)<(?:p|li)\b[^>]*>(.*?)</(?:p|li)>", scope):
        text = clean_sentences(strip_html(raw))
        if len(text.split()) < (8 if html_text else 18) or SKIP_PARA.search(text):
            continue
        paras.append(text)
        if sum(len(x.split()) for x in paras) >= words:
            break
    return paras


def lead_paragraph(url: str, html_text: str = "", sentences: int = 3, words: int = 55) -> str:
    """The article's opening, up to `sentences` sentences / ~`words` words. '' if not found."""
    paras = article_paragraphs(url, html_text, words)
    return take_sentences(" ".join(paras), sentences, words + 10) if paras else ""


def take_sentences(text: str, max_sentences: int, max_words: int) -> str:
    """Up to `max_sentences` whole sentences, staying under `max_words` where possible."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\u201c\"(])", text.strip())
    out, count = [], 0
    for s in parts:
        n = len(s.split())
        if out and (len(out) >= max_sentences or count + n > max_words):
            break
        out.append(s)
        count += n
    res = " ".join(out)
    return res if len(res.split()) <= max_words else first_sentences(res, max_words)


def add_leads(sections, by_id, profile=None, workers=8):
    """Replace generic feed blurbs with each article's own opening, fetched in parallel.
    Sections with read_more = true also keep a longer version for the X4's "Read more"."""
    from concurrent.futures import ThreadPoolExecutor
    cfg = {s["name"]: s for s in (profile or {}).get("section", [])}
    picks, jobs = [], []
    for sec in sections:
        c = cfg.get(sec["name"], {})
        more = c.get("read_more_words", 600) if c.get("read_more") else 0
        for i, st in enumerate(sec["stories"]):
            picks.append(st)
            src = by_id[st["id"]]
            if i == 0 and c.get("front"):   # front-page lead: longer; the page trims it to fit
                n, w = c.get("front_sentences", 10), c.get("front_words", 150)
            else:
                n, w = c.get("summary_sentences", 3), c.get("summary_words", 55)
            jobs.append((src["link"], src.get("html", ""), n, w, more))

    def work(job):
        url, html, n, w, more = job
        paras = article_paragraphs(url, html, max(w, more))
        lead = take_sentences(" ".join(paras), n, w + 10) if paras else ""
        return lead, paras if more else []

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(work, jobs))
    got = longer = 0
    for st, (lead, paras) in zip(picks, results):
        if len(lead.split()) >= 15:
            st["summary"] = lead
            got += 1
        # only worth a "Read more" if there's clearly more than the summary
        if sum(len(p.split()) for p in paras) >= len(st.get("summary", "").split()) + 60:
            st["more"] = paras
            longer += 1
    log(f"  article openings: {got}/{len(picks)}; longer versions: {longer}")


def first_sentences(text: str, max_words=38) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text
    cut = " ".join(words[:max_words])
    m = re.search(r"^(.*[.!?])\s", cut + " ")
    return m.group(1) if m and len(m.group(1)) > 60 else cut.rstrip(",;:") + "…"


def curate_simple(profile, stories) -> dict:
    weights = {k.lower(): v for k, v in profile.get("curation", {}).get("keywords", {}).items()}
    now = dt.datetime.now(dt.timezone.utc)

    def score(s):
        text = f"{s['title']} {s['summary']}".lower()
        kw = sum(w for k, w in weights.items() if k in text)
        age = (now - s["published"]).total_seconds() / 3600 if s["published"] else 12
        has_summary = 6 if len(s["summary"]) > 40 else 0  # favour real articles over bare links
        return kw * 10 + has_summary + s.get("priority", 0) * 20 - age

    skip = [re.compile(x, re.I) for x in profile.get("curation", {}).get("skip", [])]
    keep = [s for s in stories if not any(rx.search(f"{s['title']} — {s['source']}") for rx in skip)]
    log(f"  free mode: skipped {len(stories) - len(keep)} fluff stories")
    sections = []
    for sec in profile["section"]:
        pool = sorted((s for s in keep if s["section"] == sec["name"]), key=score, reverse=True)
        if sec.get("markets"):  # keep up to two market stories at the top
            mk = [s for s in pool if s["kind"] == "markets"][:sec.get("market_stories", 1)]
            pool = mk + [s for s in pool if s["kind"] != "markets"]
        picks = pool[: sec.get("stories", 5)]
        sections.append({"name": sec["name"], "stories": [
            {"id": s["id"], "headline": s["title"], "summary": first_sentences(s["summary"])} for s in picks]})
    return {"lede": "", "sections": sections}


def build_prompt(profile, stories, per_section=None, summary_chars=260) -> str:
    cur = profile.get("curation", {})
    pool = stories
    if per_section:  # keep the prompt small for free models with tight input limits
        pool = []
        for sec in profile["section"]:
            pool += [s for s in stories if s["section"] == sec["name"]][:per_section]
    lines = [f"[{s['id']}] ({s['section']}{' / markets' if s['kind'] == 'markets' else ''} | {s['source']}) "
             f"{s['title']} — {s['summary'][:summary_chars]}" for s in pool[:260]]
    budget = "\n".join(f"- {s['name']}: {s.get('stories', 5)} stories"
                       + (" (first 1-2 should be about the stock market)" if s.get("markets") else "")
                       for s in profile["section"])
    return f"""You are the editor of "{profile['paper'].get('title', 'The Morning Edition')}", a personal morning
newspaper printed on a small black-and-white e-ink screen.

Reader:
{cur.get('interests', '').strip()}

Candidate stories (id, section, source, headline — feed summary):
{chr(10).join(lines)}

Fill each section with up to this many stories, most important first, choosing only from candidates
labelled with that section. Leave out fluff (quizzes, listicles, sports scores, obituaries, event listings).
{budget}

Merge duplicates (keep one id). For each story write a plain, neutral headline (max 12 words) and a
SHORT summary of 1-2 sentences (max 35 words) using only facts in the candidate text. Never invent details;
if the candidate has no summary text, leave "summary" empty.
Also write a "lede": 3 sentences (max 70 words) summing up this morning's most important news.

Reply with JSON only:
{{"lede": "...", "sections": [{{"name": "...", "stories": [{{"id": 0, "headline": "...", "summary": "..."}}]}}]}}"""


def parse_plan(text, stories) -> dict:
    plan = json.loads(text[text.find("{"): text.rfind("}") + 1])
    valid = {s["id"]: s for s in stories}
    for sec in plan.get("sections", []):
        sec["stories"] = [s for s in sec.get("stories", [])
                          if isinstance(s.get("id"), int) and s["id"] in valid
                          and valid[s["id"]]["section"] == sec.get("name")]
    if not any(sec["stories"] for sec in plan.get("sections", [])):
        raise ValueError("model returned no usable stories")
    return plan


def curate_claude(profile, stories, key) -> dict:
    cur = profile.get("curation", {})
    body = json.dumps({"model": cur.get("model", "claude-sonnet-5-5"), "max_tokens": 8000,
                       "messages": [{"role": "user", "content": build_prompt(profile, stories)}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=240) as r:
        resp = json.loads(r.read())
    return parse_plan("".join(b.get("text", "") for b in resp.get("content", [])), stories)


# --------------------------------------------------------------------------- conditions

def get_json(url, accept="application/json"):
    return json.loads(http_get(url, accept))


def weather(cfg, tomorrow=False, today_date=None) -> dict:
    pts = get_json(f"https://api.weather.gov/points/{cfg['lat']},{cfg['lon']}", "application/geo+json")
    periods = get_json(pts["properties"]["forecast"], "application/geo+json")["properties"]["periods"]
    if tomorrow:
        # tonight's low, then tomorrow's daytime forecast
        night = next((p for p in periods if not p["isDaytime"]), None)
        day = next((p for p in periods if p["isDaytime"] and (today_date is None
                    or p.get("startTime", "")[:10] > today_date.isoformat())), periods[0])
        return {"label": "Felton tomorrow", "today": day["shortForecast"], "high": day["temperature"],
                "tonight": night["shortForecast"] if night else "", "low": night["temperature"] if night else None}
    day = next((p for p in periods if p["isDaytime"]), periods[0])
    night = next((p for p in periods if not p["isDaytime"] and p["number"] > day["number"]), None)
    return {"label": "Felton today", "today": day["shortForecast"], "high": day["temperature"],
            "tonight": night["shortForecast"] if night else "", "low": night["temperature"] if night else None}


def buoy(cfg) -> dict | None:
    txt = http_get(f"https://www.ndbc.noaa.gov/data/realtime2/{cfg['station']}.txt").decode()
    lines = txt.splitlines()
    cols = lines[0].lstrip("#").split()
    for row in lines[2:]:
        v = dict(zip(cols, row.split()))
        if v.get("WVHT", "MM") == "MM":
            continue
        swell = f"{float(v['WVHT']) * 3.281:.1f} ft"
        if v.get("DPD", "MM") != "MM":
            swell += f" @ {float(v['DPD']):.0f} s"
        detail = []
        if v.get("MWD", "MM") != "MM":
            detail.append(f"From {compass(float(v['MWD']))}")
        if v.get("WTMP", "MM") != "MM":
            detail.append(f"water {float(v['WTMP']) * 9 / 5 + 32:.0f}°F")
        return {"swell": swell, "detail": " · ".join(detail)}
    return None


def tides(cfg, day: dt.date) -> list[dict]:
    q = urllib.parse.urlencode({
        "begin_date": day.strftime("%Y%m%d"), "end_date": day.strftime("%Y%m%d"),
        "station": cfg["station"], "product": "predictions", "datum": "MLLW", "time_zone": "lst_ldt",
        "interval": "hilo", "units": "english", "format": "json", "application": "morning_edition"})
    data = get_json(f"https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?{q}")
    out = []
    for p in data.get("predictions", []):
        t = dt.datetime.strptime(p["t"], "%Y-%m-%d %H:%M")
        out.append({"type": p["type"], "t": t.hour * 60 + t.minute, "label": short_clock(t), "ft": float(p["v"])})
    return out


def market_series(ix) -> list[float]:
    try:
        sym = urllib.parse.quote(ix.get("yahoo") or ix["symbol"])
        data = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=1d")
        closes = data["chart"]["result"][0]["indicators"]["quote"][0]["close"]
        closes = [c for c in closes if c is not None]
        if len(closes) >= 2:
            return closes
    except Exception as exc:
        log(f"  ! yahoo {ix['name']}: {exc}")
    sym = urllib.parse.quote(ix.get("stooq") or ix["symbol"].lower() + ".us")
    rows = http_get(f"https://stooq.com/q/d/l/?s={sym}&i=d").decode().strip().splitlines()[1:]
    return [float(r.split(",")[4]) for r in rows[-23:] if r.count(",") >= 4]


def markets(cfg) -> list[dict]:
    out = []
    for ix in cfg["indices"]:
        try:
            s = market_series(ix)
            if len(s) >= 2:
                out.append({"name": ix["name"], "last": s[-1], "pct": (s[-1] / s[-2] - 1) * 100, "spark": s[-22:]})
        except Exception as exc:
            log(f"  ! market {ix['name']}: {exc}")
    return out


def safe(label, fn, *a):
    try:
        v = fn(*a)
        log(f"  {label}: ok")
        return v
    except Exception as exc:
        log(f"  ! {label}: {exc}")
        return None


# --------------------------------------------------------------------------- main

def _hm(s):
    h, m = (int(x) for x in s.split(":"))
    return h * 60 + m


def pick_edition(profile, now_local, forced=None) -> dict:
    eds = profile.get("edition") or [{"name": "Morning", "starts": "00:00", "wake": profile["paper"].get("wake_time", "06:15")}]
    if forced:
        return next(e for e in eds if e["name"].lower() == forced.lower())
    mins = now_local.hour * 60 + now_local.minute
    current = eds[0]
    for e in eds:
        if _hm(e["starts"]) <= mins:
            current = e
    return current


def next_wake_utc(profile, now_local: dt.datetime) -> dt.datetime:
    """The next time any edition's X4 wake-up comes round (at least 30 minutes away)."""
    eds = profile.get("edition") or [{"wake": profile["paper"].get("wake_time", "06:15")}]
    cands = []
    for day in (0, 1):
        for e in eds:
            m = _hm(e["wake"])
            t = (now_local + dt.timedelta(days=day)).replace(hour=m // 60, minute=m % 60, second=0, microsecond=0)
            if t > now_local + dt.timedelta(minutes=30):
                cands.append(t)
    return min(cands).astimezone(dt.timezone.utc)


def load_history(out: Path, today: str) -> dict:
    try:
        h = json.loads((out / "history.json").read_text())
        if h.get("date") == today:
            return h
    except (OSError, ValueError):
        pass
    return {"date": today, "seen": []}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default=str(Path(__file__).with_name("paper.toml")))
    ap.add_argument("--out", default="site")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--edition", help="force an edition (Morning, Afternoon, Evening)")
    args = ap.parse_args()

    profile = tomllib.loads(Path(args.profile).read_text())
    tz = ZoneInfo(profile["paper"].get("timezone", "America/Los_Angeles"))
    now_utc = dt.datetime.now(dt.timezone.utc)
    now = now_utc.astimezone(tz)
    cond = profile.get("conditions", {})
    edition = pick_edition(profile, now, args.edition)
    ahead = bool(edition.get("tomorrow"))           # evening: tomorrow's weather, tides and sun
    day_for = now.date() + dt.timedelta(days=1 if ahead else 0)
    out = Path(args.out) / "paper"
    history = load_history(out, now.date().isoformat())
    log(f"Edition: {edition['name']} ({'tomorrow' if ahead else 'today'}'s conditions); "
        f"{len(history['seen'])} stories already ran today")

    log("Fetching feeds…")
    stories = gather(profile, now_utc)
    if not stories:
        log("No stories fetched; keeping yesterday's paper.")
        return 1

    log("Conditions…")
    wx = safe("weather", weather, cond["weather"], ahead, now.date()) if "weather" in cond else None
    by = safe("buoy", buoy, cond["buoy"]) if "buoy" in cond else None
    td = safe("tides", tides, cond["tides"], day_for) if "tides" in cond else None
    mk = safe("markets", markets, cond["markets"]) if "markets" in cond else None
    sun = None
    if "weather" in cond:
        r, s = sunrise_sunset(day_for, cond["weather"]["lat"], cond["weather"]["lon"], str(tz))
        sun = (clock(r), clock(s))

    plan = None
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if key and not args.no_ai:
        log(f"Curating {len(stories)} candidates with Claude…")
        plan = safe("claude", curate_claude, profile, stories, key)
    for s in stories:
        if s["link"] in history["seen"]:
            s["priority"] = s.get("priority", 0) - 3      # ran earlier today: sink, don't drop
    if not plan:
        plan = curate_simple(profile, stories)

    by_id = {s["id"]: s for s in stories}
    if not (key and plan.get("lede")):  # free mode: use each article's own opening paragraph
        safe("article openings", add_leads, plan.get("sections", []), by_id, profile)
    plan_secs = {s["name"]: s for s in plan.get("sections", [])}
    sections = []
    for sec in profile["section"]:
        picked = plan_secs.get(sec["name"], {}).get("stories", [])
        sections.append({
            "name": sec["name"],
            "stories": [{"headline": p.get("headline") or by_id[p["id"]]["title"],
                         "summary": p.get("summary") or first_sentences(by_id[p["id"]]["summary"]),
                         "source": by_id[p["id"]]["source"],
                         "section": sec["name"],
                         "more": p.get("more") or [],
                         "lines": sec.get("summary_lines", 4)} for p in picked],
            "markets": mk if sec.get("markets") else None,
            "markets_label": "Your stocks  ·  today's close" if ahead else "Your stocks  ·  last close",
        })
        history["seen"] += [by_id[p["id"]]["link"] for p in picked if by_id[p["id"]]["link"]]

    paper = {
        "title": f"The {edition['name']} Report",
        "sun_label": "Sun tomorrow" if ahead else "Sun",
        "tides_label": "Tides tomorrow" if ahead else "Santa Cruz tides",
        "date": now, "updated": clock(now), "place": profile["paper"].get("place", ""),
        "weather": wx, "sun": sun, "buoy": by, "tides": td,
        "lede": plan.get("lede", ""),
        "sections": sections,
        "front_from": [s["name"] for s in profile["section"] if s.get("front")],
        "layout": profile["layout"],
    }
    cover = render_cover(paper)
    pages = render(paper)

    out.mkdir(parents=True, exist_ok=True)
    (out / "history.json").write_text(json.dumps({"date": history["date"], "seen": sorted(set(history["seen"]))}))
    for old in out.glob("*.bmp"):
        old.unlink()
    for i, pg in enumerate(pages, 1):
        pg.save(out / f"{i}.bmp")
    cover.save(out / "sleep.bmp")
    more_files = []
    for sid, imgs in paper.get("articles", {}).items():
        for k, im in enumerate(imgs, 1):
            name = f"m{sid}_{k}.bmp"
            im.save(out / name)
            more_files.append(name)
    sheet = Image.new("L", ((len(pages) + 1) * 490 + 10, 820), 190)
    for i, pg in enumerate([cover] + pages):
        sheet.paste(pg.convert("L"), (10 + i * 490, 10))
    sheet.save(out / "preview.png")
    meta = {
        "id": now.strftime("%Y-%m-%d-") + edition["name"].lower(),
        "edition": edition["name"],
        "pages": len(pages),
        "sleep": "sleep.bmp",
        "sections": paper.get("section_pages", [1]),
        "more": paper.get("more_index", {}),         # page -> [[headline y, story id, pages]]
        "more_files": more_files,
        "generated": now.isoformat(timespec="seconds"),
        "next_wake_utc": next_wake_utc(profile, now).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generated_local": f"{now:%a %b} {now.day}, {clock(now)}",
        "utc_offset_hours": int(now.utcoffset().total_seconds() // 3600),
        "next_wake_local": (lambda t: f"{t:%a} {clock(t)}")(next_wake_utc(profile, now).astimezone(tz)),
    }
    (out / "paper.json").write_text(json.dumps(meta, indent=2))
    (Path(args.out) / ".nojekyll").touch()
    log(f"Built {len(pages)} pages for {meta['id']}; next wake {meta['next_wake_utc']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
