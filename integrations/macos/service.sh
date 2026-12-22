#!/bin/sh
# Keeps the EquivGate server (http://127.0.0.1:7777) running on this Mac, from login on and after a crash.
#
#   sh integrations/macos/service.sh install     start it now and at every login
#   sh integrations/macos/service.sh restart     after changing EquivGate's Python code or .env
#   sh integrations/macos/service.sh status
#   sh integrations/macos/service.sh uninstall   stop it and remove the login item
#
# It runs as you, not as root. Its output is in ~/Library/Logs/EquivGate.log.
set -eu

LABEL=dev.equivgate.server
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
JOB="gui/$(id -u)/$LABEL"

loaded() { launchctl print "$JOB" >/dev/null 2>&1; }

# launchctl returns before the old server has gone, and a new one cannot start until it has.
unload() {
    loaded || return 0
    launchctl bootout "$JOB" || true
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do loaded || return 0; sleep 0.5; done
    echo "The old server did not stop" >&2
    return 1
}

case "${1:-}" in
install)
    [ -x "$ROOT/.venv/bin/python" ] || { echo "$ROOT/.venv is missing: see README.md" >&2; exit 1; }
    unload
    if /usr/sbin/lsof -nP -iTCP:7777 -sTCP:LISTEN >/dev/null; then
        echo "Another program already uses port 7777. Stop it first." >&2
        exit 1
    fi
    mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
    rm -f "$PLIST"
    plutil -create xml1 "$PLIST"
    plutil -insert Label -string "$LABEL" "$PLIST"
    plutil -insert ProgramArguments -json '[]' "$PLIST"
    plutil -insert ProgramArguments.0 -string "$ROOT/.venv/bin/python" "$PLIST"
    plutil -insert ProgramArguments.1 -string "app.py" "$PLIST"
    plutil -insert WorkingDirectory -string "$ROOT" "$PLIST"
    plutil -insert EnvironmentVariables -json '{}' "$PLIST"
    plutil -insert EnvironmentVariables.PATH -string "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" "$PLIST"
    NODE=${EQUIVGATE_NODE:-$(PATH="/opt/homebrew/bin:/usr/local/bin:$PATH" command -v node || true)}
    [ -z "$NODE" ] || plutil -insert EnvironmentVariables.EQUIVGATE_NODE -string "$NODE" "$PLIST"
    plutil -insert RunAtLoad -bool true "$PLIST"
    plutil -insert KeepAlive -bool true "$PLIST"
    plutil -insert StandardOutPath -string "$HOME/Library/Logs/EquivGate.log" "$PLIST"
    plutil -insert StandardErrorPath -string "$HOME/Library/Logs/EquivGate.log" "$PLIST"
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    echo "Installed. EquivGate starts now and at every login."
    ;;
restart) launchctl kickstart -k "$JOB" ;;
status)
    if loaded; then echo "login item: on"; else echo "login item: off"; fi
    if /usr/bin/curl -fs -m 5 http://127.0.0.1:7777/health; then echo; else echo "server: not answering"; exit 1; fi
    ;;
uninstall) unload; rm -f "$PLIST"; echo "Removed. EquivGate no longer starts by itself." ;;
*) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
