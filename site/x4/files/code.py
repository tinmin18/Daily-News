# The Morning Edition - Xteink X4 (CircuitPython)
#
# Every morning the X4 wakes, downloads the new paper (one-bit BMP pages built
# by the GitHub job), shows the front page and goes back to deep sleep. E-ink
# keeps the page on screen with no power.
#
# Press the power button to wake it, then turn pages with the other buttons.
# After two minutes untouched it returns to the front page and sleeps.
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
RETRY_SECONDS = 60 * 60     # when the paper isn't ready or Wi-Fi fails
MAX_RETRIES = 4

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


# ----------------------------------------------------------------------------- screen

def refresh():
    wait = display.time_to_refresh
    if wait > 0:
        time.sleep(wait)
    display.refresh()


def show_page(n):
    gc.collect()
    bmp = displayio.OnDiskBitmap("%s/%d.bmp" % (DIR, n))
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


def show_message(title, body):
    import vectorio
    group = displayio.Group()
    pal = displayio.Palette(1)
    pal[0] = 0xFFFFFF
    group.append(vectorio.Rectangle(pixel_shader=pal, width=480, height=800, x=0, y=0))
    t = label.Label(terminalio.FONT, text=title, color=0x000000, scale=3)
    t.anchor_point = (0.5, 0)
    t.anchored_position = (240, 300)
    group.append(t)
    b = label.Label(terminalio.FONT, text=body, color=0x000000, scale=2, line_spacing=1.2)
    b.anchor_point = (0.5, 0)
    b.anchored_position = (240, 370)
    group.append(b)
    display.root_group = group
    refresh()


# ----------------------------------------------------------------------------- download

def update():
    """Fetch paper.json and, if it's a new edition, all its pages. Returns True if new."""
    import adafruit_requests
    import socketpool
    import ssl
    import wifi

    if not wifi.radio.connected:
        log("connecting to Wi-Fi")
        wifi.radio.connect(os.getenv("CIRCUITPY_WIFI_SSID"), os.getenv("CIRCUITPY_WIFI_PASSWORD"))
    pool = socketpool.SocketPool(wifi.radio)
    session = adafruit_requests.Session(pool, ssl.create_default_context())

    r = session.get(PAPER_URL + "/paper.json?t=%d" % int(time.monotonic()))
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
    for i in range(1, meta["pages"] + 1):
        gc.collect()
        tmp = "%s/%d.tmp" % (DIR, i)
        r = session.get("%s/%d.bmp?v=%s" % (PAPER_URL, i, meta["id"]))
        try:
            if r.status_code != 200:
                raise OSError("page %d HTTP %d" % (i, r.status_code))
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=2048):
                    f.write(chunk)
        finally:
            r.close()
        final = "%s/%d.bmp" % (DIR, i)
        try:
            os.remove(final)
        except OSError:
            pass
        os.rename(tmp, final)
        log("page", i, "saved")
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


# ----------------------------------------------------------------------------- buttons

def action_for(name):
    """Map a button name from the helper library to -1 (back), +1 (next), 0 (front page), None (power)."""
    n = (name or "").lower()
    if "power" in n:
        return None
    if any(k in n for k in ("confirm", "ok", "select", "enter", "center", "home", "menu")):
        return 0
    if any(k in n for k in ("left", "up", "prev", "back")):
        return -1
    return 1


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
    pages = meta["pages"]
    page = start_page
    woke = last = time.monotonic()
    while time.monotonic() - last < IDLE_SECONDS:
        buttons.update()
        if buttons.any_pressed:
            for i in range(7):
                if not buttons.was_pressed(i):
                    continue
                name = buttons.button_name(i)
                act = action_for(name)
                log("button", i, name, "->", act)
                if act is None:
                    if time.monotonic() - woke < 2:   # the press that woke us
                        continue
                    last = -IDLE_SECONDS              # power while awake: go to sleep now
                    break
                new = 1 if act == 0 else max(1, min(pages, page + act))
                if new != page:
                    page = new
                    show_page(page)
                last = time.monotonic()
        time.sleep(0.02)
    release(buttons)
    if page != 1:
        show_page(1)


# ----------------------------------------------------------------------------- sleep

def sleep_until_next(meta, retry=False):
    secs = 6 * 60 * 60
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

    if by_button and have_pages(meta):
        read_pages(meta)
        sleep_until_next(meta)

    if first_boot and not have_pages(meta):
        show_message("The Morning Edition", "Fetching today's paper...")

    retry = False
    try:
        new = update()
        meta = load_meta()
        if not new and not first_boot and not by_button:
            # timer wake but the newsroom hasn't published yet
            retry = alarm.sleep_memory[1] < MAX_RETRIES
        if new or first_boot or by_button:
            show_page(1)
    except Exception as exc:
        log("update failed:", repr(exc))
        retry = alarm.sleep_memory[1] < MAX_RETRIES
        if not have_pages(meta):
            show_message("No paper yet", "Couldn't reach the newsroom.\nCheck Wi-Fi in settings.toml.\nTrying again in an hour.")

    if (first_boot or by_button) and have_pages(meta):
        read_pages(meta)
    sleep_until_next(meta, retry)


try:
    main()
except Exception as exc:  # never get stuck awake draining the battery
    log("fatal:", repr(exc))
    time.sleep(5)
    deep_sleep(RETRY_SECONDS)
