#!/usr/bin/env bash
# Runs ON the bot's server (Ubuntu 24.04 on AWS or Oracle). From the PC, deploy/server.ps1 calls it for you.
#
#   bash deploy/server_setup.sh install   once: packages, swap, Python env, tests, ngrok, services (not started)
#   bash deploy/server_setup.sh start     after .env, knowledge/Pages and data/bot.sqlite3 are on the server
#   bash deploy/server_setup.sh status    services, health, public address, memory, last backup
#   bash deploy/server_setup.sh update    after you push code: pull, install, test, restart
#   bash deploy/server_setup.sh backup    a safe copy of the database now (cron runs it every night)
#   bash deploy/server_setup.sh stop      stop both services and keep them off after a reboot (back to the PC)
#
# See docs/HOSTING.md, option C.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$REPO/.venv/bin/python"
DB="$REPO/data/bot.sqlite3"
BACKUPS="$HOME/backups"
PORT=8000
SYSTEMCTL="${SYSTEMCTL:-sudo systemctl}"  # the tests replace systemctl; nothing else should

say() { printf '\n== %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

health_json() { curl -fsS --max-time 5 "http://127.0.0.1:$PORT/health" 2>/dev/null; }

wait_health() {
  local _
  for _ in $(seq 1 30); do health_json >/dev/null && return 0; sleep 1; done
  return 1
}

tunnel_url() {  # the https address ngrok gives this machine, empty if ngrok is not online
  curl -fsS --max-time 3 http://127.0.0.1:4040/api/tunnels 2>/dev/null | python3 -c '
import json, sys
tunnels = json.load(sys.stdin).get("tunnels", [])
print(next((t["public_url"] for t in tunnels if t.get("public_url", "").startswith("https")), ""))' 2>/dev/null || true
}

wait_tunnel() {
  local _ url
  for _ in $(seq 1 30); do
    url="$(tunnel_url)"
    if [ -n "$url" ]; then echo "$url"; return 0; fi
    sleep 1
  done
  return 1
}

print_health() {  # one line per fact from /health ($1 = the JSON)
  python3 - "$1" <<'PYEOF'
import json, sys
h = json.loads(sys.argv[1])
print("  live mode:    ", h.get("live"), "" if h.get("live") else "(false = dry run, sends nothing)")
print("  paused:       ", h.get("paused"))
print("  instagram:    ", h.get("instagram"))
ai = h.get("ai_today") or {}
print("  AI today:     ", ", ".join(f"{name} {u.get('used')}/{u.get('limit')}" for name, u in ai.items()) or "-")
c = h.get("catch_up")
if isinstance(c, dict) and c:
    print("  catch-up:      last run", c.get("at", "?"), f"(skipped: {c['skipped']})" if c.get("skipped") else "")
    for ch, s in (c.get("channels") or {}).items():
        line = f"{s.get('chats_checked', 0)} chats checked, {s.get('answered', 0)} answered"
        print(f"    {ch}: {line}" + (f", ERROR {s['error']}" if s.get("error") else ""))
else:
    print("  catch-up:     ", c or "not run yet")
missing = [k for k, v in (h.get("meta_filled") or {}).items() if not v]
if missing:
    print("  NOT FILLED in .env:", ", ".join(missing))
PYEOF
}

memory_line() {  # Oracle reclaims an Arm machine whose memory use stays under 20% for a week (with low CPU and network)
  local oracle=0
  grep -qs 'OracleCloud' /sys/class/dmi/id/chassis_asset_tag && oracle=1
  awk -v oracle="$oracle" '/^MemTotal:/ {t=$2} /^MemAvailable:/ {a=$2} END {
    used = (t - a) / t * 100
    note = (oracle == 1 && used < 25) ? "  <- near the 20% idle line Oracle reclaims at: use a 1 GB machine" : ""
    printf "  memory used:   %.0f%% of %.0f MB%s\n", used, t / 1024, note
  }' /proc/meminfo
}

enable_now() {  # systemctl enable --now, quiet unless it fails
  local out
  if ! out="$($SYSTEMCTL enable --now "$1" 2>&1)"; then
    echo "$out"
    die "could not start $1"
  fi
}

run_tests() {
  local log
  log="$(mktemp)"
  if ! (cd "$REPO" && "$PY" -m pytest -q -p no:cacheprovider >"$log" 2>&1); then
    tail -25 "$log"
    die "tests failed: nothing was restarted. Fix the code on the PC, push, and run update again"
  fi
  tail -1 "$log"
  rm -f "$log"
}

install_cmd() {
  [ "$(id -u)" -ne 0 ] || die "run this as the normal user (ubuntu), not as root"

  say "System packages"
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-pip git sqlite3 curl >/dev/null
  sudo timedatectl set-timezone Africa/Cairo 2>/dev/null || true  # logs and the nightly backup in Cairo time

  say "Swap (a 1 GB machine needs headroom for apt and pip)"
  if [ -z "$(swapon --show --noheadings 2>/dev/null)" ]; then
    sudo fallocate -l 1G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=1024 status=none
    sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    echo "  1 GB swap file added"
  else
    echo "  swap already on"
  fi
  # Swap only under real pressure, so the bot's memory stays in RAM (on Oracle, that is what its idle check sees).
  echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-parla.conf >/dev/null
  sudo sysctl -q -p /etc/sysctl.d/99-parla.conf || true

  say "Python environment"
  [ -x "$PY" ] || python3 -m venv "$REPO/.venv"
  "$PY" -m pip install -q --upgrade pip
  "$PY" -m pip install -q -r "$REPO/requirements-dev.txt"
  mkdir -p "$REPO/data"

  say "Tests"
  run_tests

  say "ngrok"
  if ! command -v ngrok >/dev/null 2>&1; then
    curl -sSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null
    echo "deb https://ngrok-agent.s3.amazonaws.com buster main" | sudo tee /etc/apt/sources.list.d/ngrok.list >/dev/null
    sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ngrok >/dev/null
  fi
  if grep -qs 'authtoken:' "$HOME/.config/ngrok/ngrok.yml"; then
    echo "  ngrok token already set"
  else
    local token="${NGROK_AUTHTOKEN:-}"
    if [ -z "$token" ]; then
      [ -t 0 ] || die "ngrok needs your token: run install again from an interactive ssh session"
      echo "  Copy your token from https://dashboard.ngrok.com/get-started/your-authtoken (same account as the PC)."
      read -rsp "  Paste the ngrok authtoken here and press Enter (it stays hidden): " token
      echo
    fi
    [ -n "$token" ] || die "no ngrok token given"
    ngrok config add-authtoken "$token" >/dev/null
    echo "  ngrok token saved"
  fi

  say "Services (installed, NOT started: the PC still runs the bot)"
  local ngrok_bin
  ngrok_bin="$(command -v ngrok)"
  sudo tee /etc/systemd/system/parla-bot.service >/dev/null <<EOF
[Unit]
Description=Parla sales bot
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$REPO
ExecStart=$REPO/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  sudo tee /etc/systemd/system/ngrok.service >/dev/null <<EOF
[Unit]
Description=ngrok tunnel to the Parla bot (same dev domain as the PC, so Meta's callback URL stays the same)
After=network-online.target parla-bot.service
Wants=network-online.target

[Service]
User=$USER
ExecStart=$ngrok_bin http $PORT --log stdout --log-level warn
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
  $SYSTEMCTL daemon-reload

  say "Nightly database backup (04:17 Cairo time, one file per weekday in ~/backups)"
  local line="17 4 * * * bash $REPO/deploy/server_setup.sh backup >/dev/null 2>&1"
  { { crontab -l 2>/dev/null || true; } | { grep -v 'server_setup.sh backup' || true; }; echo "$line"; } | crontab -
  echo "  cron entry set"

  if [ -f "$HOME/.ssh/github" ]; then
    git -C "$REPO" config core.sshCommand "ssh -i $HOME/.ssh/github -o IdentitiesOnly=yes"
  fi

  say "Install done"
  echo "  Next, from the PC: powershell -ExecutionPolicy Bypass -File deploy\\server.ps1 move"
}

start_cmd() {
  cd "$REPO"
  [ -x "$PY" ] || die "run install first"
  [ -f .env ] || die ".env is missing: copy it from the PC (server.ps1 move does this)"
  grep -Eiq '^[[:space:]]*LIVE_MODE[[:space:]]*=[[:space:]]*(1|true|yes|on)' .env \
    || warn "LIVE_MODE is not true in .env: the bot runs as a dry run and sends nothing"
  [ -f "$DB" ] || warn "data/bot.sqlite3 is missing: the bot starts without the chat history"

  say "Starting the bot"
  enable_now parla-bot
  if ! wait_health; then
    sudo journalctl -u parla-bot -n 40 --no-pager 2>/dev/null || true
    die "the bot did not answer on port $PORT (see the log above)"
  fi
  echo "  bot is up"

  say "Starting ngrok"
  enable_now ngrok
  local url
  if ! url="$(wait_tunnel)"; then
    sudo journalctl -u ngrok -n 30 --no-pager 2>/dev/null || true
    die "ngrok did not come online. If the log says the endpoint is already online, ngrok is still running on the PC"
  fi
  echo "  public address: $url"
  echo "  Meta's callback URL should be: $url/webhook"
  if curl -fsS --max-time 10 -H 'ngrok-skip-browser-warning: 1' "$url/health" >/dev/null 2>&1; then
    echo "  $url/health answers from the internet: OK"
  else
    warn "$url/health did not answer from the internet yet; run status in a minute"
  fi
  status_cmd
}

status_cmd() {
  say "Status ($(date '+%a %d %b %H:%M'), up $(uptime -p 2>/dev/null | sed 's/^up //'))"
  local s st
  for s in parla-bot ngrok; do
    st="$(systemctl is-active "$s" 2>/dev/null || true)"
    printf '  %-13s %s\n' "$s:" "${st:-unknown}"
  done
  local h
  if h="$(health_json)"; then
    print_health "$h"
  else
    echo "  /health:       no answer on port $PORT"
  fi
  local url
  url="$(tunnel_url)"
  echo "  public URL:    ${url:-(ngrok not online)}"
  memory_line
  df -h / | awk 'NR == 2 {print "  disk used:     " $5 " of " $2}'
  local last
  last="$(ls -t "$BACKUPS"/bot-*.sqlite3 2>/dev/null | head -1 || true)"
  if [ -n "$last" ]; then
    echo "  last backup:   $last ($(date -r "$last" '+%a %d %b %H:%M'))"
  else
    echo "  last backup:   none yet"
  fi
}

update_cmd() {
  cd "$REPO"
  [ -x "$PY" ] || die "run install first"
  say "Pulling the code from GitHub"
  local before
  before="$(git rev-parse --short HEAD)"
  git pull --ff-only || die "git pull failed. See: git -C $REPO status"
  "$PY" -m pip install -q -r requirements-dev.txt
  say "Tests"
  run_tests
  say "Restarting the bot"
  $SYSTEMCTL restart parla-bot
  wait_health || { sudo journalctl -u parla-bot -n 40 --no-pager 2>/dev/null || true; die "the bot did not come back"; }
  echo "  $before -> $(git log -1 --format='%h %s')"
}

backup_cmd() {  # sqlite's own backup: a consistent copy even while the bot is writing
  local out="${1:-$BACKUPS/bot-$(date +%a).sqlite3}"
  [ -f "$DB" ] || die "no database at $DB"
  mkdir -p "$(dirname "$out")"
  python3 - "$DB" "$out" <<'PYEOF'
import sqlite3, sys
src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PYEOF
  echo "  backup: $out ($(du -h "$out" | cut -f1))"
}

stop_cmd() {
  $SYSTEMCTL disable --now ngrok >/dev/null 2>&1 || true
  $SYSTEMCTL disable --now parla-bot >/dev/null 2>&1 || true
  echo "  parla-bot and ngrok stopped; they stay off after a reboot until start is run again"
}

case "${1:-}" in
  install) install_cmd ;;
  start) start_cmd ;;
  status) status_cmd ;;
  update) update_cmd ;;
  backup) backup_cmd "${2:-}" ;;
  stop) stop_cmd ;;
  *) sed -n '2,10p' "$0"; exit 2 ;;
esac
