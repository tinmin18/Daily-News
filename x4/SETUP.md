# Setting up The Morning Edition on the Xteink X4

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

## 3. Load the libraries and the program
1. In Chrome, open http://circuitpython.local (or the X4's IP address). Log in with any username
   and the `CIRCUITPY_WEB_API_PASSWORD` you chose.
2. Download Adafruit's two X4 project bundles from that guide (the **Helper Library** page and the
   **Weather Demo** page, "Download Project Bundle"). From their `lib` folders, upload to `/lib`:
   `adafruit_xteink_x4`, `adafruit_requests`, `adafruit_connection_manager`, `adafruit_display_text`.
3. Upload `boot.py` and `code.py` from this repo's `x4` folder to the top level.
4. Press reset (or power off and on).

It shows "Fetching today's paper…", then the front page. Turn pages with the buttons; after two
minutes it goes back to the front page and sleeps. Every morning at about 6:15 it fetches the new
paper on its own. Press the power button to wake it and read.

## If something's off
- "No paper yet": check the Wi-Fi name and password in `settings.toml`.
- Buttons go the wrong way: open the serial console; each press prints its name. Tell Claude the
  names and it will adjust `action_for()` in `code.py`.
