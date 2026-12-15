# Installer for The Morning Report on the Xteink X4.
# Fetched and run by the one-line command in SETUP.md. It downloads every file
# listed in manifest.json from the newsroom site and writes it to the X4's
# flash, then restarts.
import gc
import json
import os

import microcontroller
import socketpool
import ssl
import wifi

# The one-line command fetched this file with adafruit_requests, whose connection
# manager keeps that secure connection open. Close it, or there's no memory left
# for the installer's own connections.
try:
    import adafruit_connection_manager
    adafruit_connection_manager.connection_manager_close_all(release_references=True)
except Exception:
    pass
gc.collect()

HOST = "tinmin18.github.io"
BASE = "/Daily-News/x4/"

if not wifi.radio.connected:
    wifi.radio.connect(os.getenv("MR_WIFI_SSID") or os.getenv("CIRCUITPY_WIFI_SSID"),
                       os.getenv("MR_WIFI_PASSWORD") or os.getenv("CIRCUITPY_WIFI_PASSWORD"))
pool = socketpool.SocketPool(wifi.radio)
# One secure connection, kept open and reused for every file: the X4 doesn't have
# the memory to open a fresh one per file.
import adafruit_requests
session = adafruit_requests.Session(pool, ssl.create_default_context())
URL = "https://" + HOST


def get(path, dest=None, tries=3):
    """GET, retried a few times on a flaky connection."""
    import time
    for attempt in range(1, tries + 1):
        try:
            return _get(path, dest)
        except Exception as exc:
            print("    retry %d for %s (%r)" % (attempt, path, exc))
            if attempt == tries:
                raise
            time.sleep(3 * attempt)


def _get(path, dest=None):
    """Returns bytes, or streams the body into `dest`."""
    gc.collect()
    r = session.get(URL + path, timeout=20)
    try:
        if r.status_code != 200:
            raise OSError("HTTP %d for %s" % (r.status_code, path))
        if not dest:
            return r.content
        with open(dest + ".part", "wb") as out:
            for chunk in r.iter_content(chunk_size=1024):
                out.write(chunk)
    finally:
        r.close()
    try:
        os.remove(dest)
    except OSError:
        pass
    os.rename(dest + ".part", dest)
    return None


def makedirs(path):
    cur = ""
    for part in path.strip("/").split("/")[:-1]:
        cur += "/" + part
        try:
            os.mkdir(cur)
        except OSError:
            pass


manifest = json.loads(get(BASE + "manifest.json"))
files = manifest["files"]
sizes = manifest.get("sizes", {})
print("Installing %d files..." % len(files))
for i, name in enumerate(files, 1):
    try:
        if name in sizes and os.stat("/" + name)[6] == sizes[name] and not name.endswith(("code.py", "boot.py", "safemode.py", "report.mpy", "report.py", "setup_mode.mpy", "setup_mode.py", "fetch.mpy", "fetch.py")):
            print("  [%d/%d] %s (already up to date)" % (i, len(files), name))
            continue
    except OSError:
        pass
    makedirs("/" + name)
    get(BASE + "files/" + name, "/" + name)
    print("  [%d/%d] %s" % (i, len(files), name))
for leftover in ("/code_off.py", "/install.py"):   # from the clean-slate install steps
    try:
        os.remove(leftover)
    except OSError:
        pass
for name in files:
    for stale in (("lib/report.py", "lib/report.mpy"), ("lib/setup_mode.py", "lib/setup_mode.mpy"),
                  ("lib/fetch.py", "lib/fetch.mpy")):
        if name == stale[1]:
            try:
                os.remove("/" + stale[0])
            except OSError:
                pass
        if name == stale[0]:
            try:
                os.remove("/" + stale[1])
            except OSError:
                pass
print("All done. Restarting into The Report...")
microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)   # don't let a misread button start safe mode
microcontroller.reset()
