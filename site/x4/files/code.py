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
RETRY_SECONDS = 20 * 60     # when the paper isn't ready or Wi-Fi fails
MAX_RETRIES = 6
MORNING_TRIES = 3           # attempts on a timer wake, a minute apart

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

def refresh():
    wait = display.time_to_refresh
    if wait > 0:
        time.sleep(wait)
    display.refresh()


def show_cover():
    try:
        os.stat(DIR + "/sleep.bmp")
        show_page("sleep")
    except OSError:
        show_message("The Morning Report", "Press the power button to read")


def show_page(n):
    gc.collect()
    bmp = displayio.OnDiskBitmap("%s/%s.bmp" % (DIR, n))
    group = displayio.Group()
    group.append(displayio.TileGrid(bmp, pixel_shader=bmp.pixel_shader))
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
    ssid = os.getenv("CIRCUITPY_WIFI_SSID") or "?"
    rssi = None
    try:
        if wifi.radio.connected:
            rssi = wifi.radio.ap_info.rssi
        else:
            for n in wifi.radio.start_scanning_networks():
                if n.ssid == ssid:
                    rssi = n.rssi if rssi is None else max(rssi, n.rssi)
            wifi.radio.stop_scanning_networks()
    except Exception as exc:
        log("scan:", exc)
    lines.append("Wi-Fi     %s" % ssid[:22])
    if rssi is None:
        lines.append("Signal    not found")
    else:
        lines.append("Signal    %d dBm  (%s)" % (rssi, signal_label(rssi)))
    if meta:
        lines.append("Paper     %s" % meta.get("generated_local", meta.get("id", "?")))
        lines.append("Next      %s" % meta.get("next_wake_local", "tomorrow morning"))
    hist = recent_notes()
    if hist:
        lines.append("")
        lines.append("Recent:")
        lines.extend("  " + h for h in hist)
    show_message("Status", "\n".join(lines) + "\n\nAny button: back\nHold Confirm: update now\nHold Back: Wi-Fi setup", left=True)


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
SETUP_SSID = "MorningReport-Setup"
SETUP_PASSWORD = "readthenews"
SETUP_MINUTES = 10


def known_networks():
    """{ssid: password}: settings.toml's network plus any added through Wi-Fi setup."""
    nets = {}
    try:
        with open(NETWORKS_FILE) as f:
            for n in json.load(f):
                nets[n["ssid"]] = n.get("password", "")
    except (OSError, ValueError):
        pass
    s = os.getenv("CIRCUITPY_WIFI_SSID")
    if s and s not in nets:
        nets[s] = os.getenv("CIRCUITPY_WIFI_PASSWORD") or ""
    return nets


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
    order = sorted((s for s in nets if s in seen), key=lambda s: -seen[s])
    if not order:   # nothing known visible (or scan failed): still try them all
        order = list(nets)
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
    import adafruit_requests
    import socketpool
    import ssl
    import wifi

    connect_wifi(timeout=wifi_timeout, tries=2 if wifi_timeout else 3)
    pool = socketpool.SocketPool(wifi.radio)
    session = adafruit_requests.Session(pool, ssl.create_default_context())

    r = session.get(PAPER_URL + "/paper.json?t=%d" % int(time.monotonic()), timeout=HTTP_TIMEOUT)
    try:
        if r.status_code != 200:
            raise OSError("paper.json HTTP %d" % r.status_code)
        date_hdr = r.headers.get("date") or r.headers.get("Date")
        meta = r.json()
    finally:
        r.close()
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
                r = session.get("%s/%s.bmp?v=%s" % (PAPER_URL, i, version), timeout=HTTP_TIMEOUT)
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
    return True


# ----------------------------------------------------------------------------- Wi-Fi setup

def qr_group(text, x, y, scale):
    import adafruit_miniqr
    qr = adafruit_miniqr.QRCode(qr_type=3, error_correct=adafruit_miniqr.L)
    if len(text) > 50:
        qr = adafruit_miniqr.QRCode(qr_type=5, error_correct=adafruit_miniqr.L)
    qr.add_data(text.encode())
    qr.make()
    m = qr.matrix
    border = 2
    bmp = displayio.Bitmap(m.width + 2 * border, m.height + 2 * border, 2)
    for yy in range(m.height):
        for xx in range(m.width):
            if m[xx, yy]:
                bmp[xx + border, yy + border] = 1
    pal = displayio.Palette(2)
    pal[0] = 0xFFFFFF
    pal[1] = 0x000000
    g = displayio.Group(scale=scale, x=x, y=y)
    g.append(displayio.TileGrid(bmp, pixel_shader=pal))
    return g, (m.width + 2 * border) * scale


def show_setup_screen(ip):
    import vectorio
    group = displayio.Group()
    pal = displayio.Palette(1)
    pal[0] = 0xFFFFFF
    group.append(vectorio.Rectangle(pixel_shader=pal, width=480, height=800, x=0, y=0))

    def text(s, y, scale=2, x=240):
        t = label.Label(terminalio.FONT, text=s, color=0x000000, scale=scale)
        t.anchor_point = (0.5, 0)
        t.anchored_position = (x, y)
        group.append(t)

    text("Wi-Fi setup", 24, 3)
    text("1. Scan with your phone camera", 86)
    text("   to join the X4's network", 112)
    q1, size1 = qr_group("WIFI:T:WPA;S:%s;P:%s;;" % (SETUP_SSID, SETUP_PASSWORD), 0, 148, 6)
    q1.x = (480 - size1) // 2
    group.append(q1)
    y2 = 148 + size1 + 20
    text("2. Then scan this to open setup", y2)
    url = "http://%s/" % ip
    q2, size2 = qr_group(url, 0, y2 + 36, 6)
    q2.x = (480 - size2) // 2
    group.append(q2)
    yb = y2 + 36 + size2 + 14
    text("Network: %s" % SETUP_SSID, yb, 1)
    text("Password: %s   Page: %s" % (SETUP_PASSWORD, url), yb + 16, 1)
    text("Any button cancels", 770, 1)
    display.root_group = group
    refresh()


def html_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def setup_page(seen, msg=""):
    opts = "".join('<option value="%s">%s (%s)</option>' % (html_escape(s), html_escape(s),
                   "strong" if r >= -67 else "ok" if r >= -80 else "weak")
                   for s, r in sorted(seen.items(), key=lambda kv: -kv[1]))
    return """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Morning Report Wi-Fi</title><style>body{font-family:-apple-system,sans-serif;max-width:420px;margin:24px auto;padding:0 16px}
select,input,button{width:100%%;font-size:18px;padding:10px;margin:6px 0 14px;box-sizing:border-box}
button{background:#111;color:#fff;border:0;border-radius:8px}.m{color:#a00}</style></head><body>
<h2>The Report: Wi-Fi</h2><p class="m">%s</p>
<form method="POST" action="/save">
<label>Network</label><select name="ssid">%s<option value="">Other (type below)</option></select>
<label>Other network name</label><input name="other" autocapitalize="none" autocorrect="off">
<label>Password</label><input name="password" type="password">
<button type="submit">Save and connect</button></form>
<p>The X4 remembers this network and joins it whenever it's nearby.</p></body></html>""" % (msg, opts)


def wifi_setup(meta):
    """Make a temporary network, show QR codes, take a network + password from the phone."""
    import socketpool
    import wifi
    from adafruit_httpserver import POST, Request, Response, Server

    log("wifi setup")
    show_message("Wi-Fi setup", "Looking for networks...")
    try:
        seen = scan_networks()
    except Exception:
        seen = {}
    if wifi.radio.connected:
        wifi.radio.stop_station()
    wifi.radio.start_ap(SETUP_SSID, SETUP_PASSWORD)
    ip = str(wifi.radio.ipv4_address_ap)
    pool = socketpool.SocketPool(wifi.radio)
    server = Server(pool, debug=False)
    result = {}

    @server.route("/")
    def index(request: Request):
        return Response(request, setup_page(seen), content_type="text/html")

    @server.route("/save", POST)
    def save(request: Request):
        f = request.form_data
        ssid = (f.get("other") or "").strip() or (f.get("ssid") or "").strip()
        if not ssid:
            return Response(request, setup_page(seen, "Pick a network first."), content_type="text/html")
        result["ssid"] = ssid
        result["password"] = f.get("password") or ""
        return Response(request, "<h2>Saved!</h2><p>The X4 is joining <b>%s</b> and will fetch the "
                        "latest paper. You can reconnect your phone to your usual Wi-Fi.</p>" % html_escape(ssid),
                        content_type="text/html")

    show_setup_screen(ip)
    server.start(ip, port=80)
    buttons = InputManager()
    t0 = time.monotonic()
    try:
        while not result and time.monotonic() - t0 < SETUP_MINUTES * 60:
            try:
                server.poll()
            except Exception as exc:
                log("server:", exc)
            buttons.update()
            if buttons.any_pressed:
                log("setup cancelled")
                break
            time.sleep(0.05)
        time.sleep(1)       # let the "Saved" page reach the phone
        for _ in range(20):
            try:
                server.poll()
            except Exception:
                break
    finally:
        release(buttons)
        try:
            server.stop()
        except Exception:
            pass
        wifi.radio.stop_ap()
        wifi.radio.start_station()

    if not result:
        return False
    remember_network(result["ssid"], result["password"])
    note("wifi added: %s" % result["ssid"][:16], meta)
    show_message("Joining Wi-Fi", result["ssid"])
    try:
        update(wifi_timeout=20)
        show_message("Connected", "Joined %s" % result["ssid"])
        time.sleep(2)
        return True
    except Exception as exc:
        log("after setup:", repr(exc))
        show_message("Couldn't join", "%s\nCheck the password and try again." % result["ssid"])
        time.sleep(3)
        return False


# ----------------------------------------------------------------------------- buttons

def action_for(name):
    """Button name from the helper library -> what it does."""
    n = (name or "").lower()
    for key, act in (("power", "sleep"), ("confirm", "status"), ("back", "front"),
                     ("left", "prev_section"), ("right", "next_section"),
                     ("up", "prev_page"), ("down", "next_page")):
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


def read_pages(meta, start_page=1):
    buttons = InputManager()
    page = start_page
    on_status = False
    woke = last = time.monotonic()
    while time.monotonic() - last < IDLE_SECONDS:
        buttons.update()
        pressed = [i for i in range(7) if buttons.any_pressed and buttons.was_pressed(i)]
        released = [i for i in range(7) if buttons.any_released and buttons.was_released(i)]
        for i in pressed:
            name = buttons.button_name(i)
            act = action_for(name)
            log("button", i, name, "->", act)
            last = time.monotonic()
            if act == "status":
                continue                      # decided on release: tap = status, hold = update
            if act == "front" and on_status:
                continue                      # on Status: tap Back = leave, hold Back = Wi-Fi setup
            if act == "sleep":
                if time.monotonic() - woke < 2:   # the press that woke us
                    continue
                last = -IDLE_SECONDS
                break
            if on_status:                     # any button leaves the status page
                on_status = False
                show_page(page)
                continue
            pages = meta["pages"]
            new = page
            if act == "front":
                new = 1
            elif act == "next_page":
                new = min(pages, page + 1)
            elif act == "prev_page":
                new = max(1, page - 1)
            elif act == "next_section":
                new = section_jump(meta, page, 1)
            elif act == "prev_section":
                new = section_jump(meta, page, -1)
            if new != page:
                page = new
                show_page(page)
        for i in released:
            rel = action_for(buttons.button_name(i))
            if rel == "front" and on_status:
                held = buttons.held_time or 0
                last = time.monotonic()
                on_status = False
                if held >= 1.0:
                    release(buttons)
                    if wifi_setup(meta):
                        meta = load_meta()
                        page = 1
                    buttons = InputManager()
                show_page(page)
                continue
            if rel != "status":
                continue
            held = buttons.held_time or 0
            last = time.monotonic()
            if held >= 1.0:
                log("update requested")
                show_message("Updating...", "Looking for the latest paper")
                try:
                    if update(wifi_timeout=15):
                        meta = load_meta()
                        page = 1
                    else:
                        show_message("Up to date", "You have the latest paper")
                        time.sleep(2)
                except Exception as exc:
                    log("update failed:", repr(exc))
                    show_message("Couldn't update", "No Wi-Fi or newsroom unreachable")
                    time.sleep(2)
                on_status = False
                show_page(page)
            elif on_status:
                on_status = False
                show_page(page)
            else:
                on_status = True
                show_status(meta)
        time.sleep(0.02)
    release(buttons)
    show_cover()


# ----------------------------------------------------------------------------- sleep

def sleep_until_next(meta, retry=False):
    secs = 2 * 60 * 60          # clock unknown: check back in a couple of hours
    if retry:
        secs = RETRY_SECONDS
    elif meta and clock_ok() and meta.get("next_wake_utc"):
        secs = time.mktime(parse_iso_utc(meta["next_wake_utc"])) - time.time()
        if secs < 10 * 60:
            secs = RETRY_SECONDS
        secs = min(secs, 30 * 60 * 60)
    log("sleeping %d minutes" % (secs // 60))
    alarm.sleep_memory[1] = min(alarm.sleep_memory[1] + 1, 250) if retry else 0
    deep_sleep(secs)


def deep_sleep(secs):
    alarms = [alarm.time.TimeAlarm(monotonic_time=time.monotonic() + secs)]
    try:
        alarms.append(alarm.pin.PinAlarm(pin=board.BUTTON, value=False, pull=True))
    except Exception as exc:  # power button still claimed: wake on the timer only
        log("pin alarm unavailable:", exc)
    alarm.exit_and_deep_sleep_until_alarms(*alarms)


# ----------------------------------------------------------------------------- main

def main():
    wake = alarm.wake_alarm
    meta = load_meta()
    by_button = isinstance(wake, alarm.pin.PinAlarm)
    first_boot = wake is None
    log("wake:", "button" if by_button else ("first boot" if first_boot else "timer"))
    if first_boot:
        alarm.sleep_memory[1] = 0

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
    for attempt in range(1, MORNING_TRIES + 1):
        try:
            if update():
                meta = load_meta()
                note("auto-update OK", meta)
                show_cover()
            else:
                note("auto: no new paper yet", meta)
                retry = alarm.sleep_memory[1] < MAX_RETRIES
            break
        except Exception as exc:
            log("update try %d failed: %r" % (attempt, exc))
            if attempt == MORNING_TRIES:
                note("auto-update failed: %s" % repr(exc)[:20], meta)
                retry = alarm.sleep_memory[1] < MAX_RETRIES
            else:
                time.sleep(60)
    sleep_until_next(meta, retry)


try:
    main()
except Exception as exc:  # never get stuck awake draining the battery
    log("fatal:", repr(exc))
    time.sleep(5)
    deep_sleep(RETRY_SECONDS)
