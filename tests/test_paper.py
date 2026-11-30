"""Offline end-to-end test of build_paper.py with canned responses."""
import datetime as dt, email.utils, json, math, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "newsroom"))
import build_paper as bp

now = dt.datetime.now(dt.timezone.utc)
def rss(prefix, n):
    items = "".join(f"<item><title>{prefix} story {i}: something happened in a way that makes a headline</title>"
                    f"<link>https://example.org/{prefix}/{i}</link><description>{prefix} summary {i}. "
                    "This is the first sentence of the feed summary. Here is a second sentence with more detail about it. "
                    "And a third one that should get trimmed away.</description>"
                    f"<pubDate>{email.utils.format_datetime(now - dt.timedelta(hours=i))}</pubDate></item>" for i in range(n))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'.encode()

buoy_txt = ("#YY  MM DD hh mm WDIR WSPD GST  WVHT   DPD   APD MWD   PRES  ATMP  WTMP\n"
            "#yr  mo dy hr mn degT m/s  m/s     m   sec   sec degT   hPa  degC  degC\n"
            "2026 11 27 16 40 300  6.0  8.0   2.5    14   9.1 290 1018.1  13.2  14.1\n").encode()
def fake(url, accept="*/*"):
    if "weather.gov/points" in url:
        return json.dumps({"properties": {"forecast": "https://api.weather.gov/gridpoints/MTR/1,1/forecast"}}).encode()
    if "gridpoints" in url:
        return json.dumps({"properties": {"periods": [
            {"number": 1, "isDaytime": False, "temperature": 42, "shortForecast": "Patchy Fog"},
            {"number": 2, "isDaytime": True, "temperature": 63, "shortForecast": "Mostly Sunny"},
            {"number": 3, "isDaytime": False, "temperature": 44, "shortForecast": "Mostly Clear"}]}}).encode()
    if "ndbc" in url:
        return buoy_txt
    if "tidesandcurrents" in url:
        return json.dumps({"predictions": [{"t": "2026-11-27 02:14", "v": "1.9", "type": "L"},
            {"t": "2026-11-27 08:31", "v": "5.6", "type": "H"}, {"t": "2026-11-27 15:22", "v": "-0.3", "type": "L"},
            {"t": "2026-11-27 21:47", "v": "3.9", "type": "H"}]}).encode()
    if "yahoo" in url:
        if "NVDA" in url: raise OSError("simulated yahoo failure")
        c = [5900 + 40 * math.sin(i / 3) + i * 5 for i in range(21)]
        return json.dumps({"chart": {"result": [{"indicators": {"quote": [{"close": c}]}}]}}).encode()
    if "stooq" in url:
        rows = "\n".join(f"2026-11-{i:02d},1,1,1,{180 + i * 0.7:.2f},0" for i in range(1, 25))
        return ("Date,Open,High,Low,Close,Volume\n" + rows).encode()
    if "wp-json" in url:
        iso = (now - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S")
        return json.dumps([{"title": {"rendered": "SLV braces for the first big storm of the season"}, "link": "https://lookout.co/slv-storm/",
                            "date_gmt": iso, "excerpt": {"rendered": "<p>Forecasters expect two inches of rain in the San Lorenzo Valley by Monday.</p>"}},
                           {"title": {"rendered": "Old post"}, "link": "https://lookout.co/old/", "date_gmt": "2020-01-01T00:00:00",
                            "excerpt": {"rendered": ""}}]).encode()
    if "latest-news" in url:
        d = (now.astimezone()).strftime("%Y-%m-%d")
        return (f'<html><a href="/santa-cruz/news/story/{d}/slv-storm">SLV braces for the first big storm of the season</a>'
                f'<a href="https://lookout.co/santa-cruz/news/story/{d}/hwy-17">Highway 17 overnight closures start Monday night</a>'
                '<a href="/santa-cruz/news/story/2020-01-01/old">Very old story that should be dropped</a>'
                '<a href="/about">About Lookout</a></html>').encode()
    if "example.org" in url or "lookout.co/santa-cruz" in url:
        return ("<html><nav><p>Menu item that is long enough to look like a sentence but is navigation text</p></nav>"
                "<article><figure><figcaption><p>A long photo caption describing the scene in great detail for readers</p></figcaption></figure>"
                "<p>Short line.</p><p>Sign up for our newsletter to get the best stories delivered to your inbox every single morning.</p>"
                "<p>Officials in Santa Cruz County said Thursday that crews will begin repairing the damaged roadway next week, "
                "with work expected to last about three months and cost roughly $4 million. Drivers should expect delays.</p>"
                "<p>Second paragraph adds context that may be included if the first one is short enough for the summary.</p></article></html>").encode()
    if "axios.com" in url:
        items = ""
        for i in range(24):
            cat = "World" if i % 4 == 0 else "Politics &amp; Policy"
            body = ("<![CDATA[<figure><img src='x'/><figcaption>Photo: someone</figcaption></figure>"
                    f"<p>Axios story {i} lead: The Senate passed a bill on Tuesday that would fund the government through March.</p>"
                    "<p><strong>Why it matters:</strong> It averts a shutdown days before the deadline.</p>"
                    "<ul><li>The House is expected to vote Thursday.</li></ul>]]>")
            items += (f"<item><title>Axios {cat} story {i} headline here</title><link>https://www.axios.com/{i}</link>"
                      f"<description>Short teaser {i}</description><category>{cat}</category>"
                      f"<content:encoded>{body}</content:encoded>"
                      f"<pubDate>{email.utils.format_datetime(now - dt.timedelta(hours=i))}</pubDate></item>")
        return ('<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
                f"<channel><title>Axios</title>{items}</channel></rss>").encode()
    if "npr.org/1003" in url or "npr.org/1001" in url: return rss("National", 20)
    if "pbs.org" in url and "world" in url: return rss("WorldPBS", 4)
    if "pbs.org" in url: return rss("NationalPBS", 6)
    if "bbc" in url or "guardian" in url: return rss("World", 8)
    if "npr.org/1004" in url: return rss("World", 8)
    if "lookout" in url or "Santa+Cruz" in url or "Felton" in url: return rss("SantaCruz", 3)
    if "stock+market" in url: return rss("Markets", 4)
    if "hackaday" in url: raise OSError("simulated feed outage")
    return rss("Tech", 4)

bp.http_get = fake
import build_edition; build_edition.http_get = fake
out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/papertest")
import os as _os
sys.argv = ["build_paper.py", "--out", str(out), "--no-ai"] + (["--edition", _os.environ["EDITION"]] if _os.environ.get("EDITION") else [])
rc = bp.main()
meta = json.loads((out / "paper" / "paper.json").read_text())
print("rc", rc, meta)
from PIL import Image
for i in range(1, meta["pages"] + 1):
    im = Image.open(out / "paper" / f"{i}.bmp")
    assert im.size == (480, 800) and im.mode == "1", (im.size, im.mode)
print("bmp ok:", meta["pages"], "pages,", (out / "paper" / "1.bmp").stat().st_size, "bytes each")
