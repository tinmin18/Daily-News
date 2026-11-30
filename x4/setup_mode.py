# Wi-Fi setup mode for The Report on the Xteink X4.
# Kept out of code.py so its memory is only used while you're setting up Wi-Fi.
# code.py calls wifi_setup(meta, globals()).
import time

import displayio
import terminalio

SETUP_SSID = "MorningReport-Setup"
SETUP_PASSWORD = ""          # open network: only up for a few minutes while you set up
SETUP_MINUTES = 10


def _bind(g):
    """Borrow helpers from code.py (display, labels, update, notes...)."""
    for name in ("display", "refresh", "label", "show_message", "scan_networks", "remember_network",
                 "note", "update", "InputManager", "release", "log"):
        globals()[name] = g[name]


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
    if SETUP_PASSWORD:
        wifi_qr = "WIFI:T:WPA;S:%s;P:%s;;" % (SETUP_SSID, SETUP_PASSWORD)
    else:
        wifi_qr = "WIFI:T:nopass;S:%s;;" % SETUP_SSID
    q1, size1 = qr_group(wifi_qr, 0, 148, 6)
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
    text(("Password: %s   " % SETUP_PASSWORD if SETUP_PASSWORD else "No password   ") + "Page: " + url, yb + 16, 1)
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


def wifi_setup(meta, g):
    """Make a temporary network, show QR codes, take a network + password from the phone."""
    _bind(g)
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
    if SETUP_PASSWORD:
        wifi.radio.start_ap(SETUP_SSID, SETUP_PASSWORD, channel=6,
                            authmode=[wifi.AuthMode.WPA2, wifi.AuthMode.PSK])
    else:
        wifi.radio.start_ap(SETUP_SSID, channel=6, authmode=[wifi.AuthMode.OPEN])
    log("setup network up:", SETUP_SSID, wifi.radio.ipv4_address_ap)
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

    import microcontroller
    if not result:
        # cancelled or timed out: restart cleanly so memory is fresh for reading
        show_message("Wi-Fi setup", "Cancelled.\n\nRestarting...")
        microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
        microcontroller.reset()
    remember_network(result["ssid"], result["password"])
    note("wifi added: %s" % result["ssid"][:16], meta)
    show_message("Joining Wi-Fi", "%s\n\nRestarting to fetch the paper..." % result["ssid"])
    # a clean restart joins the new network with all memory free
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()
