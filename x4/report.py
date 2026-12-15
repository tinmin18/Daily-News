# The Morning Report - Xteink X4 (CircuitPython)
#
# Every morning the X4 wakes, downloads the new paper (one-bit BMP pages built
# by the GitHub job) and goes back to sleep showing The Morning Report cover.
#
# Power button: wake it -> front page appears, and if Wi-Fi is around it also
# checks for a fresher paper. Turn pages with the other buttons. Press power
# again (or leave it two minutes) to go back to sleep on the cover.
#
# Needs in /lib: adafruit_xteink_x4, adafruit_requests, adafruit_display_text
# (all in Adafruit's X4 project bundles).

import gc
import json
import os
import time

import alarm
import board
import displayio
import rtc
import terminalio
from adafruit_display_text import label
from adafruit_xteink_x4 import BatteryMonitor, InputManager

PAPER_URL = os.getenv("PAPER_URL", "https://tinmin18.github.io/Daily-News/paper").rstrip("/")
DIR = "/paper"
IDLE_SECONDS = 120          # awake time after the last button press
WIFI_TIMEOUT = 12           # seconds to look for Wi-Fi after a button wake
HTTP_TIMEOUT = 20           # seconds before a stalled download is retried
PAGE_TRIES = 3
RETRY_SECONDS = 20 * 60     # only if the next edition time can't be worked out
MAX_RETRIES = 0             # no extra wake-ups between editions: saves battery
MORNING_TRIES = 2           # attempts at each scheduled edition, 30 s apart

display = board.DISPLAY
display.rotation = 270      # portrait, 480 x 800
battery = BatteryMonitor()


# ----------------------------------------------------------------------------- small helpers

def log(*args):
    print("[paper]", *args)


def load_meta():
    try:
        with open(DIR + "/paper.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def have_pages(meta):
    if not meta:
        return False
    try:
        for i in range(1, meta["pages"] + 1):
            os.stat("%s/%d.bmp" % (DIR, i))
        return True
    except OSError:
        return False


MONTHS = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
          "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}


def parse_http_date(s):
    # "Fri, 28 Nov 2026 13:52:11 GMT"
    p = s.split()
    hh, mm, ss = (int(x) for x in p[4].split(":"))
    return time.struct_time((int(p[3]), MONTHS[p[2]], int(p[1]), hh, mm, ss, 0, -1, -1))


def parse_iso_utc(s):
    # "2026-11-28T14:20:00Z"
    d, t = s.rstrip("Z").split("T")
    y, mo, dd = (int(x) for x in d.split("-"))
    hh, mm, ss = (int(x) for x in t.split(":"))
    return time.struct_time((y, mo, dd, hh, mm, ss, 0, -1, -1))


def clock_ok():
    return time.localtime().tm_year >= 2025


def now_label(meta=None):
    if not clock_ok():
        return "time?"
    off = (meta or {}).get("utc_offset_hours", -8)
    t = time.localtime(time.time() + off * 3600)
    h = t.tm_hour % 12 or 12
    return "%s %d:%02d%s" % (("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[t.tm_wday], h, t.tm_min,
                             "am" if t.tm_hour < 12 else "pm")


def note(event, meta=None):
    """Keep a short history of wakes and updates on flash (shown on the Status page)."""
    line = "%s  %s" % (now_label(meta), event)
    log("note:", line)
    try:
        try:
            with open(DIR + "/wakes.txt") as f:
                lines = [l.rstrip("\n") for l in f][-7:]
        except OSError:
            lines = []
        lines.append(line[:38])
        with open(DIR + "/wakes.txt", "w") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as exc:
        log("note failed:", exc)


def recent_notes(n=4):
    try:
        with open(DIR + "/wakes.txt") as f:
            return [l.rstrip("\n") for l in f][-n:]
    except OSError:
        return []


# ----------------------------------------------------------------------------- screen

_pending = []       # button presses caught while the screen was busy
_pending_rel = []   # ...and releases, with how long the button was held
_poller = None      # set by read_pages so presses during a refresh aren't lost


def _poll():
    if _poller is None:
        return
    try:
        _poller.update()
        if _poller.any_pressed:
            _pending.extend(i for i in range(7) if _poller.was_pressed(i))
        if _poller.any_released:
            held = _poller.held_time or 0
            _pending_rel.extend((i, held) for i in range(7) if _poller.was_released(i))
    except Exception:
        pass


def refresh():
    t0 = time.monotonic()
    while display.time_to_refresh > 0 and time.monotonic() - t0 < 10:
        _poll()                         # keep listening instead of sleeping blind
        time.sleep(0.02)
    display.refresh()
    t0 = time.monotonic()
    while getattr(display, "busy", False) and time.monotonic() - t0 < 5:
        _poll()
        time.sleep(0.02)


def show_cover():
    try:
        os.stat(DIR + "/sleep.bmp")
        show_page("sleep")
    except OSError:
        show_message("The Morning Report", "Press the power button to read")


def show_page(n, marker_y=None, path=None):
    """Show a paper page (or any page file), optionally with a pointer beside one headline."""
    gc.collect()
    bmp = displayio.OnDiskBitmap(path or "%s/%s.bmp" % (DIR, n))
    group = displayio.Group()
    group.append(displayio.TileGrid(bmp, pixel_shader=bmp.pixel_shader))
    if marker_y is not None:
        import vectorio
        pal = displayio.Palette(1)
        pal[0] = 0x000000
        y = int(marker_y) + 4
        group.append(vectorio.Polygon(pixel_shader=pal, x=0, y=0,
                                      points=[(2, y), (15, y + 9), (2, y + 18)]))
    try:  # battery in the middle of the footer
        pct = int(battery.percentage)
        lbl = label.Label(terminalio.FONT, text=" %d%% " % pct, color=0x000000, background_color=0xFFFFFF)
        lbl.anchor_point = (0.5, 0.5)
        lbl.anchored_position = (240, 787)
        group.append(lbl)
    except Exception as exc:
        log("battery:", exc)
    display.root_group = group
    refresh()


def signal_label(rssi):
    if rssi >= -67:
        return "strong"
    if rssi >= -75:
        return "good"
    if rssi >= -82:
        return "weak"
    return "too weak"


def show_status(meta):
    import wifi
    lines = []
    try:
        lines.append("Battery   %d%%  (%.2f V)" % (int(battery.percentage), battery.volts))
    except Exception:
        lines.append("Battery   unknown")
    ssid, rssi, state = None, None, "in range"
    try:
        if wifi.radio.connected:
            ssid, rssi, state = wifi.radio.ap_info.ssid, wifi.radio.ap_info.rssi, "connected"
        else:
            seen = scan_networks()
            known = [s for s in known_networks() if s in seen]
            if known:
                ssid = max(known, key=lambda s: seen[s])
                rssi = seen[ssid]
    except Exception as exc:
        log("scan:", exc)
    if ssid:
        lines.append("Wi-Fi     %s" % ssid[:22])
        lines.append("Signal    %d dBm  (%s, %s)" % (rssi, signal_label(rssi), state))
    else:
        lines.append("Wi-Fi     no known network here")
    lines.append("Saved     %d network(s)" % len(known_networks()))
    if meta:
        lines.append("Paper     %s" % meta.get("generated_local", meta.get("id", "?")))
        lines.append("Next      %s" % meta.get("next_wake_local", "tomorrow morning"))
    hist = recent_notes()
    if hist:
        lines.append("")
        lines.append("Recent:")
        lines.extend("  " + h for h in hist)
    show_message("Status", "\n".join(lines) + "\n\nConfirm: update now\nRight: Wi-Fi setup\nAny other button: back", left=True)


def show_message(title, body, left=False):
    import vectorio
    group = displayio.Group()
    pal = displayio.Palette(1)
    pal[0] = 0xFFFFFF
    group.append(vectorio.Rectangle(pixel_shader=pal, width=480, height=800, x=0, y=0))
    t = label.Label(terminalio.FONT, text=title, color=0x000000, scale=3)
    t.anchor_point = (0.5, 0)
    t.anchored_position = (240, 300)
    group.append(t)
    b = label.Label(terminalio.FONT, text=body, color=0x000000, scale=2, line_spacing=1.25)
    if left:
        t.anchored_position = (240, 120)
        b.anchor_point = (0, 0)
        b.anchored_position = (36, 200)
    else:
        b.anchor_point = (0.5, 0)
        b.anchored_position = (240, 370)
    group.append(b)
    display.root_group = group
    refresh()


# ----------------------------------------------------------------------------- Wi-Fi

NETWORKS_FILE = "/networks.json"


def known_networks():
    """{ssid: password}: settings.toml's network plus any added through Wi-Fi setup."""
    nets = {}
    try:
        with open(NETWORKS_FILE) as f:
            for n in json.load(f):
                nets[n["ssid"]] = n.get("password", "")
    except (OSError, ValueError):
        pass
    for key in ("MR_WIFI", "CIRCUITPY_WIFI"):
        s = os.getenv(key + "_SSID")
        if s and s not in nets:
            nets[s] = os.getenv(key + "_PASSWORD") or ""
    return nets


def migrate_settings():
    """Fix up settings.toml, then restart once if anything changed.

    - CIRCUITPY_WIFI_* makes CircuitPython join Wi-Fi and run its web server on every
      start, using memory the downloads need: rename them so only The Report connects.
    - On the X4 the power button is CircuitPython's "boot button". Holding it during the
      first second after power-on (which is how you turn it on) means safe mode.
      CIRCUITPY_SAFE_MODE_DELAY = 0 skips that check entirely."""
    try:
        with open("/settings.toml") as f:
            text = f.read()
    except OSError:
        text = ""
    new = text.replace("CIRCUITPY_WIFI_SSID", "MR_WIFI_SSID").replace(
        "CIRCUITPY_WIFI_PASSWORD", "MR_WIFI_PASSWORD")
    if "CIRCUITPY_SAFE_MODE_DELAY" not in new:
        if new and not new.endswith("\n"):
            new += "\n"
        new += "CIRCUITPY_SAFE_MODE_DELAY = 0\n"
    if new == text:
        return
    try:
        with open("/settings.toml", "w") as f:
            f.write(new)
        log("settings.toml updated (Wi-Fi by The Report only; no boot-button safe mode)")
    except OSError as exc:
        log("settings update:", exc)
        return
    import microcontroller
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()


def remember_network(ssid, password):
    try:
        with open(NETWORKS_FILE) as f:
            nets = [n for n in json.load(f) if n.get("ssid") != ssid]
    except (OSError, ValueError):
        nets = []
    nets.insert(0, {"ssid": ssid, "password": password})
    with open(NETWORKS_FILE, "w") as f:
        json.dump(nets[:12], f)


def scan_networks():
    import wifi
    best = {}
    try:
        for n in wifi.radio.start_scanning_networks():
            if n.ssid and (n.ssid not in best or n.rssi > best[n.ssid]):
                best[n.ssid] = n.rssi
    finally:
        wifi.radio.stop_scanning_networks()
    return best


def connect_wifi(timeout=None, tries=2):
    """Join the strongest known network in range, retrying weak ones."""
    import wifi
    if wifi.radio.connected:
        return
    nets = known_networks()
    try:
        seen = scan_networks()
    except Exception as exc:
        log("scan failed:", exc)
        seen = {}
    # strongest first; skip ones too weak to use (they only waste time and battery)
    order = sorted((s for s in nets if s in seen and seen[s] >= -88), key=lambda s: -seen[s])
    if not order:
        if seen:    # the scan worked and nothing usable is in range: don't keep trying
            raise ConnectionError("no known Wi-Fi in range")
        order = list(nets)  # scan failed: still try them all
    last = None
    for ssid in order:
        for attempt in range(1, tries + 1):
            log("connecting to %s (try %d)" % (ssid, attempt))
            try:
                wifi.radio.connect(ssid, nets[ssid], timeout=timeout or 20)
                try:
                    log("signal %d dBm" % wifi.radio.ap_info.rssi)
                except Exception:
                    pass
                return
            except (ConnectionError, OSError) as exc:
                last = exc
                log("  wifi:", exc)
                time.sleep(1)
    raise ConnectionError("no known Wi-Fi joined (%s)" % last)


# ----------------------------------------------------------------------------- download

def update(wifi_timeout=None):
    """Fetch paper.json and, if it's a new edition, all its pages. Returns True if new."""
    gc.collect()
    import adafruit_requests
    import socketpool
    import ssl
    import wifi

    connect_wifi(timeout=wifi_timeout, tries=2 if wifi_timeout else 3)
    gc.collect()
    pool = socketpool.SocketPool(wifi.radio)
    session = adafruit_requests.Session(pool, ssl.create_default_context())

    # at home, the Pi first (plain HTTP: quick and light on memory), then GitHub.
    # Away from home, straight to GitHub: a failed try at the Pi would leave too
    # little memory for GitHub's secure connection.
    sources = [PAPER_URL]
    local = os.getenv("MR_LOCAL_PAPER")
    home = os.getenv("MR_LOCAL_SSID") or os.getenv("MR_WIFI_SSID")
    try:
        here = wifi.radio.ap_info.ssid
    except Exception:
        here = None
    if local and home and here == home:
        sources.insert(0, local.rstrip("/"))
    for n, base in enumerate(sources):
        try:
            gc.collect()
            r = session.get(base + "/paper.json?t=%d" % int(time.monotonic()),
                            timeout=8 if n < len(sources) - 1 else HTTP_TIMEOUT)
            try:
                if r.status_code != 200:
                    raise OSError("paper.json HTTP %d" % r.status_code)
                date_hdr = r.headers.get("date") or r.headers.get("Date")
                meta = r.json()
            finally:
                r.close()
            log("source:", base)
            break
        except Exception as exc:
            log("  %s unavailable: %r" % (base, exc))
            if n == len(sources) - 1:
                raise
            # free what the failed try left behind before the next source
            try:
                import adafruit_connection_manager
                adafruit_connection_manager.connection_manager_close_all(pool)
            except Exception:
                pass
            session = None
            gc.collect()
            session = adafruit_requests.Session(pool, ssl.create_default_context())
    if date_hdr:
        try:
            rtc.RTC().datetime = parse_http_date(date_hdr)  # keep UTC on the clock
        except Exception as exc:
            log("clock:", exc)

    old = load_meta()
    if old and old.get("generated") == meta.get("generated") and have_pages(old):
        log("already have", meta["id"])
        return False

    try:
        os.mkdir(DIR)
    except OSError:
        pass
    names = [str(i) for i in range(1, meta["pages"] + 1)]
    if meta.get("sleep"):
        names.append("sleep")
    # download everything to .tmp first; only swap in the new paper once every page arrived
    version = meta.get("generated", meta["id"])
    for i in names:
        tmp = "%s/%s.tmp" % (DIR, i)
        for attempt in range(1, PAGE_TRIES + 1):
            gc.collect()
            try:
                got = 0
                r = session.get("%s/%s.bmp?v=%s" % (base, i, version), timeout=HTTP_TIMEOUT)
                try:
                    if r.status_code != 200:
                        raise OSError("page %s HTTP %d" % (i, r.status_code))
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_content(chunk_size=2048):
                            f.write(chunk)
                            got += len(chunk)
                finally:
                    try:
                        r.close()
                    except Exception:
                        pass
                if got < 40000:   # a full page is ~48 KB
                    raise OSError("page %s cut short (%d bytes)" % (i, got))
                log("page", i, "downloaded")
                break
            except Exception as exc:
                log("  page %s try %d failed: %r" % (i, attempt, exc))
                if attempt == PAGE_TRIES:
                    for j in names:   # leave the old paper untouched
                        try:
                            os.remove("%s/%s.tmp" % (DIR, j))
                        except OSError:
                            pass
                    raise
                time.sleep(2)
    for i in names:
        final = "%s/%s.bmp" % (DIR, i)
        try:
            os.remove(final)
        except OSError:
            pass
        os.rename("%s/%s.tmp" % (DIR, i), final)
    # drop leftover pages from a longer edition
    n = meta["pages"] + 1
    while True:
        try:
            os.remove("%s/%d.bmp" % (DIR, n))
            n += 1
        except OSError:
            break
    with open(DIR + "/paper.json", "w") as f:
        json.dump(meta, f)
    log("new paper", meta["id"], meta["pages"], "pages")
    try:
        get_more(session, meta, version, base)
    except Exception as exc:          # the paper itself is in; Read more is a bonus
        log("read more:", repr(exc))
    return True


MORE_DIR = DIR + "/more"


def get_more(session, meta, version, base=PAPER_URL):
    """Download the longer "Read more" pages, replacing the previous edition's."""
    files = meta.get("more_files") or []
    try:
        os.mkdir(MORE_DIR)
    except OSError:
        pass
    for old in os.listdir(MORE_DIR):      # old edition's articles go first
        try:
            os.remove(MORE_DIR + "/" + old)
        except OSError:
            pass
    if not files:
        return
    st = os.statvfs("/")
    free = st[0] * st[4]
    need = len(files) * 49000 + 300000
    if free < need:
        log("read more: not enough room (%d KB free, %d KB needed)" % (free // 1024, need // 1024))
        return
    fails = got = 0
    for name in files:
        gc.collect()
        try:
            r = session.get("%s/%s?v=%s" % (base, name, version), timeout=HTTP_TIMEOUT)
            try:
                if r.status_code != 200:
                    raise OSError("HTTP %d" % r.status_code)
                with open(MORE_DIR + "/" + name, "wb") as f:
                    for chunk in r.iter_content(chunk_size=2048):
                        f.write(chunk)
            finally:
                r.close()
            got += 1
        except Exception as exc:
            fails += 1
            log("  %s failed: %r" % (name, exc))
            try:
                os.remove(MORE_DIR + "/" + name)
            except OSError:
                pass
            if fails >= 3:                # Wi-Fi is struggling: stop, save the battery
                break
    log("read more: %d/%d pages" % (got, len(files)))


# ----------------------------------------------------------------------------- Wi-Fi setup

SETUP_FLAG = DIR + "/setup.flag"


def wifi_setup(meta):
    """Load the setup module only when needed, then free it again."""
    import sys
    gc.collect()
    import setup_mode
    try:
        return setup_mode.wifi_setup(meta, globals())
    finally:
        sys.modules.pop("setup_mode", None)
        del setup_mode
        gc.collect()


# ----------------------------------------------------------------------------- buttons

def action_for(name):
    """Button name from the helper library -> what it does."""
    n = (name or "").lower()
    for key, act in (("power", "sleep"), ("confirm", "status"), ("back", "front"),
                     ("left", "prev_page"), ("right", "next_page"),          # front buttons
                     ("up", "prev_section"), ("down", "next_section")):      # side buttons
        if key in n:
            return act
    return "next_page"


def section_jump(meta, page, step):
    starts = sorted(set(meta.get("sections") or [1]))
    if step > 0:
        later = [s for s in starts if s > page]
        return later[0] if later else page
    current = max([s for s in starts if s <= page] or [1])
    earlier = [s for s in starts if s < current]
    return earlier[-1] if earlier else 1


def release(obj):
    """Free the pins a helper holds (the power button is needed as the wake-up alarm)."""
    for fn in ("deinit",):
        if hasattr(obj, fn):
            try:
                getattr(obj, fn)()
            except Exception:
                pass
    for v in list(getattr(obj, "__dict__", {}).values()):
        for item in (v if isinstance(v, (list, tuple)) else (v,)):
            if hasattr(item, "deinit"):
                try:
                    item.deinit()
                except Exception:
                    pass


_held = []   # button helpers in use, freed if anything crashes


HOLD_SECONDS = 1.5
BACK, CONFIRM = 0, 1


def article_path(sid, k):
    return "%s/m%d_%d.bmp" % (MORE_DIR, sid, k)


def has_file(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def read_pages(meta, start_page=1):
    """Button loop. Modes: page (reading the paper), select (choosing a story for Read more),
    article (reading a longer story), status. Taps act the moment a button goes down;
    holding Back for 1.5 s opens Status."""
    global _poller
    buttons = InputManager()
    _held.append(buttons)
    _poller = buttons
    del _pending[:]
    del _pending_rel[:]
    page = start_page
    mode = "page"
    sel = 0                 # chosen story on this page (select / article mode)
    art_k = 1               # page within the article
    back_t0 = None          # when Back went down (for hold -> Status)
    woke = last = time.monotonic()

    def entries():
        return (meta.get("more") or {}).get(str(page)) or []

    def show_article():
        e = entries()[sel]
        path = article_path(e[1], art_k)
        if has_file(path):
            show_page(None, path=path)
        else:
            show_message("Read more", "This story's longer version\nwasn't downloaded.\n\nBack: return")

    while time.monotonic() - last < IDLE_SECONDS:
        buttons.update()
        pressed = _pending[:] + [i for i in range(7) if buttons.any_pressed and buttons.was_pressed(i)]
        del _pending[:]
        del _pending_rel[:]
        now = time.monotonic()
        if buttons.is_pressed(BACK):
            if back_t0 is not None and now - back_t0 >= HOLD_SECONDS and mode != "status":
                back_t0 = None
                mode = "status"
                last = now
                show_status(meta)
                continue
        else:
            back_t0 = None
        target, redraw = page, False
        for i in pressed:
            act = action_for(buttons.button_name(i))
            log("button", i, buttons.button_name(i), "->", act, "(%s)" % mode)
            last = time.monotonic()
            if act == "sleep":
                if last - woke < 2:           # the press that woke us
                    continue
                last = -IDLE_SECONDS
                break
            if mode == "status":
                if act == "status":           # Confirm: update now, on a fresh start
                    show_message("Updating...", "Looking for the latest paper")
                    release(buttons)
                    restart_as("update")
                if act == "next_page":        # Right: Wi-Fi setup, on a fresh start
                    show_message("Wi-Fi setup", "Restarting into setup...")
                    try:
                        with open(SETUP_FLAG, "w") as f:
                            f.write("1")
                    except OSError as exc:
                        log("flag:", exc)
                    release(buttons)
                    import microcontroller
                    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
                    microcontroller.reset()
                mode, redraw = "page", True   # any other button: back to the paper
                continue
            if act == "front":
                back_t0 = time.monotonic()    # keep holding for Status
                if mode in ("select", "article"):
                    mode, redraw = "page", True   # Back leaves Read more
                    continue
                target = 1
                continue
            if mode == "article":
                n = entries()[sel][2]
                if act == "next_page" and art_k < n:
                    art_k += 1
                    show_article()
                elif act == "prev_page" and art_k > 1:
                    art_k -= 1
                    show_article()
                elif act in ("next_section", "prev_section"):   # side buttons: next/previous story
                    step = 1 if act == "next_section" else -1
                    if 0 <= sel + step < len(entries()):
                        sel, art_k = sel + step, 1
                        show_article()
                elif act == "status":         # Confirm: close
                    mode, redraw = "page", True
                continue
            if mode == "select":
                e = entries()
                if act in ("next_section", "next_page"):
                    sel = (sel + 1) % len(e)
                    show_page(page, e[sel][0])
                elif act in ("prev_section", "prev_page"):
                    sel = (sel - 1) % len(e)
                    show_page(page, e[sel][0])
                elif act == "status":         # Confirm: open the story
                    mode, art_k = "article", 1
                    show_article()
                continue
            # mode == "page"
            if act == "status":               # Confirm: choose a story to read more
                e = entries()
                if e:
                    mode, sel = "select", 0
                    show_page(page, e[0][0])
                continue
            pages = meta["pages"]
            if act == "next_page":
                target = min(pages, target + 1)
            elif act == "prev_page":
                target = max(1, target - 1)
            elif act == "next_section":
                target = section_jump(meta, target, 1)
            elif act == "prev_section":
                target = section_jump(meta, target, -1)
        if last < 0:
            break
        if mode == "page" and (target != page or redraw):
            page = target
            show_page(page)
        time.sleep(0.02)
    _poller = None
    release(buttons)
    show_cover()


# ----------------------------------------------------------------------------- sleep

EDITION_WAKES = ((5, 0), (12, 0), (17, 0))   # local times, as in newsroom/paper.toml


def until_next_edition(meta):
    """Seconds until the next scheduled edition wake (at least 5 minutes away)."""
    off = (meta or {}).get("utc_offset_hours", -8)
    now = time.time() + int(off * 3600)
    day = now - now % 86400
    for add in (0, 86400):
        for h, m in EDITION_WAKES:
            t = day + add + h * 3600 + m * 60
            if t - now >= 5 * 60:
                return t - now
    return 6 * 60 * 60


def sleep_until_next(meta, retry=False):
    secs = 3 * 60 * 60          # clock unknown: check back in a few hours
    if retry:
        secs = RETRY_SECONDS
    elif clock_ok():
        secs = 0
        if meta and meta.get("next_wake_utc"):
            secs = time.mktime(parse_iso_utc(meta["next_wake_utc"])) - time.time()
        if secs < 10 * 60:          # that edition already passed: wait for the next one
            secs = until_next_edition(meta)
        secs = min(secs, 30 * 60 * 60)
    log("sleeping %d minutes" % (secs // 60))
    alarm.sleep_memory[1] = min(alarm.sleep_memory[1] + 1, 250) if retry else 0
    deep_sleep(secs)


WAKE_FLAG = DIR + "/wake.flag"
DEEP_OK = DIR + "/deep.ok"


def deep_ok():
    """Deep sleep is safe once the boot-button safe-mode check is switched off."""
    if str(os.getenv("CIRCUITPY_SAFE_MODE_DELAY")) in ("0", "0.0"):
        return True
    try:
        os.stat(DEEP_OK)
        return True
    except OSError:
        return False


def deep_sleep(secs):
    """Sleep until the timer or the power button.

    Uses light sleep, then a software restart. A real deep sleep wakes through a full
    boot, and on the X4 the power button is the chip's BOOT pin, so that boot can
    read it as held and land in safe mode. A software restart skips that check."""
    import microcontroller
    for b in _held:
        release(b)
    gc.collect()
    try:
        import wifi
        wifi.radio.enabled = False      # save battery while sleeping
    except Exception:
        pass
    alarms = [alarm.time.TimeAlarm(monotonic_time=time.monotonic() + secs)]
    try:
        alarms.append(alarm.pin.PinAlarm(pin=board.BUTTON, value=False, pull=True))
    except Exception as exc:
        log("pin alarm unavailable:", exc)
    if deep_ok():
        # deep sleep uses far less battery. If its wake lands in safe mode, safemode.py
        # restarts us and the flag below says what was going on.
        try:
            with open(WAKE_FLAG, "w") as f:
                f.write("deep 1 %d" % (time.time() + secs if clock_ok() else 0))
        except OSError:
            pass
        alarm.exit_and_deep_sleep_until_alarms(*alarms)
    woke = alarm.light_sleep_until_alarms(*alarms)
    kind = "button" if isinstance(woke, alarm.pin.PinAlarm) else "timer"
    if kind == "button":                # wait for the power button to be let go
        try:
            import digitalio
            pin = digitalio.DigitalInOut(board.BUTTON)
            pin.switch_to_input(pull=digitalio.Pull.UP)
            t0 = time.monotonic()
            while not pin.value and time.monotonic() - t0 < 3:
                time.sleep(0.05)
            pin.deinit()
        except Exception:
            pass
    restart_as(kind)


def restart_as(kind, attempt=1):
    """Restart with fresh memory, remembering why (and the time: a restart loses the clock)."""
    import microcontroller
    try:
        with open(WAKE_FLAG, "w") as f:
            f.write("%s %d %d" % (kind, attempt, time.time() if clock_ok() else 0))
    except OSError:
        pass
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()


def wake_kind():
    """(kind, attempt): kind is 'button', 'timer', 'update' or 'first' (power-on / unplanned restart)."""
    w = alarm.wake_alarm
    if w is not None:
        try:
            os.remove(WAKE_FLAG)
        except OSError:
            pass
        return ("button" if isinstance(w, alarm.pin.PinAlarm) else "timer"), 1
    try:
        with open(WAKE_FLAG) as f:
            parts = f.read().split()
        os.remove(WAKE_FLAG)
        kind = parts[0]
        attempt = int(parts[1]) if len(parts) > 1 else 1
        epoch = int(parts[2]) if len(parts) > 2 else 0
        if epoch and not clock_ok():
            rtc.RTC().datetime = time.localtime(epoch + (0 if kind == "deep" else 4))
        if kind == "deep":          # woke from deep sleep through safe mode: reason unknown
            return "first", 1
        if kind in ("button", "timer", "update"):
            return kind, attempt
    except (OSError, ValueError, IndexError):
        pass
    return "first", 1


# ----------------------------------------------------------------------------- main

def safe_mode_check(meta):
    """If safemode.py had to restart us, note why on the Status page and clear its counter."""
    try:
        import microcontroller
        nvm = microcontroller.nvm
        if nvm[0] == 0xA5 and nvm[1]:
            n = nvm[2]
            reason = bytes(nvm[4:4 + n]).decode() if 0 < n <= 20 else "?"
            log("recovered from safe mode:", reason)
            if "USER" in reason:    # safemode.py rescues button safe mode: deep sleep is safe
                try:
                    open(DEEP_OK, "w").close()
                except OSError:
                    pass
            note("safe mode (%s), restarted" % reason[:14], meta)
            nvm[1] = 0
    except Exception as exc:
        log("nvm:", exc)


def main():
    migrate_settings()
    kind, attempt = wake_kind()
    meta = load_meta()
    safe_mode_check(meta)
    by_button = kind == "button"
    first_boot = kind == "first"
    log("wake:", {"first": "first boot"}.get(kind, kind), "" if attempt == 1 else "(try %d)" % attempt)

    if kind == "update":        # asked for from the Status page; runs on a fresh start
        show_message("Updating...", "Looking for the latest paper")
        try:
            if update(wifi_timeout=15):
                meta = load_meta()
                note("manual update: new paper", meta)
            else:
                note("manual update: current", meta)
                show_message("Up to date", "You have the latest paper")
                time.sleep(2)
        except Exception as exc:
            log("update failed:", repr(exc))
            note("manual update failed", meta)
            show_message("Couldn't update", "No Wi-Fi or newsroom unreachable")
            time.sleep(3)
        show_page(1)
        read_pages(meta)
        sleep_until_next(meta)
    if first_boot:
        alarm.sleep_memory[1] = 0

    # asked for Wi-Fi setup: run it first, on a clean start
    want_setup = False
    try:
        os.stat(SETUP_FLAG)
        os.remove(SETUP_FLAG)
        want_setup = True
    except OSError:
        pass
    if want_setup:
        wifi_setup(meta)            # restarts by itself after a network is saved
        if have_pages(meta):        # cancelled or timed out: back to reading
            show_page(1)
            read_pages(meta)
        sleep_until_next(meta)

    if by_button or first_boot:
        # show what we have right away, then look for a fresher paper
        if have_pages(meta):
            show_page(1)
        else:
            show_message("The Morning Report", "Fetching today's paper...")
        try:
            if update(wifi_timeout=WIFI_TIMEOUT if by_button else None):
                meta = load_meta()
                note("wake: got new paper", meta)
                show_page(1)
            else:
                note("wake: paper current", meta)
        except Exception as exc:
            log("no update:", repr(exc))
            note("wake: offline", meta)
            if not have_pages(meta):
                show_message("No paper yet", "Couldn't reach the newsroom.\nCheck Wi-Fi in settings.toml.\nTrying again in an hour.")
                sleep_until_next(meta, retry=True)
        meta = load_meta()
        read_pages(meta)        # ends by showing the cover
        sleep_until_next(meta)

    # timer wake: fetch the morning paper, then sleep on its cover
    retry = False
    try:
        if update():
            meta = load_meta()
            note("auto-update OK", meta)
            show_cover()
        else:
            note("auto: no new paper yet", meta)
            retry = alarm.sleep_memory[1] < MAX_RETRIES
    except Exception as exc:
        log("update try %d failed: %r" % (attempt, exc))
        if attempt < MORNING_TRIES:     # try again shortly, with fresh memory
            time.sleep(30)
            restart_as("timer", attempt + 1)
        note("auto-update failed: %s" % repr(exc)[:20], meta)
        retry = alarm.sleep_memory[1] < MAX_RETRIES
    sleep_until_next(meta, retry)


try:
    main()
except Exception as exc:  # never get stuck awake draining the battery
    log("fatal:", repr(exc))
    time.sleep(5)
    deep_sleep(RETRY_SECONDS)
