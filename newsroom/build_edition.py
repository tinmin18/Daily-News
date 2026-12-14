#!/usr/bin/env python3
"""Build today's Daily News edition as an EPUB and update editions.json.

Standard library only. Usage:
    python3 build_edition.py --profile profile.toml --out ../site \
        --site-url https://you.github.io/daily-news

Set ANTHROPIC_API_KEY to have Claude pick and summarize stories; without it,
stories are ranked by the keyword weights in the profile.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import html
import json
import os
import re
import sys
try:
    import tomllib
except ImportError:          # Python < 3.11 (older Raspberry Pi OS)
    import tomli as tomllib
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

UA = "DailyNews/1.0 (personal e-reader edition builder)"
TIMEOUT = 20


# --------------------------------------------------------------------------- fetching

def http_get(url: str, accept: str = "*/*") -> bytes:
    if url.startswith("file://"):
        return Path(url[7:]).read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def strip_html(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def child_text(el: ET.Element, *names: str) -> str:
    for c in el:
        if local(c.tag) in names and (c.text or "").strip():
            return c.text.strip()
    return ""


def parse_date(s: str) -> dt.datetime | None:
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def parse_feed(data: bytes, source: str, section: str) -> list[dict]:
    root = ET.fromstring(data)
    out = []
    entries = [e for e in root.iter() if local(e.tag) in ("item", "entry")]
    for e in entries:
        title = strip_html(child_text(e, "title"))
        if not title:
            continue
        link = child_text(e, "link")
        if not link:  # Atom
            for c in e:
                if local(c.tag) == "link" and c.get("href") and c.get("rel", "alternate") == "alternate":
                    link = c.get("href")
                    break
        summary = strip_html(child_text(e, "description", "summary", "encoded", "content"))
        published = parse_date(child_text(e, "pubDate", "published", "updated", "date"))
        src = source
        for c in e:  # Google News names the real outlet in <source>
            if local(c.tag) == "source" and (c.text or "").strip():
                src = c.text.strip()
        if src != source and title.endswith(" - " + src):
            title = title[: -len(" - " + src)]
        if summary.startswith(title):  # Google News repeats the headline
            summary = summary[len(title):].strip(" -–")
        if summary == src:
            summary = ""
        cats = [(c.text or c.get("term") or "").strip() for c in e if local(c.tag) == "category"]
        full = ""
        for c in e:  # full article HTML when the feed carries it (content:encoded / Atom content)
            if local(c.tag) in ("encoded", "content") and (c.text or "").strip():
                full = c.text
                break
        out.append({
            "title": title, "link": link, "summary": summary[:600],
            "published": published, "source": src, "section": section,
            "categories": [x for x in cats if x], "html": full,
        })
    return out


def gather(profile: dict, now: dt.datetime) -> list[dict]:
    cutoff = now - dt.timedelta(hours=profile["edition"].get("lookback_hours", 30))
    stories, seen = [], set()
    for sec in profile.get("section", []):
        for feed in sec["feeds"]:
            try:
                items = parse_feed(http_get(feed["url"], "application/rss+xml, application/atom+xml, */*"),
                                   feed["name"], sec["name"])
            except Exception as exc:  # one bad feed shouldn't sink the edition
                print(f"  ! {feed['name']} ({feed['url'][:60]}): {exc}", file=sys.stderr)
                continue
            kept = 0
            for it in items:
                if it["published"] and it["published"] < cutoff:
                    continue
                key = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:80]
                if key in seen:
                    continue
                seen.add(key)
                stories.append(it)
                kept += 1
            print(f"  {feed['name']:<20} {kept:>3} fresh / {len(items)}", file=sys.stderr)
    for i, s in enumerate(stories):
        s["id"] = i
    return stories


# --------------------------------------------------------------------------- conditions

def weather(cfg: dict) -> str | None:
    pts = json.loads(http_get(f"https://api.weather.gov/points/{cfg['lat']},{cfg['lon']}", "application/geo+json"))
    fc = json.loads(http_get(pts["properties"]["forecast"], "application/geo+json"))
    periods = fc["properties"]["periods"][:2]
    return " ".join(f"{p['name']}: {p['shortForecast']}, {p['temperature']}°{p['temperatureUnit']}." for p in periods)


def buoy(cfg: dict) -> str | None:
    txt = http_get(f"https://www.ndbc.noaa.gov/data/realtime2/{cfg['station']}.txt").decode()
    lines = txt.splitlines()
    cols = lines[0].lstrip("#").split()
    for row in lines[2:]:
        vals = dict(zip(cols, row.split()))
        if vals.get("WVHT", "MM") != "MM":
            ft = float(vals["WVHT"]) * 3.281
            parts = [f"{ft:.1f} ft"]
            if vals.get("DPD", "MM") != "MM":
                parts.append(f"@ {float(vals['DPD']):.0f} s")
            if vals.get("MWD", "MM") != "MM":
                parts.append(f"from {compass(float(vals['MWD']))}")
            if vals.get("WTMP", "MM") != "MM":
                parts.append(f"· water {float(vals['WTMP']) * 9 / 5 + 32:.0f}°F")
            return " ".join(parts)
    return None


def compass(deg: float) -> str:
    pts = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return pts[int((deg % 360) / 22.5 + 0.5) % 16]


def conditions(profile: dict) -> list[tuple[str, str]]:
    out = []
    cond = profile.get("conditions", {})
    for key, fn in (("weather", weather), ("buoy", buoy)):
        if key in cond:
            try:
                val = fn(cond[key])
                if val:
                    out.append((cond[key].get("label", key.title()), val))
            except Exception as exc:
                print(f"  ! {key}: {exc}", file=sys.stderr)
    return out


# --------------------------------------------------------------------------- curation

def curate_keywords(profile: dict, stories: list[dict]) -> dict:
    ed = profile["edition"]
    weights = {k.lower(): v for k, v in profile.get("curation", {}).get("keywords", {}).items()}
    order = [s["name"] for s in profile.get("section", [])]

    def score(s):
        text = f"{s['title']} {s['summary']}".lower()
        kw = sum(w for k, w in weights.items() if k in text)
        age = 0
        if s["published"]:
            age = (dt.datetime.now(dt.timezone.utc) - s["published"]).total_seconds() / 3600
        return kw * 10 - age * 0.2

    sections = []
    for name in order:
        pool = sorted((s for s in stories if s["section"] == name), key=score, reverse=True)
        picks = pool[: ed.get("max_per_section", 6)]
        if picks:
            sections.append({"name": name, "stories": [
                {"id": s["id"], "headline": s["title"], "summary": s["summary"]} for s in picks]})
    # trim to max_stories, taking round-robin so every section keeps its best
    cap, kept = ed.get("max_stories", 24), []
    depth = 0
    while sum(len(s) for s in kept) < cap and depth < 50:
        for i, sec in enumerate(sections):
            if len(kept) <= i:
                kept.append([])
            if depth < len(sec["stories"]) and sum(len(s) for s in kept) < cap:
                kept[i].append(sec["stories"][depth])
        depth += 1
    for sec, picks in zip(sections, kept):
        sec["stories"] = picks
    return {"lede": "", "sections": [s for s in sections if s["stories"]]}


def curate_claude(profile: dict, stories: list[dict], key: str) -> dict:
    ed, cur = profile["edition"], profile.get("curation", {})
    order = [s["name"] for s in profile.get("section", [])]
    lines = [f"[{s['id']}] ({s['section']} | {s['source']}) {s['title']} — {s['summary'][:280]}"
             for s in stories[:220]]
    prompt = f"""You are the editor of a personal morning news edition for one reader,
read on a small black-and-white e-ink screen.

Reader's interests:
{cur.get('interests', '').strip()}

Candidate stories (id, section, source, headline — feed summary):
{chr(10).join(lines)}

Pick at most {ed.get('max_stories', 24)} stories ({ed.get('max_per_section', 6)} per section max) that best fit
this reader, plus the day's genuinely major general news. Merge duplicates (keep one id). For each, write a
plain, neutral headline and a 2-3 sentence summary using only facts in the candidate text; do not invent details.
Also write a 3-4 sentence "lede" summing up the morning.

Use these section names, in this order, skipping empty ones: {json.dumps(order)}

Reply with JSON only:
{{"lede": "...", "sections": [{{"name": "...", "stories": [{{"id": 0, "headline": "...", "summary": "..."}}]}}]}}"""
    body = json.dumps({
        "model": cur.get("model", "claude-sonnet-5-5"),
        "max_tokens": 6000,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        resp = json.loads(r.read())
    text = "".join(b.get("text", "") for b in resp.get("content", []))
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    plan = json.loads(text[text.find("{"): text.rfind("}") + 1])
    valid = {s["id"] for s in stories}
    for sec in plan.get("sections", []):
        sec["stories"] = [s for s in sec.get("stories", []) if s.get("id") in valid]
    plan["sections"] = [s for s in plan.get("sections", []) if s["stories"]]
    return plan


# --------------------------------------------------------------------------- EPUB

CSS = """body{font-family:serif;margin:0 4%;line-height:1.35}
h1{font-size:1.5em;margin:.6em 0 .1em;text-align:center}
h2{font-size:1.25em;margin:.4em 0 .6em;border-bottom:2px solid #000;padding-bottom:.15em}
h3{font-size:1.05em;margin:1.1em 0 .25em}
p{margin:0 0 .4em;text-indent:0}
.date{text-align:center;margin:0 0 1em;font-style:italic}
.box{border:1.5px solid #000;padding:.4em .6em;margin:.8em 0}
.box p{margin:.15em 0}
.meta{font-size:.8em;font-style:italic;margin:.1em 0 .2em}
.lede{font-size:1.05em}
ol.toc{padding-left:1.2em}
"""

XHTML = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head><meta charset="utf-8"/><title>{title}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
{body}
</body>
</html>
"""


def e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def domain(url: str) -> str:
    m = re.match(r"https?://(?:www\.)?([^/]+)", url or "")
    return m.group(1) if m else ""


def build_epub(path: Path, profile: dict, plan: dict, stories: list[dict],
               cond: list[tuple[str, str]], today: dt.datetime) -> int:
    ed = profile["edition"]
    by_id = {s["id"]: s for s in stories}
    title = f"{ed.get('title', 'Daily News')} — {today:%a %b} {today.day}"
    date_long = f"{today:%A, %B} {today.day}, {today:%Y}"
    tz = ZoneInfo(ed.get("timezone", "UTC"))

    chapters = []  # (filename, title, xhtml body)
    sections = plan["sections"]

    front = [f"<h1>{e(ed.get('title', 'Daily News'))}</h1>",
             f'<p class="date">{e(date_long)}' + (f" · for {e(ed['reader'])}" if ed.get("reader") else "") + "</p>"]
    if cond:
        front.append('<div class="box">' + "".join(
            f"<p><b>{e(k)}:</b> {e(v)}</p>" for k, v in cond) + "</div>")
    if plan.get("lede"):
        front.append(f'<p class="lede">{e(plan["lede"])}</p>')
    front.append("<h2>In this edition</h2><ol class=\"toc\">")
    for i, sec in enumerate(sections, 1):
        front.append(f'<li><a href="s{i}.xhtml">{e(sec["name"])}</a> ({len(sec["stories"])})</li>')
    front.append("</ol>")
    chapters.append(("front.xhtml", "Front page", "\n".join(front)))

    for i, sec in enumerate(sections, 1):
        body = [f"<h2>{e(sec['name'])}</h2>"]
        for st in sec["stories"]:
            src = by_id[st["id"]]
            when = ""
            if src["published"]:
                t = src["published"].astimezone(tz)
                when = f" · {t:%a} {t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"
            body.append(f"<h3>{e(st.get('headline') or src['title'])}</h3>")
            body.append(f'<p class="meta">{e(src["source"])}{e(when)}'
                        + (f" · {e(domain(src['link']))}" if src["source"] == "Google News" else "") + "</p>")
            summ = st.get("summary") or src["summary"]
            if summ:
                body.append(f"<p>{e(summ)}</p>")
        chapters.append((f"s{i}.xhtml", sec["name"], "\n".join(body)))

    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'daily-news/' + today.strftime('%Y-%m-%d'))}"
    modified = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest = "\n".join(
        f'<item id="c{n}" href="{f}" media-type="application/xhtml+xml"/>' for n, (f, _, _) in enumerate(chapters))
    spine = "\n".join(f'<itemref idref="c{n}"/>' for n in range(len(chapters)))
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="en">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="bookid">{book_id}</dc:identifier>
<dc:title>{e(title)}</dc:title>
<dc:creator>{e(ed.get('title', 'Daily News'))}</dc:creator>
<dc:language>en</dc:language>
<dc:date>{today:%Y-%m-%d}</dc:date>
<meta property="dcterms:modified">{modified}</meta>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="css" href="style.css" media-type="text/css"/>
{manifest}
</manifest>
<spine toc="ncx">
{spine}
</spine>
</package>"""
    nav_items = "".join(f'<li><a href="{f}">{e(t)}</a></li>' for f, t, _ in chapters)
    nav = XHTML.format(title="Contents", body=f'<nav epub:type="toc" id="toc"><h2>Contents</h2><ol>{nav_items}</ol></nav>')
    points = "".join(
        f'<navPoint id="n{n}" playOrder="{n + 1}"><navLabel><text>{e(t)}</text></navLabel><content src="{f}"/></navPoint>'
        for n, (f, t, _) in enumerate(chapters))
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{book_id}"/></head>
<docTitle><text>{e(title)}</text></docTitle>
<navMap>{points}</navMap>
</ncx>"""
    container = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", CSS, compress_type=zipfile.ZIP_DEFLATED)
        for f, t, body in chapters:
            z.writestr(f"OEBPS/{f}", XHTML.format(title=e(t), body=body), compress_type=zipfile.ZIP_DEFLATED)
    return sum(len(s["stories"]) for s in sections)


# --------------------------------------------------------------------------- catalog

def update_catalog(out: Path, site_url: str, keep: int, tz: ZoneInfo, new_meta: dict) -> list[dict]:
    cat_path = out / "editions.json"
    old = []
    if cat_path.exists():
        try:
            old = json.loads(cat_path.read_text()).get("editions", [])
        except (ValueError, OSError):
            old = []
    eds = [new_meta] + [x for x in old if x.get("id") != new_meta["id"]]
    eds = [x for x in eds if (out / "editions" / f"{x['id']}.epub").exists()]
    eds.sort(key=lambda x: x["id"], reverse=True)
    keep = max(1, min(keep, 8))  # device page_size is 8; stay on one page
    for gone in eds[keep:]:
        (out / "editions" / f"{gone['id']}.epub").unlink(missing_ok=True)
    eds = eds[:keep]
    for x in eds:  # refresh URLs in case the site moved
        x["url"] = f"{site_url}/editions/{x['id']}.epub"
    cat_path.write_text(json.dumps({
        "generated": dt.datetime.now(tz).isoformat(timespec="seconds"),
        "editions": eds,
    }, indent=2, ensure_ascii=False))
    (out / ".nojekyll").touch()
    return eds


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default=str(Path(__file__).with_name("profile.toml")))
    ap.add_argument("--out", default="site")
    ap.add_argument("--site-url", default=os.environ.get("SITE_URL", ""),
                    help="public base URL of --out, e.g. https://you.github.io/daily-news")
    ap.add_argument("--no-ai", action="store_true", help="ignore ANTHROPIC_API_KEY, use keyword ranking")
    ap.add_argument("--date", help="override edition date (YYYY-MM-DD), mainly for testing")
    args = ap.parse_args()

    if not args.site_url:
        ap.error("--site-url (or SITE_URL) is required so the reader gets absolute download links")
    site_url = args.site_url.rstrip("/")
    profile = tomllib.loads(Path(args.profile).read_text())
    tz = ZoneInfo(profile["edition"].get("timezone", "UTC"))
    now = dt.datetime.now(tz)
    today = dt.datetime.fromisoformat(args.date).replace(tzinfo=tz) if args.date else now

    print("Fetching feeds…", file=sys.stderr)
    stories = gather(profile, dt.datetime.now(dt.timezone.utc))
    if not stories:
        print("No stories fetched; leaving the existing editions alone.", file=sys.stderr)
        return 1
    cond = conditions(profile)

    key = os.environ.get("ANTHROPIC_API_KEY", "")
    plan = None
    if key and not args.no_ai:
        try:
            print(f"Curating {len(stories)} candidates with Claude…", file=sys.stderr)
            plan = curate_claude(profile, stories, key)
        except Exception as exc:
            print(f"  ! Claude curation failed ({exc}); falling back to keywords", file=sys.stderr)
    if not plan or not plan.get("sections"):
        plan = curate_keywords(profile, stories)

    out = Path(args.out)
    ed_id = f"news-{today:%Y-%m-%d}"
    count = build_epub(out / "editions" / f"{ed_id}.epub", profile, plan, stories, cond, today)
    meta = {
        "id": ed_id,
        "title": f"{profile['edition'].get('title', 'Daily News')} — {today:%a %b} {today.day}",
        "blurb": f"{count} stories · {', '.join(s['name'] for s in plan['sections'])}"[:120],
        "url": f"{site_url}/editions/{ed_id}.epub",
    }
    eds = update_catalog(out, site_url, profile["edition"].get("keep_editions", 7), tz, meta)
    print(f"Built {ed_id}.epub ({count} stories); catalog has {len(eds)} edition(s).", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
