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
ctx = ssl.create_default_context()


def get(path, dest=None, tries=3):
    """GET with a timeout, retried a few times on a flaky connection."""
    for attempt in range(1, tries + 1):
        try:
            return _get(path, dest)
        except OSError as exc:
            print("    retry %d for %s (%s)" % (attempt, path, exc))
            if attempt == tries:
                raise


def _get(path, dest=None):
    """HTTP/1.0 GET over TLS. Returns bytes, or streams the body into `dest`."""
    gc.collect()
    s = ctx.wrap_socket(pool.socket(pool.AF_INET, pool.SOCK_STREAM), server_hostname=HOST)
    s.settimeout(20)
    try:
        s.connect((HOST, 443))
    except Exception:
        s.close()
        raise
    s.send(("GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: x4-installer\r\n\r\n" % (path, HOST)).encode())
    buf = bytearray(1024)
    head = b""
    body = b""
    out = None
    status = None
    try:
        while True:
            try:
                n = s.recv_into(buf)
            except OSError:
                n = 0
            if not n:
                break
            chunk = bytes(buf[:n])
            if status is None:
                head += chunk
                if b"\r\n\r\n" not in head:
                    continue
                hdr, chunk = head.split(b"\r\n\r\n", 1)
                status = int(hdr.split(b" ", 2)[1])
                if status != 200:
                    raise OSError("HTTP %d for %s" % (status, path))
                if dest:
                    out = open(dest + ".part", "wb")
            if out:
                out.write(chunk)
            else:
                body += chunk
    finally:
        s.close()
        if out:
            out.close()
    if status != 200:
        raise OSError("no response for " + path)
    if dest:
        try:
            os.remove(dest)
        except OSError:
            pass
        os.rename(dest + ".part", dest)
        return None
    return body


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
