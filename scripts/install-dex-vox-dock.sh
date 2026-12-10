#!/bin/bash
set -euo pipefail
[[ "$(uname -s)" == Darwin ]] || { echo "This installs a macOS app." >&2; exit 1; }
root="$(cd "$(dirname "$0")/.." && pwd -P)"
app="$HOME/Applications/Dex Vox.app"
bundle=com.dexvox.dock-wrapper
release="$(git -C "$root" rev-parse --verify HEAD)"
[[ "$release" =~ ^[a-f0-9]{40}$ ]] || { echo "Cannot identify the intended Dex Vox release." >&2; exit 1; }
git -C "$root" diff --quiet HEAD -- scripts/install-dex-vox-dock.sh macbook_client/dock ||
    { echo "Launcher source differs from the intended release." >&2; exit 1; }
dock=0
host=""
port=4298
while [[ $# -gt 0 ]]; do
    case "$1" in
        --ssh-host) host="${2:?Missing SSH host}"; shift 2;;
        --port) port="${2:?Missing port}"; shift 2;;
        --dock) dock=1; shift;;
        *) echo "Usage: $0 [--ssh-host ALIAS] [--port PORT] [--dock]" >&2; exit 2;;
    esac
done
[[ -z "$host" || "$host" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]] || { echo "Use an SSH config alias." >&2; exit 2; }
if [[ ! "$port" =~ ^[1-9][0-9]{0,4}$ ]] || (( port > 65535 )); then
    echo "Invalid port." >&2; exit 2
fi
if [[ -e "$app" || -L "$app" ]]; then
    [[ ! -L "$app" && "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$app/Contents/Info.plist" 2>/dev/null || true)" == "$bundle" ]] ||
        { echo "Another app already occupies $app; nothing changed." >&2; exit 1; }
fi
# Identify the exact path; dockutil normally prints percent-encoded file URLs.
dock_state() {
    local listing
    listing="$("$du" --list)" || return 1
    printf '%s\n' "$listing" | /usr/bin/python3 -c '
import os
import sys
from urllib.parse import unquote, urlsplit

app, bundle = sys.argv[1:]
entries = []
for line in sys.stdin:
    fields = line.rstrip("\r\n").split("\t")
    if len(fields) < 3 or fields[2] != "persistentApps":
        continue
    path = fields[1]
    identity = fields[4] if len(fields) > 4 else ""
    if path.startswith("file:"):
        uri = urlsplit(path)
        path = unquote(uri.path) if uri.netloc in ("", "localhost") and not (uri.query or uri.fragment) else ""
    exact = path.startswith("/") and os.path.normpath(path) == os.path.normpath(app)
    if exact or identity == bundle:
        if exact and identity in ("", bundle):
            entries.append("exact")
        elif not exact and identity == bundle:
            entries.append("stale")
        else:
            entries.append("ambiguous")
print(entries[0] if len(entries) == 1 else ("ambiguous" if entries else "missing"))
' "$app" "$bundle"
}
if (( dock )); then
    du="$(command -v dockutil || true)"
    [[ -n "$du" ]] || { echo "dockutil is required for --dock." >&2; exit 1; }
    before_dock="$(dock_state)" || { echo "Cannot read the Dex Vox Dock entry; nothing changed." >&2; exit 1; }
    [[ "$before_dock" != ambiguous ]] ||
        { echo "The Dex Vox Dock entries are ambiguous; nothing changed." >&2; exit 1; }
fi
umask 022
mkdir -p "$HOME/Applications"
stage="$(mktemp -d "$HOME/Applications/.dex-vox-stage.XXXXXX")"
original="$stage/previous.app"
replacement=0
committed=0
cleanup() {
    local status=$?
    if (( ! committed )); then
        if (( replacement )) && ! mv "$app" "$stage/rejected.app"; then
            echo "Could not roll back Dex Vox; staging and any previous bundle are kept at $stage." >&2
            return "$status"
        fi
        if [[ -d "$original" ]] &&
            { [[ -e "$app" || -L "$app" ]] || ! mv "$original" "$app"; }; then
            echo "Could not restore the previous Dex Vox bundle; it is kept at $original." >&2
            return "$status"
        fi
    fi
    /bin/rm -rf "$stage"
    return "$status"
}
trap cleanup EXIT
build="$stage/Dex Vox.app"
mkdir -p "$build/Contents/MacOS" "$build/Contents/Resources" "$stage/Icon.iconset"
res="$build/Contents/Resources"
install -m 755 "$root/macbook_client/dock/launch.sh" "$build/Contents/MacOS/DexVox"
printf '%s\n' "$host" > "$res/ssh-host"
printf '%s\n' "$port" > "$res/port"
printf '%s\n' "$release" > "$res/server-build"
cat > "$build/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>com.dexvox.dock-wrapper</string>
<key>CFBundleName</key><string>Dex Vox</string>
<key>CFBundleDisplayName</key><string>Dex Vox</string>
<key>CFBundleExecutable</key><string>DexVox</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleIconFile</key><string>DexVox.icns</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
</dict></plist>
PLIST
/usr/bin/python3 "$root/macbook_client/dock/icon.py" "$stage/master.png"
for n in 16 32 128 256 512; do
    sips -z "$n" "$n" "$stage/master.png" --out "$stage/Icon.iconset/icon_${n}x${n}.png" >/dev/null
    d=$((n*2)); sips -z "$d" "$d" "$stage/master.png" --out "$stage/Icon.iconset/icon_${n}x${n}@2x.png" >/dev/null
done
iconutil -c icns "$stage/Icon.iconset" -o "$res/DexVox.icns"
plutil -lint "$build/Contents/Info.plist" >/dev/null
"$build/Contents/MacOS/DexVox" --check
if [[ -d "$app" ]]; then mv "$app" "$original"; fi
mv "$build" "$app"
replacement=1
if (( dock )); then
    case "$before_dock" in
        missing) "$du" --add "$app" || { echo "Could not add Dex Vox to the Dock." >&2; exit 1; };;
        stale) "$du" --remove "$bundle" --add "$app" ||
            { echo "Could not replace the stale Dex Vox Dock entry." >&2; exit 1; };;
    esac
    if ! after_dock="$(dock_state)" || [[ "$after_dock" != exact ]]; then
        echo "The Dock did not confirm the installed Dex Vox path." >&2
        exit 1
    fi
fi
committed=1
printf 'Installed %s\n' "$app"
