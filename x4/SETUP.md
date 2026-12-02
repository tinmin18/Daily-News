# Setting up The Morning Report on the Xteink X4

This replaces CrossPoint with CircuitPython. To go back later, flash CrossPoint
again from crosspointreader.com.

You need a Mac with **Chrome** (Safari can't talk to the X4 over USB) and a USB-C data cable.

## 1. Flash CircuitPython
1. Download the Xteink X4 `.bin` from https://circuitpython.org/board/xteink_x4/
2. Open https://adafruit.github.io/Adafruit_WebSerial_ESPTool/ in Chrome.
3. Plug in the X4, click **Connect**, pick **USB JTAG/serial debug unit**.
4. Click **Erase**, wait, then choose the `.bin`, set offset **0x0**, click **Program**.
5. Unplug and replug (or press reset).

## 2. Give it your Wi-Fi
Follow Adafruit's "Setting up Web Workflow" page
(https://learn.adafruit.com/circuitpython-on-the-xteink-x4-ereader) to open the REPL and create
`settings.toml`. Use the contents of `x4/settings.toml` from this repo, with your Wi-Fi name and
password filled in, and keep the `PAPER_URL` line.

## 3. Install the program (one line)
Your daily GitHub job publishes the program and all its libraries to your site. In a serial terminal
(e.g. googlechromelabs.github.io/serial-terminal, 115200 baud), get a `>>>` prompt and paste this once.
The leading `xx=0;` is there because some web terminals drop the first pasted character.

```
xx=0;exec("import wifi,socketpool,ssl,os\nif not wifi.radio.connected: wifi.radio.connect(os.getenv('MR_WIFI_SSID') or os.getenv('CIRCUITPY_WIFI_SSID'),os.getenv('MR_WIFI_PASSWORD') or os.getenv('CIRCUITPY_WIFI_PASSWORD'))\nP=socketpool.SocketPool(wifi.radio)\ns=ssl.create_default_context().wrap_socket(P.socket(P.AF_INET,P.SOCK_STREAM),server_hostname='tinmin18.github.io')\ns.connect(('tinmin18.github.io',443))\ns.send(b'GET /Daily-News/x4/install.py HTTP/1.0\\r\\nHost: tinmin18.github.io\\r\\n\\r\\n')\nd=b''\nb=bytearray(1024)\nwhile True:\n try: n=s.recv_into(b)\n except OSError: n=0\n if not n: break\n d+=b[:n]\ns.close()\nexec(d.split(b'\\r\\n\\r\\n',1)[1])\n")
```

It shows "Fetching today's paper…", then the front page. Turn pages with the buttons; after two
minutes it goes back to the front page and sleeps. Every morning at about 6:15 it fetches the new
paper on its own. Press the power button to wake it and read.

## If something's off
- "No paper yet": check the Wi-Fi name and password in `settings.toml`.
- Buttons go the wrong way: open the serial console; each press prints its name. Tell Claude the
  names and it will adjust `action_for()` in `code.py`.
