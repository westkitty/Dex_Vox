#!/bin/bash
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
resources="$(cd "$(dirname "$0")/../Resources" && pwd -P)"
bridge="$(cat "$resources/ssh-host")"
port="$(cat "$resources/port")"
url="http://127.0.0.1:$port/"
brave="/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
if [[ ! -x "$brave" ]]; then
    brave="$HOME/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
fi
alert() {
    if [[ "${1:-}" && "${DEX_VOX_CHECK_ONLY:-0}" == 1 ]]; then printf '%s\n' "$1" >&2; return; fi
    /usr/bin/osascript - "$1" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
    display alert "Dex Vox couldn’t open" message (item 1 of argv) buttons {"OK"} default button 1 as warning
end run
APPLESCRIPT
}
expected="$(cat "$resources/server-build")"
[[ "$expected" =~ ^[a-f0-9]{40}$ ]] || { alert "The Dex Vox wrapper has no valid release identity. Reinstall it from the intended release."; exit 1; }
ready() {
    local result
    result="$(curl --noproxy '*' -fsS --max-time 3 --max-filesize 8192 "${url}api/health")" || return 1
    printf '%s' "$result" | /usr/bin/python3 -c '
import json,sys
try:
    d=json.load(sys.stdin)
    ok=d.get("app")=="Dex Vox" and type(d.get("protocol")) is int and d["protocol"]==1 and d.get("build")==sys.argv[1] and d.get("synthetic") is False
except (ValueError, AttributeError):
    ok=False
raise SystemExit(0 if ok else 2)
' "$expected"
}
check() {
    local code=0
    ready 2>/dev/null || code=$?
    if [[ "$code" == 2 ]]; then alert "The Dex Vox server and Dock app builds don’t match. Update them to the same release."; exit 2; fi
    return "$code"
}
check_only=0
if [[ "${1:-}" == --check ]]; then export DEX_VOX_CHECK_ONLY=1; check_only=1; fi
if [[ ! -x "$brave" ]]; then alert "Brave Browser is not installed."; exit 1; fi
if ! check; then
    if [[ -z "$bridge" ]]; then
        alert "The local Dex Vox service is not running. Start it, then click Dex Vox again."
        exit 1
    fi
    # Use only the user's existing trusted, noninteractive SSH configuration.
    if ! /usr/bin/ssh -fNT -o BatchMode=yes -o ConnectTimeout=4 \
        -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
        -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
        -L "127.0.0.1:$port:127.0.0.1:$port" "$bridge" 2>/dev/null; then
        if ! check; then
            alert "Couldn’t reach Dex Vox through the saved SSH connection. Check that the host is online and port $port is available."
            exit 1
        fi
    fi
    if ! check; then
        alert "The host answered, but the Dex Vox service is not responding there."
        exit 1
    fi
fi
if (( check_only )); then printf '%s\n' "Verified Dex Vox $expected at $url"; exit; fi
# Use the existing Brave profile and its mic permissions, but open a dedicated app-style window.
# A caller's browser stays open, and the wrapper never activates the microphone.
nohup "$brave" "--app=$url" </dev/null >/dev/null 2>&1 &
