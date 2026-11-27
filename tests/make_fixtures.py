import datetime as dt, email.utils, pathlib
here = pathlib.Path(__file__).parent / "fixtures"
now = dt.datetime.now(dt.timezone.utc)
rfc = lambda h: email.utils.format_datetime(now - dt.timedelta(hours=h))
iso = lambda h: (now - dt.timedelta(hours=h)).isoformat()
rss_items = "".join(f"""<item><title>{t}</title><link>https://example.org/{i}</link>
<description>&lt;p&gt;{d} &amp;amp; more&lt;/p&gt;</description><pubDate>{rfc(h)}</pubDate></item>""" for i,(t,d,h) in enumerate([
 ("Storm brings big swell to Santa Cruz", "Waves up to 20 feet expected at Steamer Lane.", 2),
 ("Vituity to staff Natividad hospitalist service", "The staffing firm takes over Dec 1.", 5),
 ("Old story", "Should be dropped by lookback.", 80),
 ("Highway 17 closed after crash", "CHP reports both directions blocked.", 1),
 ("Storm brings big swell to Santa Cruz", "Duplicate headline should be dropped.", 3),
]))
(here/"rss.xml").write_text(f'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>{rss_items}</channel></rss>')
gn = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>GN</title>
<item><title>New ESP32 e-paper board ships - CNX Software</title><link>https://news.google.com/rss/articles/abc</link>
<description>&lt;a href="x"&gt;New ESP32 e-paper board ships&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font&gt;CNX Software&lt;/font&gt;</description>
<pubDate>{rfc(4)}</pubDate><source url="https://www.cnx-software.com">CNX Software</source></item></channel></rss>"""
(here/"gnews.xml").write_text(gn)
atom = f"""<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>A</title>
<entry><title>Raspberry Pi launches e-ink HAT &lt;new&gt;</title><link rel="alternate" href="https://example.com/pi"/>
<updated>{iso(6)}</updated><summary type="html">&lt;b&gt;Cheap&lt;/b&gt; 7.5" panel for dashboards.</summary></entry></feed>"""
(here/"atom.xml").write_text(atom)
(here/"broken.xml").write_text("<rss><channel><item><title>oops")
