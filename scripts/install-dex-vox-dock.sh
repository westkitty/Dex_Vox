#!/bin/bash
set -euo pipefail
[[ "$(uname -s)" == Darwin ]] || { echo "This installs a macOS app." >&2; exit 1; }
root="$(cd "$(dirname "$0")/.." && pwd -P)"
app="$HOME/Applications/Dex Vox.app"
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
    [[ ! -L "$app" && "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$app/Contents/Info.plist" 2>/dev/null || true)" == 'com.dexvox.dock-wrapper' ]] ||
        { echo "Another app already occupies $app; nothing changed." >&2; exit 1; }
fi
if (( dock )); then
    du="$(command -v dockutil || true)"
    [[ -n "$du" ]] || { echo "dockutil is required for --dock." >&2; exit 1; }
fi
umask 022
mkdir -p "$HOME/Applications"
stage="$(mktemp -d "$HOME/Applications/.dex-vox-stage.XXXXXX")"
original="$stage/previous.app"
cleanup() {
    if [[ -d "$original" && ! -e "$app" ]]; then mv "$original" "$app"; fi
    /bin/rm -rf "$stage"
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
if (( dock )); then
    if ! "$du" --list | awk -F "\t" -v path="$app" '$3 == "persistentApps" && ($2 == path || $5 == "com.dexvox.dock-wrapper") {found=1} END {exit !found}'; then
        "$du" --add "$app"
    fi
fi
printf 'Installed %s\n' "$app"
