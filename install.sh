#!/bin/bash
# Installs the solar camera on a Raspberry Pi running Raspberry Pi OS Lite (64-bit).
# Run it from the cloned repository, as your normal user:
#     bash ~/solar-monitor/pi/install.sh
# Safe to run again (for example to paste a new GitHub token).
set -e
PI_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(dirname "$PI_DIR")"
USER_NAME="$(id -un)"
TOKEN_FILE="$HOME/.solarcam_token"

echo
echo "=== Solar camera installer ==="
echo
if [ "$USER_NAME" = "root" ]; then
  echo "Please run this as your normal user, without sudo."
  exit 1
fi

echo "1/5  Installing software (can take 5-10 minutes on a Pi Zero)..."
sudo apt-get update -qq
sudo apt-get install -y -qq python3-numpy python3-pil git >/dev/null
if ! command -v rpicam-still >/dev/null; then
  sudo apt-get install -y -qq rpicam-apps-lite >/dev/null || sudo apt-get install -y -qq rpicam-apps >/dev/null
fi

echo
echo "2/5  Checking the camera..."
if rpicam-hello --list-cameras 2>&1 | grep -q "^0 :"; then
  rpicam-hello --list-cameras 2>&1 | grep "^0 :" | sed 's/^/     found: /'
else
  echo "     WARNING: no camera found. Turn the Pi off, check the ribbon cable is pushed"
  echo "     fully in at both ends (contacts facing the right way), then run this again."
fi

echo
echo "3/5  GitHub details"
URL="$(git -C "$REPO_DIR" remote get-url origin 2>/dev/null || true)"
P="${URL#*github.com}"; P="${P#[:/]}"; P="${P%/}"; P="${P%.git}"
OWNER="${P%%/*}"; REPO="${P#*/}"
[ "$OWNER" = "$P" ] && OWNER="" && REPO=""
read -rp "     GitHub user name [$OWNER]: " IN; OWNER="${IN:-$OWNER}"
read -rp "     Repository name [$REPO]: " IN; REPO="${IN:-$REPO}"
if [ -z "$OWNER" ] || [ -z "$REPO" ]; then echo "     Both are needed."; exit 1; fi

ASK=y
if [ -s "$TOKEN_FILE" ]; then
  read -rp "     A token is already saved. Replace it? [y/N]: " A
  [[ "$A" =~ ^[Yy] ]] || ASK=n
fi
if [ "$ASK" = y ]; then
  read -rsp "     Paste your GitHub token (nothing shows while pasting), then press Enter: " TOKEN; echo
  TOKEN="$(printf '%s' "$TOKEN" | tr -d '[:space:]')"
  if [ -z "$TOKEN" ]; then echo "     No token entered."; exit 1; fi
  (umask 077; printf '%s\n' "$TOKEN" > "$TOKEN_FILE")
  unset TOKEN
fi
chmod 600 "$TOKEN_FILE"

python3 - "$PI_DIR/config.json" "$OWNER" "$REPO" <<'PY'
import json, os, sys
p, owner, repo = sys.argv[1:4]
c = json.load(open(p)) if os.path.exists(p) else {}
c.update(github_owner=owner, github_repo=repo)
with open(p, 'w') as f:
    json.dump(c, f, indent=2)
PY
chmod +x "$PI_DIR/askpass.sh" "$PI_DIR/solarcam.py"

echo
echo "4/5  Testing the connection to GitHub..."
if python3 "$PI_DIR/solarcam.py" --test-push; then
  echo "     OK"
else
  echo
  echo "     The test upload failed. Usually this means the token is wrong, has expired,"
  echo "     was not given access to $OWNER/$REPO, or lacks 'Contents: Read and write'."
  echo "     Fix the token on GitHub, then run this installer again."
  exit 1
fi

echo
echo "5/5  Setting it to start automatically..."
sudo tee /etc/systemd/system/solarcam.service >/dev/null <<EOF
[Unit]
Description=Solar display camera
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$PI_DIR
ExecStart=/usr/bin/python3 $PI_DIR/solarcam.py
Restart=always
RestartSec=30
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
# restart the Pi by itself if it ever freezes
sudo mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nRuntimeWatchdogSec=60\n' | sudo tee /etc/systemd/system.conf.d/watchdog.conf >/dev/null
# Wi-Fi power saving makes the Pi Zero drop off the network; turn it off
if command -v nmcli >/dev/null; then
  nmcli -t -f NAME,TYPE connection show 2>/dev/null | awk -F: '$2 ~ /wireless/ {print $1}' | while read -r C; do
    sudo nmcli connection modify "$C" 802-11-wireless.powersave 2 2>/dev/null || true
  done
fi
sudo systemctl daemon-reload
sudo systemctl enable solarcam >/dev/null 2>&1
sudo systemctl restart solarcam

HOST="$(hostname)"
echo
echo "=== Done ==="
echo
echo "  Setup page (at home, same Wi-Fi):  http://$HOST.local:8080"
echo "  Your dashboard (anywhere):         https://$(echo "$OWNER" | tr 'A-Z' 'a-z').github.io/$REPO/"
echo
echo "  Next: open the setup page, take a photo, mark the screen and press Save."
echo "  See what it is doing:  journalctl -u solarcam -f"
echo
