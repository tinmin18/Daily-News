"""Draw The Morning Edition as 480x800 one-bit pages for the Xteink X4.

render(paper) -> list of PIL images (mode "1"), front page first.

`paper` is a plain dict:
  {
    "title": "The Morning Edition",
    "date": datetime, "updated": "5:52 am", "place": "Felton, CA",
    "weather": {"today": "...", "tonight": "..."} | None,
    "sun": ("7:01 am", "4:52 pm") | None,
    "buoy": "8.2 ft @ 14 s WNW · water 57°F" | None,
    "tides": [("H", "6:12 am", "5.4"), ...] | None,
    "lede": "...",
    "sections": [{"name": "National", "stories": [{"headline", "summary", "source"}]}],
    "layout": [  # page plan after the front page
        {"sections": ["National"], "max_pages": 3},
        {"sections": ["World", "Santa Cruz County"], "split": True},
        {"sections": ["Tech & Maker"], "max_pages": 1},
    ],
  }
"""
from __future__ import annotations

from pathlib import Path

import re
from PIL import Image, ImageDraw, ImageFont

W, H = 480, 800
M = 20                      # side margin
FOOT = 34                   # button-hint bar height
# Where the four front buttons sit under the screen (x centres) and what each does.
BUTTONS = [(60, "home", "Front"), (180, "more", "More"), (300, "prev", "Page"), (420, "next", "Page")]
ARTICLE_BUTTONS = [(60, "home", "Back"), (180, "more", "Close"), (300, "prev", "Page"), (420, "next", "Page")]
ARTICLE_MAX_PAGES = 3
_PLACED = []                # (headline y, story) for stories with a "Read more" on the page being drawn
FONT_DIR = Path(__file__).with_name("fonts")


def _f(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / name), size)


F = {
    "mast": _f("Caladea-Bold.ttf", 44),
    "dateline": _f("Caladea-Italic.ttf", 16),
    "kicker": _f("DejaVuSans-Bold.ttf", 13),
    "small": _f("DejaVuSans.ttf", 13),
    "smallb": _f("DejaVuSans-Bold.ttf", 13),
    "section": _f("Caladea-Bold.ttf", 26),
    "head": _f("Caladea-Bold.ttf", 21),
    "head_s": _f("Caladea-Bold.ttf", 20),
    "body": _f("Caladea-Regular.ttf", 18),
    "lede": _f("Caladea-Italic.ttf", 19),
    "meta": _f("Caladea-Italic.ttf", 15),
    "foot": _f("DejaVuSans.ttf", 12),
    "hint": _f("DejaVuSans.ttf", 12),
}


# ----------------------------------------------------------------------------- text helpers

def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
        else:
            if line:
                lines.append(line)
            while draw.textlength(word, font=font) > width:  # very long token
                cut = len(word)
                while cut > 1 and draw.textlength(word[:cut], font=font) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
    if line:
        lines.append(line)
    return lines


def _lh(font) -> int:
    a, d = font.getmetrics()
    return a + d + 2


def _text_block(draw, x, y, text, font, width, max_lines=None, fill=0) -> int:
    """Draw wrapped text; returns new y. Truncates with an ellipsis at max_lines."""
    lines = _wrap(draw, text, font, width)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1].rstrip()
        lines[-1] = last + "…"
    for ln in lines:
        draw.text((x, y), ln, font=font, fill=fill)
        y += _lh(font)
    return y


def _block_height(draw, text, font, width, max_lines=None) -> int:
    n = len(_wrap(draw, text, font, width))
    if max_lines:
        n = min(n, max_lines)
    return n * _lh(font)


def _rule(draw, y, weight=1, x0=M, x1=W - M):
    draw.rectangle([x0, y, x1, y + weight - 1], fill=0)


def _new_page():
    img = Image.new("L", (W, H), 255)
    return img, ImageDraw.Draw(img)


def _hint_icon(kind, size=16):
    im, dr = _canvas(size, size)
    s = size * SS
    w = SS * 2
    if kind == "home":
        dr.line([(s * .1, s * .5), (s * .5, s * .12), (s * .9, s * .5)], fill=0, width=w)
        dr.rectangle([s * .22, s * .48, s * .78, s * .92], outline=0, width=w)
        dr.rectangle([s * .42, s * .64, s * .58, s * .92], fill=0)
    elif kind == "info":
        dr.ellipse([s * .06, s * .06, s * .94, s * .94], outline=0, width=w)
        dr.ellipse([s * .43, s * .22, s * .57, s * .36], fill=0)
        dr.rectangle([s * .44, s * .44, s * .56, s * .78], fill=0)
    elif kind == "more":
        # a page with lines of text
        dr.rectangle([s * .16, s * .06, s * .84, s * .94], outline=0, width=w)
        for yy in (.3, .5, .7):
            dr.rectangle([s * .3, s * (yy - .04), s * .7, s * (yy + .04)], fill=0)
    elif kind in ("prev", "next"):
        # two solid triangles: << or >>
        for x0 in (.06, .48):
            if kind == "prev":
                pts = [(s * (x0 + .44), s * .18), (s * x0, s * .5), (s * (x0 + .44), s * .82)]
            else:
                pts = [(s * x0, s * .18), (s * (x0 + .44), s * .5), (s * x0, s * .82)]
            dr.polygon(pts, fill=0)
    return im


def _footer(img, draw, buttons=None):
    """Button-hint bar: an icon and label above each front button."""
    _rule(draw, H - FOOT, 1)
    f = F["hint"]
    for x, kind, label in buttons or BUTTONS:
        icon = _hint_icon(kind)
        lw = draw.textlength(label, font=f)
        total = 16 + 4 + lw
        x0 = x - total / 2
        if kind == "next":        # icon after the word for "Section >>"
            draw.text((x0, H - FOOT + 9), label, font=f, fill=0)
            _paste(img, icon, x0 + lw + 4, H - FOOT + 10)
        else:
            _paste(img, icon, x0, H - FOOT + 10)
            draw.text((x0 + 20, H - FOOT + 9), label, font=f, fill=0)


def _page_no(draw, page, total, y=18):
    s = f"{page} / {total}"
    draw.text((W - M - draw.textlength(s, font=F["foot"]), y), s, font=F["foot"], fill=0)


def _section_head(draw, y, name: str) -> int:
    draw.text((M, y), name, font=F["section"], fill=0)
    y += _lh(F["section"]) + 1
    _rule(draw, y, 3)
    return y + 10


# ----------------------------------------------------------------------------- stories

SUMMARY_LINES = 4


def _lines(st, small=False) -> int:
    n = st.get("lines", SUMMARY_LINES)
    return min(n, 3) if small else n


def _story_height(draw, st, width, small=False) -> int:
    hf = F["head_s"] if small else F["head"]
    h = _block_height(draw, st["headline"], hf, width, 3)
    h += _lh(F["meta"])
    if st.get("summary"):
        h += _block_height(draw, st["summary"], F["body"], width, _lines(st, small))
    return h + 12  # gap + rule


def _sentences(text: str) -> list[str]:
    return [p for p in re.split(r'(?<![A-Z]\.[A-Z]\.)(?<!\b[A-Z]\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bSt\.)(?:(?<=[.!?])|(?<=[.!?]["\u201d\u2019]))\s+(?=["\u201c]?[A-Z])', text) if p]


def _fit_story(draw, st, width, max_h):
    """Longest whole-sentence summary that fits in max_h; falls back to a clipped one."""
    if not st.get("summary"):
        return st
    sents = _sentences(st["summary"])
    for n in range(len(sents), 0, -1):
        st2 = dict(st, summary=" ".join(sents[:n]), lines=40)
        if _story_height(draw, st2, width) <= max_h:
            return st2
    for n in range(8, 1, -1):
        st2 = dict(st, lines=n)
        if _story_height(draw, st2, width) <= max_h:
            return st2
    return dict(st, lines=4)


def _draw_story(draw, y, st, width, small=False) -> int:
    if st.get("more"):
        _PLACED.append((y, st))
    hf = F["head_s"] if small else F["head"]
    y = _text_block(draw, M, y, st["headline"], hf, width, 3)
    draw.text((M, y), st.get("source", ""), font=F["meta"], fill=0)
    y += _lh(F["meta"])
    if st.get("summary"):
        y = _text_block(draw, M, y, st["summary"], F["body"], width, _lines(st, small))
    y += 5
    _rule(draw, y, 1, M, M + 60)
    return y + 7


def _fill(draw, y, bottom, stories, small=False, last_page=False) -> tuple[int, list]:
    """Place stories top-down; a story too tall for the space left is held for the next page.
    On a section's last page, the first story that doesn't fit is shortened to the whole
    sentences that do fit (at least two), rather than leaving the space empty."""
    width = W - 2 * M
    left = []
    for st in stories:
        if y + _story_height(draw, st, width, small) <= bottom:
            y = _draw_story(draw, y, st, width, small)
        elif last_page and not left and st.get("summary"):
            sents = _sentences(st["summary"])
            for n in range(len(sents) - 1, 1, -1):
                st2 = dict(st, summary=" ".join(sents[:n]), lines=40)
                if y + _story_height(draw, st2, width, small) <= bottom:
                    y = _draw_story(draw, y, st2, width, small)
                    break
            else:
                left.append(st)
        else:
            left.append(st)
    return y, left


# ----------------------------------------------------------------------------- icons & graphics
# Drawn at 4x and scaled down so curves stay smooth after the one-bit threshold.

SS = 4


def _canvas(w, h):
    im = Image.new("L", (w * SS, h * SS), 255)
    return im, ImageDraw.Draw(im)


def _paste(img, icon, x, y):
    w, h = icon.size
    img.paste(icon.resize((w // SS, h // SS), Image.LANCZOS), (int(x), int(y)))


def _sun_glyph(dr, cx, cy, r, rays=True):
    import math
    dr.ellipse([cx - r, cy - r, cx + r, cy + r], outline=0, width=SS * 2)
    if rays:
        for k in range(8):
            a = k * math.pi / 4
            x0, y0 = cx + math.cos(a) * r * 1.45, cy + math.sin(a) * r * 1.45
            x1, y1 = cx + math.cos(a) * r * 1.95, cy + math.sin(a) * r * 1.95
            dr.line([x0, y0, x1, y1], fill=0, width=SS * 2)


def _cloud_glyph(dr, x, y, w, h, fill=255):
    # three overlapping puffs with a flat base
    parts = [(x + w * .05, y + h * .35, x + w * .45, y + h), (x + w * .25, y, x + w * .75, y + h * .8),
             (x + w * .55, y + h * .25, x + w * .98, y + h)]
    for b in parts:
        dr.ellipse(b, fill=0)
    inset = SS * 2
    for b in parts:
        dr.ellipse([b[0] + inset, b[1] + inset, b[2] - inset, b[3] - inset], fill=fill)
    dr.rectangle([x + w * .2, y + h * .6, x + w * .8, y + h - inset], fill=fill)


def weather_kind(text: str) -> str:
    t = (text or "").lower()
    if any(k in t for k in ("thunder", "storm")):
        return "storm"
    if any(k in t for k in ("rain", "shower", "drizzle")):
        return "rain"
    if any(k in t for k in ("fog", "haze", "smoke", "mist")):
        return "fog"
    if "partly" in t or "mostly sunny" in t or "mostly clear" in t:
        return "partly"
    if any(k in t for k in ("cloud", "overcast")):
        return "cloud"
    return "sun" if t else "partly"


def icon_weather(kind: str, size=40) -> Image.Image:
    im, dr = _canvas(size, size)
    s = size * SS
    if kind == "sun":
        _sun_glyph(dr, s / 2, s / 2, s * .2)
    elif kind == "partly":
        _sun_glyph(dr, s * .38, s * .36, s * .15)
        _cloud_glyph(dr, s * .2, s * .42, s * .78, s * .48)
    elif kind in ("cloud", "rain", "storm", "fog"):
        top = s * .12 if kind != "cloud" else s * .22
        _cloud_glyph(dr, s * .06, top, s * .88, s * .55)
        if kind == "rain":
            for k in range(4):
                x = s * (.25 + k * .16)
                dr.line([x, s * .74, x - s * .06, s * .92], fill=0, width=SS * 2)
        if kind == "storm":
            pts = [(s * .52, s * .66), (s * .40, s * .82), (s * .52, s * .82), (s * .44, s * .98)]
            dr.line(pts, fill=0, width=SS * 3)
        if kind == "fog":
            for k in range(3):
                yy = s * (.74 + k * .09)
                dr.line([s * .15, yy, s * .85, yy], fill=0, width=SS * 2)
    return im


def icon_sunrise(size=40) -> Image.Image:
    im, dr = _canvas(size, size)
    s = size * SS
    cx, cy, r = s / 2, s * .62, s * .2
    dr.pieslice([cx - r, cy - r, cx + r, cy + r], 180, 360, outline=0, width=SS * 2, fill=255)
    import math
    for k in range(5):
        a = math.pi + k * math.pi / 4
        dr.line([cx + math.cos(a) * r * 1.4, cy + math.sin(a) * r * 1.4,
                 cx + math.cos(a) * r * 1.9, cy + math.sin(a) * r * 1.9], fill=0, width=SS * 2)
    dr.line([s * .08, cy, s * .92, cy], fill=0, width=SS * 2)
    dr.line([s * .2, cy + s * .13, s * .8, cy + s * .13], fill=0, width=SS * 1)
    return im


def icon_wave(size=40) -> Image.Image:
    import math
    im, dr = _canvas(size, size)
    s = size * SS
    # curling wave face
    pts = []
    for k in range(41):
        t = k / 40
        x = s * (.06 + .88 * t)
        y = s * (.62 - .38 * math.sin(math.pi * min(1, t * 1.25)) * (1 - t * .35))
        pts.append((x, y))
    dr.line(pts, fill=0, width=SS * 3)
    dr.arc([s * .48, s * .2, s * .78, s * .5], 200, 20, fill=0, width=SS * 3)
    for k, yy in enumerate((.74, .88)):
        wpts = [(s * (.06 + .88 * t / 30), s * yy + math.sin(t / 30 * 4 * math.pi) * s * .035) for t in range(31)]
        dr.line(wpts, fill=0, width=SS * 2)
    return im


def tide_chart(tides, width, height) -> Image.Image:
    """Smooth tide curve for the day through the high/low points (minutes after midnight)."""
    import math
    im, dr = _canvas(width, height)
    w, h = width * SS, height * SS
    pts = sorted(tides, key=lambda t: t["t"])
    if len(pts) >= 2:
        # extend one extreme beyond each end so the curve spans 0..1440
        gap0 = pts[1]["t"] - pts[0]["t"]
        gap1 = pts[-1]["t"] - pts[-2]["t"]
        pts = ([{"t": pts[0]["t"] - gap0, "ft": pts[1]["ft"]}] + pts
               + [{"t": pts[-1]["t"] + gap1, "ft": pts[-2]["ft"]}])
    lo = min(p["ft"] for p in pts)
    hi = max(p["ft"] for p in pts)
    span = (hi - lo) or 1
    pad_t, pad_b = h * .14, h * .1

    def ft_at(m):
        for a, b in zip(pts, pts[1:]):
            if a["t"] <= m <= b["t"]:
                f = (m - a["t"]) / ((b["t"] - a["t"]) or 1)
                return a["ft"] + (b["ft"] - a["ft"]) * (1 - math.cos(math.pi * f)) / 2
        return pts[-1]["ft"]

    def yy(ft):
        return pad_t + (hi - ft) / span * (h - pad_t - pad_b)

    curve = [(m / 1440 * w, yy(ft_at(m))) for m in range(0, 1441, 10)]
    dr.polygon(curve + [(w, h), (0, h)], fill=200)        # light fill reads as grey dither below
    dr.line(curve, fill=0, width=SS * 2)
    if lo < 0 < hi:                                         # zero (MLLW) line
        z = yy(0)
        for x in range(0, w, SS * 8):
            dr.line([x, z, x + SS * 4, z], fill=0, width=SS)
    for t in tides:                                         # markers at each extreme
        x, y = t["t"] / 1440 * w, yy(t["ft"])
        r = SS * 3
        dr.ellipse([x - r, y - r, x + r, y + r], fill=0)
    for frac in (.25, .5, .75):                             # 6a, noon, 6p ticks
        x = frac * w
        dr.line([x, h - SS * 6, x, h], fill=0, width=SS)
    dr.rectangle([0, 0, w - 1, h - 1], outline=0, width=SS)
    return im


def sparkline(values, width, height) -> Image.Image:
    im, dr = _canvas(width, height)
    w, h = width * SS, height * SS
    if len(values) >= 2:
        lo, hi = min(values), max(values)
        span = (hi - lo) or 1
        pts = [(i / (len(values) - 1) * (w - SS * 4) + SS * 2, SS * 2 + (hi - v) / span * (h - SS * 4))
               for i, v in enumerate(values)]
        dr.line(pts, fill=0, width=SS * 2)
        x, y = pts[-1]
        dr.ellipse([x - SS * 3, y - SS * 3, x + SS * 3, y + SS * 3], fill=0)
    return im


def _dither_grey(img):
    """Turn the light-grey tide fill into a sparse dot pattern before thresholding."""
    px = img.load()
    for yy in range(img.height):
        for xx in range(img.width):
            v = px[xx, yy]
            if 150 < v < 235:
                px[xx, yy] = 0 if (xx + 2 * yy) % 5 == 0 else 255


def _conditions(img, d, y, paper) -> int:
    colw = (W - 2 * M - 16) // 2
    xs = (M, M + colw + 16)
    ICON = 40
    tx = ICON + 10

    def panel(col, yy, icon, label, lines):
        x = xs[col]
        if icon is not None:
            _paste(img, icon, x, yy + 2)
        d.text((x + tx, yy), label.upper(), font=F["kicker"], fill=0)
        yy2 = yy + _lh(F["kicker"])
        for text, font in lines:
            yy2 = _text_block(d, x + tx, yy2, text, font, colw - tx, 2)
        return max(yy2, yy + ICON + 4)

    top = y
    # row 1: weather | sun
    r1 = y
    w = paper.get("weather")
    if w:
        big = " / ".join(v for v in (w.get("high") and f"{w['high']}°", w.get("low") and f"{w['low']}°") if v)
        lines = []
        if big:
            lines.append((big, F["head"]))
        lines.append((w.get("today", ""), F["small"]))
        if w.get("tonight"):
            lines.append(("Tonight: " + w["tonight"], F["small"]))
        r1 = max(r1, panel(0, y, icon_weather(weather_kind(w.get("today", ""))), w.get("label", "Felton today"), lines))
    if paper.get("sun"):
        rise, sset = paper["sun"]
        r1 = max(r1, panel(1, y, icon_sunrise(), paper.get("sun_label", "Sun"), [(f"Rise  {rise}", F["head_s"]),
                                                        (f"Set  {sset}", F["head_s"])]))
    y = r1 + 8
    d.line([(M, y - 4), (W - M, y - 4)], fill=0, width=1)
    # row 2: buoy | tides
    r2 = y + 4
    b = paper.get("buoy")
    if b:
        lines = [(b["swell"], F["head"]), (b.get("detail", ""), F["small"])]
        r2 = max(r2, panel(0, y + 4, icon_wave(), "Monterey Bay buoy", lines))
    tides = paper.get("tides")
    if tides:
        x = xs[1]
        d.text((x, y + 4), paper.get("tides_label", "Santa Cruz tides").upper(), font=F["kicker"], fill=0)
        cy = y + 4 + _lh(F["kicker"]) + 2
        chart = tide_chart(tides, colw, 46)
        small = chart.resize((colw, 46), Image.LANCZOS)
        _dither_grey(small)
        img.paste(small, (x, cy))
        cy += 46 + 3
        # 2x2 list of extremes
        half = colw // 2
        for i, t in enumerate(tides[:4]):
            cx = x + (i % 2) * half
            ry = cy + (i // 2) * _lh(F["small"])
            d.text((cx, ry), "H" if t["type"] == "H" else "L", font=F["smallb"], fill=0)
            d.text((cx + 12, ry), f"{t['label']} {t['ft']:.1f}'", font=F["small"], fill=0)
        r2 = max(r2, cy + 2 * _lh(F["small"]))
    y = r2 + 6
    d.line([(M + colw + 8, top), (M + colw + 8, y - 6)], fill=0, width=1)
    _rule(d, y, 1)
    return y + 12


def _markets(img, d, y, markets, label="Your stocks  ·  last close") -> int:
    """Ticker strip: name, last price, change, 1-month sparkline."""
    d.text((M, y), label.upper(), font=F["kicker"], fill=0)
    y += _lh(F["kicker"]) + 4
    n = len(markets)
    colw = (W - 2 * M - (n - 1) * 10) // max(n, 1)
    for i, mk in enumerate(markets):
        x = M + i * (colw + 10)
        d.text((x, y), mk["name"], font=F["smallb"], fill=0)
        price = f"${mk['last']:,.2f}" if mk["last"] < 10000 else f"{mk['last']:,.0f}"
        d.text((x, y + _lh(F["smallb"])), price, font=F["head"], fill=0)
        pct = mk["pct"]
        arrow = "▲" if pct >= 0 else "▼"
        d.text((x, y + _lh(F["smallb"]) + _lh(F["head"])), f"{arrow} {abs(pct):.2f}%", font=F["smallb"], fill=0)
        if mk.get("spark"):
            sp = sparkline(mk["spark"], colw, 26)
            _paste(img, sp, x, y + _lh(F["smallb"]) * 2 + _lh(F["head"]) + 2)
    y += _lh(F["smallb"]) * 2 + _lh(F["head"]) + 32
    _rule(d, y, 1)
    return y + 10

# ----------------------------------------------------------------------------- front page

def _front(paper) -> Image.Image:
    img, d = _new_page()
    y = 14
    title = paper.get("title", "The Morning Report")
    tw = d.textlength(title, font=F["mast"])
    d.text(((W - tw) / 2, y), title, font=F["mast"], fill=0)
    y += _lh(F["mast"]) + 2
    _rule(d, y, 3)
    _rule(d, y + 5, 1)
    y += 11
    dt = paper["date"]
    line = f"{dt:%a, %b} {dt.day}, {dt:%Y}  ·  {paper.get('place', '')}  ·  {paper.get('updated', '')}"
    lw = d.textlength(line, font=F["dateline"])
    d.text(((W - lw) / 2, y), line, font=F["dateline"], fill=0)
    y += _lh(F["dateline"]) + 4
    _rule(d, y, 1)
    y += 10

    # conditions: 2x2 grid of icon panels
    y = _conditions(img, d, y, paper)

    # morning summary
    if paper.get("lede"):
        d.text((M, y), "THIS MORNING", font=F["kicker"], fill=0)
        y += _lh(F["kicker"]) + 2
        y = _text_block(d, M, y, paper["lede"], F["lede"], W - 2 * M, 7) + 8
        _rule(d, y, 1)
        y += 12

    # top stories with summaries fill the rest of the page
    stories = list(paper.get("front_stories") or [])
    if stories:
        d.text((M, y), "TOP STORY" if len(stories) == 1 else "TOP STORIES", font=F["kicker"], fill=0)
        y += _lh(F["kicker"]) + 4
        bottom = H - FOOT - 8
        fitted, room = [], bottom - y
        for i, st in enumerate(stories):   # share the space; each summary ends on a full sentence
            st2 = _fit_story(d, st, W - 2 * M, room // (len(stories) - i))
            fitted.append(st2)
            room -= _story_height(d, st2, W - 2 * M)
        _, left = _fill(d, y, bottom, fitted)
        paper["front_leftover"] = [next(o for o in stories if o["headline"] == st["headline"]) for st in left]
    return img


# ----------------------------------------------------------------------------- inside pages

def _inside_pages(paper) -> list[tuple[Image.Image, str]]:
    by_name = {s["name"]: s for s in paper["sections"]}
    pages = []
    paper["section_pages"] = [1]
    for plan in paper["layout"]:
        names = [n for n in plan["sections"] if by_name.get(n, {}).get("stories")]
        if not names:
            continue
        paper["section_pages"].append(len(pages) + 2)
        if plan.get("split") and len(names) == 2:
            img, d = _new_page()
            first_page = len(pages) + 2
            mid = (H - FOOT) // 2
            for idx, (name, top, bottom) in enumerate(((names[0], 14, mid - 8), (names[1], mid + 8, H - FOOT - 8))):
                by_name[name]["page"] = first_page
                if idx == 1:
                    _rule(d, mid - 2, 2)
                y = _section_head(d, top, name)
                _fill(d, y, bottom, by_name[name]["stories"], small=True)
            pages.append((img, " / ".join(names)))
            _take_placed(paper, len(pages) + 1)
            continue
        for name in names:
            stories = list(by_name[name]["stories"])
            by_name[name]["page"] = len(pages) + 2
            for n in range(plan.get("max_pages", 1)):
                if not stories:
                    break
                img, d = _new_page()
                label = name if n == 0 else f"{name} (continued)"
                y = _section_head(d, 14, label)
                if n == 0 and by_name[name].get("markets"):
                    y = _markets(img, d, y, by_name[name]["markets"],
                                 by_name[name].get("markets_label", "Your stocks  ·  last close"))
                last = n == plan.get("max_pages", 1) - 1
                _, stories = _fill(d, y, H - FOOT - 8, stories, last_page=last)
                pages.append((img, name))
                _take_placed(paper, len(pages) + 1)
    return pages


def _take_placed(paper, page_no):
    paper.setdefault("placed", {})[page_no] = list(_PLACED)
    del _PLACED[:]


def render_article(st, section="") -> list[Image.Image]:
    """The longer version of a story, over as many pages as it needs (up to a limit)."""
    width = W - 2 * M
    bottom = H - FOOT - 10
    lines = []                       # (text or None for a paragraph gap)
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    for para in st["more"]:
        lines += _wrap(probe, para, F["body"], width) + [None]
    imgs, i = [], 0
    lh = _lh(F["body"])
    while i < len(lines) and len(imgs) < ARTICLE_MAX_PAGES:
        img, d = _new_page()
        y = 14
        if not imgs:
            kick = (section.upper() + "  ·  " if section else "") + "READ MORE"
            d.text((M, y), kick, font=F["kicker"], fill=0)
            y += _lh(F["kicker"]) + 4
            y = _text_block(d, M, y, st["headline"], F["head"], width)
            d.text((M, y), st.get("source", ""), font=F["meta"], fill=0)
            y += _lh(F["meta"]) + 4
            _rule(d, y, 2)
            y += 10
        else:
            head = st["headline"]
            while d.textlength(head + " (cont.)", font=F["meta"]) > width - 60 and " " in head:
                head = head.rsplit(" ", 1)[0] + "…"
            d.text((M, y + 4), head + " (cont.)", font=F["meta"], fill=0)
            y += _lh(F["meta"]) + 8
            _rule(d, y, 1)
            y += 10
        while i < len(lines) and y + lh <= bottom:
            if lines[i] is None:
                y += lh // 2
            else:
                d.text((M, y), lines[i], font=F["body"], fill=0)
                y += lh
            i += 1
        imgs.append((img, d))
    out = []
    for k, (img, d) in enumerate(imgs, 1):
        if len(imgs) > 1:
            _page_no(d, k, len(imgs))
        _footer(img, d, ARTICLE_BUTTONS)
        out.append(img.point(lambda p: 255 if p > 150 else 0, mode="1"))
    return out


def render_cover(paper) -> Image.Image:
    """Sleep screen: the masthead, the edition date and today's weather."""
    img, d = _new_page()
    title = paper.get("title", "The Morning Report")
    words = title.split()
    # stack the title like a nameplate: "The Morning" / "Report"
    lines = [" ".join(words[:-1]), words[-1]] if len(words) > 2 else [title]
    big = _f("Caladea-Bold.ttf", 68)
    y = 200
    _rule(d, y - 22, 3)
    _rule(d, y - 16, 1)
    for ln in lines:
        w = d.textlength(ln, font=big)
        d.text(((W - w) / 2, y), ln, font=big, fill=0)
        y += _lh(big) - 4
    y += 10
    _rule(d, y, 1)
    _rule(d, y + 4, 3)
    y += 22
    dt_ = paper["date"]
    line = f"{dt_:%A, %B} {dt_.day}, {dt_:%Y}"
    f = _f("Caladea-Italic.ttf", 22)
    d.text(((W - d.textlength(line, font=f)) / 2, y), line, font=f, fill=0)
    y += _lh(f) + 2
    place = paper.get("place", "")
    if place:
        f2 = _f("Caladea-Italic.ttf", 18)
        d.text(((W - d.textlength(place, font=f2)) / 2, y), place, font=f2, fill=0)
        y += _lh(f2)
    w = paper.get("weather")
    if w:
        y += 34
        lbl = w.get("label", "").replace("Felton ", "").upper()
        if lbl:
            kf = F["kicker"]
            d.text(((W - d.textlength(lbl, font=kf)) / 2, y), lbl, font=kf, fill=0)
        y += 18
        icon = icon_weather(weather_kind(w.get("today", "")), size=72)
        temps = " / ".join(v for v in (w.get("high") and f"{w['high']}°", w.get("low") and f"{w['low']}°") if v)
        tf = _f("Caladea-Bold.ttf", 40)
        tw = d.textlength(temps, font=tf)
        x0 = (W - (72 + 16 + tw)) / 2
        _paste(img, icon, x0, y)
        d.text((x0 + 88, y + 12), temps, font=tf, fill=0)
        y += 84
        cond = w.get("today", "")
        cf = _f("DejaVuSans.ttf", 16)
        d.text(((W - d.textlength(cond, font=cf)) / 2, y), cond, font=cf, fill=0)
    hint = "Press the power button to read"
    hf = _f("DejaVuSans.ttf", 14)
    d.text(((W - d.textlength(hint, font=hf)) / 2, H - 60), hint, font=hf, fill=0)
    return img.point(lambda p: 255 if p > 150 else 0, mode="1")


def render(paper) -> list[Image.Image]:
    # front page leads with the top story of each section listed in "front_from"
    # (default National, World); those stories move off the inside pages.
    if "front_stories" not in paper:
        picks = []
        for sec in paper["sections"]:
            if sec["name"] in paper.get("front_from", ["National", "World"]) and sec["stories"]:
                picks.append(dict(sec["stories"].pop(0), section=sec["name"]))
        paper["front_stories"] = picks
    del _PLACED[:]
    front = _front(paper)
    _take_placed(paper, 1)
    # a lead story that didn't fit on the front page goes back to the top of its section
    for st in paper.get("front_leftover", []):
        for sec in paper["sections"]:
            if st.get("section") == sec["name"]:
                sec["stories"].insert(0, {k: v for k, v in st.items() if k != "lines"} | {"lines": sec.get("lines", 4)})
    inside = _inside_pages(paper)
    total = 1 + len(inside)
    out = []
    for i, (img, label) in enumerate([(front, paper.get("title", ""))] + inside, 1):
        d = ImageDraw.Draw(img)
        _footer(img, d)
        if i > 1:
            _page_no(d, i, total)
        # crisp one-bit for e-ink
        out.append(img.point(lambda p: 255 if p > 150 else 0, mode="1"))
    # "Read more" pages, numbered in reading order; index: page -> [[headline y, id, pages]]
    paper["articles"], paper["more_index"] = {}, {}
    sid = 0
    for page_no in sorted(paper.get("placed", {})):
        for y, st in paper["placed"][page_no]:
            sid += 1
            imgs = render_article(st, st.get("section", ""))
            paper["articles"][sid] = imgs
            paper["more_index"].setdefault(str(page_no), []).append([y, sid, len(imgs)])
    return out
