#!/bin/bash
# One-time setup: the Pi builds The Morning Report and serves it to the X4 on your home network.
#   curl -fsSL https://raw.githubusercontent.com/tinmin18/Daily-News/main/pi/setup.sh | bash
set -e
REPO_URL="https://github.com/tinmin18/Daily-News.git"
REPO="$HOME/daily-news"
SITE="$HOME/morning-report-site"
PORT=8080

# Port check first, so nothing is changed if something else already uses it
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ":$PORT\$" && ! systemctl is-active -q morning-report-web; then
  echo "Port $PORT is already used by something else on this Pi. Stopping; nothing was changed."
  exit 1
fi

echo "1/5 Installing git and Pillow (only these; nothing else is upgraded)..."
sudo apt-get update -qq
sudo apt-get install -y -qq --no-install-recommends git python3-pil
python3 -c 'import tomllib' 2>/dev/null || sudo apt-get install -y -qq --no-install-recommends python3-tomli

echo "2/5 Getting the newsroom code..."
if [ -d "$REPO/.git" ]; then git -C "$REPO" pull --ff-only -q; else git clone -q --depth 1 "$REPO_URL" "$REPO"; fi
chmod +x "$REPO/pi/build.sh"
mkdir -p "$SITE"

echo "3/5 Scheduling builds at 3:07 am, 10:07 am and 3:07 pm (Pi's local time)..."
# its own file in /etc/cron.d, so other tools that rewrite the crontab can't remove it
echo "7 3,10,15 * * * $USER $REPO/pi/build.sh >> $HOME/morning-report.log 2>&1" | sudo tee /etc/cron.d/morning-report >/dev/null
( crontab -l 2>/dev/null | grep -v '# morning-report' ) | crontab - 2>/dev/null || true
TZNOW=$(cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value 2>/dev/null || echo unknown)
if [ "$TZNOW" != "America/Los_Angeles" ]; then
  echo "   NOTE: the Pi's time zone is '$TZNOW'. Builds assume Pacific time."
  echo "   To fix: sudo timedatectl set-timezone America/Los_Angeles"
fi

echo "4/5 Starting the web server on port $PORT..."
sudo tee /etc/systemd/system/morning-report-web.service >/dev/null <<UNIT
[Unit]
Description=The Morning Report (pages for the X4)
After=network-online.target

[Service]
User=$USER
ExecStart=/usr/bin/python3 -m http.server $PORT --directory $SITE
Restart=always

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now morning-report-web.service
sudo systemctl restart morning-report-web.service

echo "5/5 Building the first edition now (a few minutes on a Pi 3)..."
"$REPO/pi/build.sh" 2>&1 | tail -3

IP=$(hostname -I | awk '{print $1}')
echo
echo "Done. The X4 can now get its paper from:  http://$IP:$PORT/paper"
echo "Test from a phone or laptop on your Wi-Fi: http://$IP:$PORT/paper/preview.png"
