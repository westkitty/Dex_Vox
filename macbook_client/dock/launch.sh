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
ready() {
    local result
    result="$(curl --noproxy '*' -fsS --max-time 3 "${url}api/cast")" || return 1
    [[ "$result" == *'"cast":'* && "$result" == *'"live_enabled":'* && "$result" == *'"live_requirements":'* ]]
}
if [[ ! -x "$brave" ]]; then alert "Brave Browser is not installed."; exit 1; fi
if ! ready 2>/dev/null; then
    if [[ -z "$bridge" ]]; then
        alert "The local Dex Vox service is not running. Start it, then click Dex Vox again."
        exit 1
    fi
    # Refuse new host keys and interactive logins; use the user's existing trusted SSH connection.
    if ! /usr/bin/ssh -fNT -o BatchMode=yes -o ConnectTimeout=4 \
        -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
        -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
        -L "127.0.0.1:$port:127.0.0.1:$port" "$bridge" 2>/dev/null; then
        # A second Dock click may race the first one's tunnel bind; allow that existing service.
        if ! ready 2>/dev/null; then
            alert "Couldn’t reach Dex Vox through the saved SSH connection. Check that the host is online and port $port is available."
            exit 1
        fi
    fi
    if ! ready 2>/dev/null; then
        alert "The host answered, but the Dex Vox service is not responding there."
        exit 1
    fi
fi
if [[ "${1:-}" == --check ]]; then printf '%s\n' "Verified Dex Vox at $url"; exit; fi
# Use the existing Brave profile and its mic permissions, but open a dedicated app-style window.
# A caller's browser stays open, and the wrapper never activates the microphone.
nohup "$brave" "--app=$url" </dev/null >/dev/null 2>&1 &
