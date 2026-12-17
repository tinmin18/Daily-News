# The Report - fetch step (Xteink X4).
#
# Downloading over HTTPS needs a big block of memory. The reader (report.py) is
# large, so downloads run here instead: code.py starts this small module on a fresh
# restart, it fetches the paper, writes the result and restarts into the reader.
import gc
import json
import os
import time

import rtc

PAPER_URL = os.getenv("PAPER_URL", "https://tinmin18.github.io/Daily-News/paper").rstrip("/")
DIR = "/paper"
HTTP_TIMEOUT = 20
PAGE_TRIES = 3
NETWORKS_FILE = "/networks.json"
FETCH_FLAG = DIR + "/fetch.flag"
FETCH_RESULT = DIR + "/fetch.result"
WAKE_FLAG = DIR + "/wake.flag"


def log(*args):
    print("[fetch]", *args)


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


def clock_ok():
    return time.localtime().tm_year >= 2025


MONTHS = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
          "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}


def _secs(t):
    return time.mktime(time.struct_time(tuple(t[:6]) + (0, -1, -1)))


def is_stale(meta, date_hdr):
    """True if this paper's next edition should already exist by 2+ hours."""
    try:
        w = meta["next_wake_utc"]          # "2026-12-14T20:00:00Z"
        due = (int(w[0:4]), int(w[5:7]), int(w[8:10]), int(w[11:13]), int(w[14:16]), int(w[17:19]))
        now = parse_http_date(date_hdr)
        return _secs(now) - _secs(due) > 2 * 3600
    except Exception:
        return False


def parse_http_date(s):
    # "Fri, 28 Nov 2026 13:52:11 GMT"
    p = s.split()
    hh, mm, ss = (int(x) for x in p[4].split(":"))
    return time.struct_time((int(p[3]), MONTHS[p[2]], int(p[1]), hh, mm, ss, 0, -1, -1))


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
            if n < len(sources) - 1 and is_stale(meta, date_hdr):
                raise OSError("its paper is out of date")   # e.g. the Pi stopped building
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
        if more_missing(meta):
            try:
                get_more(session, meta, meta.get("generated", meta["id"]), base)
            except Exception as exc:
                log("read more:", repr(exc))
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


MORE_LEFT = 0    # Read more pages still to fetch after this pass


def more_missing(meta):
    """Read more pages of this edition not on the X4 yet."""
    have = set()
    try:
        for name in os.listdir(MORE_DIR):
            try:
                if os.stat(MORE_DIR + "/" + name)[6] >= 40000:
                    have.add(name)
            except OSError:
                pass
    except OSError:
        pass
    return [n for n in (meta.get("more_files") or []) if n not in have]


def get_more(session, meta, version, base=PAPER_URL):
    """Download the longer "Read more" pages. Old editions' pages are removed; pages
    already here are kept, so an interrupted download carries on where it stopped."""
    global MORE_LEFT
    files = meta.get("more_files") or []
    try:
        os.mkdir(MORE_DIR)
    except OSError:
        pass
    for old in os.listdir(MORE_DIR):
        if old not in files:
            try:
                os.remove(MORE_DIR + "/" + old)
            except OSError:
                pass
    todo = more_missing(meta)
    MORE_LEFT = len(todo)
    if not todo:
        return
    st = os.statvfs("/")
    free = st[0] * st[4]
    need = len(todo) * 49000 + 300000
    if free < need:
        log("read more: not enough room (%d KB free, %d KB needed)" % (free // 1024, need // 1024))
        MORE_LEFT = 0
        return
    got = 0
    for name in todo:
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
            # after a hiccup the X4 can't open another secure connection this time
            # round: stop here, and carry on after a fresh restart
            log("  %s failed: %r" % (name, exc))
            try:
                os.remove(MORE_DIR + "/" + name)
            except OSError:
                pass
            break
    MORE_LEFT = len(todo) - got
    log("read more: %d more pages, %d still to get" % (got, MORE_LEFT))


# ----------------------------------------------------------------------------- Wi-Fi setup


def run(job):
    """job: "kind attempt epoch wifi_timeout" from report.need_fetch()."""
    import microcontroller
    parts = job.split()
    kind = parts[0] if parts else "first"
    attempt = int(parts[1]) if len(parts) > 1 else 1
    epoch = int(parts[2]) if len(parts) > 2 else 0
    wifi_timeout = int(parts[3]) if len(parts) > 3 else 0
    passes = int(parts[4]) if len(parts) > 4 else 0     # Read more catch-up passes so far
    if epoch and not clock_ok():
        try:
            rtc.RTC().datetime = time.localtime(epoch + 3)
        except Exception:
            pass
    gc.collect()
    try:
        log("for", kind, "- free memory", gc.mem_free())
    except AttributeError:
        pass
    try:
        result = "new" if update(wifi_timeout=wifi_timeout or None) else "current"
    except Exception as exc:
        result = "fail " + repr(exc)[:60]
    log("result:", result)
    if MORE_LEFT and passes < 4 and not result.startswith("fail"):
        # some Read more pages are missing: carry on after a fresh restart,
        # reporting "new" if this pass brought a new paper
        try:
            if result == "new":
                with open(FETCH_RESULT, "w") as f:
                    f.write("new")
            with open(FETCH_FLAG, "w") as f:
                f.write("%s %d %d %d %d" % (kind, attempt, time.time() if clock_ok() else 0,
                                            wifi_timeout, passes + 1))
            microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
            microcontroller.reset()
        except OSError:
            pass
    try:
        if result == "current":         # an earlier pass may have brought the new paper
            with open(FETCH_RESULT) as f:
                result = f.read().strip() or result
    except OSError:
        pass
    try:
        with open(FETCH_RESULT, "w") as f:
            f.write(result)
        with open(WAKE_FLAG, "w") as f:
            f.write("%s+ %d %d" % (kind, attempt, time.time() if clock_ok() else 0))
    except OSError as exc:
        log("flag:", exc)
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()
