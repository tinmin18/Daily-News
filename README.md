# Daily News for CrossPoint

A personal morning edition for an Xteink X4 running CrossPoint Reader.

```
GitHub Action (5 am daily)                     Xteink X4
  newsroom/build_edition.py                      Home > Plugins > Daily News
    fetch feeds + Felton weather + buoy   --->     lists editions.json
    Claude picks & summarizes (optional)           downloads news-YYYY-MM-DD.epub to /News
    writes site/editions/*.epub + editions.json    open it from the library
  published on GitHub Pages
```

## What's here

| Path | What it is |
|---|---|
| `daily-news.crosspoint-plugin/` | The plugin. Copy this folder to the SD card. |
| `newsroom/build_edition.py` | Builds the EPUB and the catalog. Standard-library Python 3.11+, no installs. |
| `newsroom/profile.toml` | Your sections, feeds, interests, keyword weights and conditions box. |
| `.github/workflows/daily-edition.yml` | Runs the builder every morning and publishes to GitHub Pages. |
| `tests/` | Fixture feeds used to test the builder offline. |

## Setup (about 15 minutes)

**1. Newsroom (GitHub)**
1. Create a new **public** GitHub repo named `daily-news` and push this folder to it.
2. Repo **Settings > Pages > Build and deployment > Source: GitHub Actions**.
3. Optional but recommended: **Settings > Secrets and variables > Actions > New secret**
   `ANTHROPIC_API_KEY`. With it, Claude picks and summarizes stories against your
   interests; without it, stories are ranked by the keyword weights in `profile.toml`.
4. **Actions > Daily edition > Run workflow** once. When it finishes,
   `https://<your-username>.github.io/daily-news/editions.json` should list today's edition.

**2. Reader (Xteink X4)**
1. The plugin system is only in **CrossPoint 2.0.0 RC / nightly** builds for now.
   Flash one from the CrossPoint web flasher and turn on the Plugin System.
2. Copy `daily-news.crosspoint-plugin/` to the SD card as `/plugins/daily-news/`.
3. Edit `/plugins/daily-news/config.json` so `feed_url` is your Pages address
   (no trailing slash), e.g. `https://tanen.github.io/daily-news`.
   Or, with the reader's web file manager open, use the **Daily News** card to set it.
4. On the reader: **Home > Plugins > Daily News**, pick today's edition, then open it
   from `/News`.

## Customizing

Everything is in `newsroom/profile.toml`: add or drop `[[section]]` blocks and feeds,
rewrite `interests` in plain English (this is what Claude reads), adjust keyword
weights, change the weather point or buoy station. Any RSS or Atom feed works,
and Google News search feeds (`news.google.com/rss/search?q=...`) are handy for
narrow topics.

Test locally against live feeds:

```
python3 newsroom/build_edition.py --out site --site-url http://localhost:8000
```

## Running it on a Pi instead

Clone the repo on the Pi, then in `crontab -e`:

```
15 5 * * * cd ~/daily-news && ANTHROPIC_API_KEY=... python3 newsroom/build_edition.py --out site --site-url http://<pi-ip>:8000
```

Serve it with `python3 -m http.server 8000 -d site` (a systemd service works well),
and set `feed_url` to `http://<pi-ip>:8000`. That only works on your home Wi-Fi.

## Notes

- The builder skips a feed that fails and keeps the edition going. If every feed
  fails, it leaves yesterday's catalog alone.
- Seven editions are kept, so the catalog fits on one page of the reader's list.
- Not yet tested on hardware: the plugin follows the published `device.json` and
  `plugin.js` contracts, but the plugin system is pre-release and may change.
