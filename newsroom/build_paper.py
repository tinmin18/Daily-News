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
import tomllib
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from build_edition import compass, http_get, parse_feed  # noqa: E402
from render_paper import render  # noqa: E402
from sun import clock, sunrise_sunset  # noqa: E402

from PIL import Image  # noqa: E402


def log(msg):
    print(msg, file=sys.stderr)


def short_clock(t: dt.datetime) -> str:
    return f"{t.hour % 12 or 12}:{t:%M}{'a' if t.hour < 12 else 'p'}"


# --------------------------------------------------------------------------- news

def gather(profile, now_utc) -> list[dict]:
    cutoff = now_utc - dt.timedelta(hours=profile["paper"].get("lookback_hours", 30))
    out, seen = [], set()
    for sec in profile["section"]:
        for feed in sec["feeds"]:
            try:
                items = parse_feed(http_get(feed["url"], "application/rss+xml, application/atom+xml, */*"),
                                   feed["name"], sec["name"])
            except Exception as exc:
                log(f"  ! {feed['name']} ({feed['url'][:60]}): {exc}")
                continue
            kept = 0
            for it in items:
                if it["published"] and it["published"] < cutoff:
                    continue
                key = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:80]
                if key in seen:
                    continue
                seen.add(key)
                it["kind"] = feed.get("kind", "")
                out.append(it)
                kept += 1
            log(f"  {sec['name'][:18]:<18} {feed['name']:<18} {kept:>3} fresh / {len(items)}")
    for i, s in enumerate(out):
        s["id"] = i
    return out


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
        return kw * 10 + has_summary - age

    sections = []
    for sec in profile["section"]:
        pool = sorted((s for s in stories if s["section"] == sec["name"]), key=score, reverse=True)
        if sec.get("markets"):  # keep up to two market stories at the top
            mk = [s for s in pool if s["kind"] == "markets"][:2]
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


def curate_github_models(profile, stories, token) -> dict:
    """Free option: GitHub Models, using the workflow's own GITHUB_TOKEN (needs `models: read`)."""
    cur = profile.get("curation", {})
    prompt = build_prompt(profile, stories, per_section=cur.get("free_per_section", 18), summary_chars=150)
    body = json.dumps({"model": cur.get("free_model", "openai/gpt-4o-mini"),
                       "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.2, "max_tokens": 3500,
                       "response_format": {"type": "json_object"}}).encode()
    req = urllib.request.Request("https://models.github.ai/inference/chat/completions", data=body, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "morning-edition/1.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read()
            try:
                resp = json.loads(raw)
            except ValueError:
                log(f"  github models HTTP {r.status} {r.headers.get('content-type')}: {raw[:300]!r}")
                raise
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: {exc.read()[:300]!r}") from None
    content = resp["choices"][0]["message"].get("content") or ""
    try:
        return parse_plan(content, stories)
    except ValueError:
        log(f"  github models raw reply ({len(content)} chars): {content[:400]!r}")
        log(f"  finish_reason: {resp['choices'][0].get('finish_reason')}, usage: {resp.get('usage')}")
        raise


# --------------------------------------------------------------------------- conditions

def get_json(url, accept="application/json"):
    return json.loads(http_get(url, accept))


def weather(cfg) -> dict:
    pts = get_json(f"https://api.weather.gov/points/{cfg['lat']},{cfg['lon']}", "application/geo+json")
    periods = get_json(pts["properties"]["forecast"], "application/geo+json")["properties"]["periods"]
    day = next((p for p in periods if p["isDaytime"]), periods[0])
    night = next((p for p in periods if not p["isDaytime"] and p["number"] > day["number"]), None)
    return {"today": day["shortForecast"], "high": day["temperature"],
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
        sym = urllib.parse.quote(ix["yahoo"])
        data = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=1d")
        closes = data["chart"]["result"][0]["indicators"]["quote"][0]["close"]
        closes = [c for c in closes if c is not None]
        if len(closes) >= 2:
            return closes
    except Exception as exc:
        log(f"  ! yahoo {ix['name']}: {exc}")
    sym = urllib.parse.quote(ix["stooq"])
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

def next_wake_utc(profile, now_local: dt.datetime) -> dt.datetime:
    hh, mm = (int(x) for x in profile["paper"].get("wake_time", "06:20").split(":"))
    nxt = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if nxt <= now_local + dt.timedelta(minutes=30):
        nxt += dt.timedelta(days=1)
    return nxt.astimezone(dt.timezone.utc)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default=str(Path(__file__).with_name("paper.toml")))
    ap.add_argument("--out", default="site")
    ap.add_argument("--no-ai", action="store_true")
    args = ap.parse_args()

    profile = tomllib.loads(Path(args.profile).read_text())
    tz = ZoneInfo(profile["paper"].get("timezone", "America/Los_Angeles"))
    now_utc = dt.datetime.now(dt.timezone.utc)
    now = now_utc.astimezone(tz)
    cond = profile.get("conditions", {})

    log("Fetching feeds…")
    stories = gather(profile, now_utc)
    if not stories:
        log("No stories fetched; keeping yesterday's paper.")
        return 1

    log("Conditions…")
    wx = safe("weather", weather, cond["weather"]) if "weather" in cond else None
    by = safe("buoy", buoy, cond["buoy"]) if "buoy" in cond else None
    td = safe("tides", tides, cond["tides"], now.date()) if "tides" in cond else None
    mk = safe("markets", markets, cond["markets"]) if "markets" in cond else None
    sun = None
    if "weather" in cond:
        r, s = sunrise_sunset(now.date(), cond["weather"]["lat"], cond["weather"]["lon"], str(tz))
        sun = (clock(r), clock(s))

    plan = None
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    gh_token = os.environ.get("GITHUB_TOKEN", "")
    if key and not args.no_ai:
        log(f"Curating {len(stories)} candidates with Claude…")
        plan = safe("claude", curate_claude, profile, stories, key)
    if not plan and gh_token and not args.no_ai:
        log("Curating with GitHub Models (free)…")
        plan = safe("github models", curate_github_models, profile, stories, gh_token)
    if not plan:
        plan = curate_simple(profile, stories)

    by_id = {s["id"]: s for s in stories}
    plan_secs = {s["name"]: s for s in plan.get("sections", [])}
    sections = []
    for sec in profile["section"]:
        picked = plan_secs.get(sec["name"], {}).get("stories", [])
        sections.append({
            "name": sec["name"],
            "stories": [{"headline": p.get("headline") or by_id[p["id"]]["title"],
                         "summary": p.get("summary") or first_sentences(by_id[p["id"]]["summary"]),
                         "source": by_id[p["id"]]["source"]} for p in picked],
            "markets": mk if sec.get("markets") else None,
        })

    paper = {
        "title": profile["paper"].get("title", "The Morning Edition"),
        "date": now, "updated": clock(now), "place": profile["paper"].get("place", ""),
        "weather": wx, "sun": sun, "buoy": by, "tides": td,
        "lede": plan.get("lede", ""),
        "sections": sections,
        "front_from": [s["name"] for s in profile["section"] if s.get("front")],
        "layout": profile["layout"],
    }
    pages = render(paper)

    out = Path(args.out) / "paper"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.bmp"):
        old.unlink()
    for i, pg in enumerate(pages, 1):
        pg.save(out / f"{i}.bmp")
    sheet = Image.new("L", (len(pages) * 490 + 10, 820), 190)
    for i, pg in enumerate(pages):
        sheet.paste(pg.convert("L"), (10 + i * 490, 10))
    sheet.save(out / "preview.png")
    meta = {
        "id": now.strftime("%Y-%m-%d"),
        "pages": len(pages),
        "generated": now.isoformat(timespec="seconds"),
        "next_wake_utc": next_wake_utc(profile, now).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (out / "paper.json").write_text(json.dumps(meta, indent=2))
    (Path(args.out) / ".nojekyll").touch()
    log(f"Built {len(pages)} pages for {meta['id']}; next wake {meta['next_wake_utc']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
