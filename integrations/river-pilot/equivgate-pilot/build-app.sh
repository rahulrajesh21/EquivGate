#!/bin/sh
# Builds EquivGate Pilot.app: River Pilot's own window with EquivGate's check result on each thread.
#
#   RIVER_PILOT_SRC=/path/to/river-pilot ./build-app.sh           # an unsigned app for this Mac, into ./dist
#   RIVER_PILOT_SRC=/path/to/river-pilot ./build-app.sh check     # only type-check and lint the window
#   OUT=/some/folder RIVER_PILOT_SRC=... ./build-app.sh           # put the app there: ./dist may be running right now
#
# Needs what build.sh needs, and Node with npx. The first run downloads the window's npm packages and the desktop's
# Rust crates, both as River Pilot's lock files pin them. desktop.patch is put on the checkout for the build and
# taken off again; it is the only change to River Pilot's files besides the workspace member (see NOTICE).
#
# The app has the development identity: its data, settings and sign-ins are under equivgate-pilot-dev, apart from an
# installed River Pilot, and it installs no login service. It carries no Linux daemons, so it cannot set up remote hosts.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${RIVER_PILOT_SRC:?set RIVER_PILOT_SRC to a River Pilot checkout}
export PATH="$HOME/.cargo/bin:$PATH"

# Copies the module into the checkout and proves it before anything else is built.
"$HERE/build.sh" test

git -C "$SRC" apply "$HERE/desktop.patch"
trap 'git -C "$SRC" apply -R "$HERE/desktop.patch"' EXIT

cd "$SRC/apps/desktop"
PNPM="npx --yes $(node -p 'require("./package.json").packageManager')"
$PNPM install --frozen-lockfile
export RIVER_PILOT_FRONTEND_EXTENSION="$SRC/crates/equivgate-pilot/desktop/extension.ts"
if [ "${1:-build}" = check ]; then
    $PNPM exec tsc --noEmit
    $PNPM exec eslint src/App.tsx src/ThreadLabel.tsx src/extensions.ts --max-warnings 0
    exit
fi
$PNPM run build
ICONS=../../../crates/equivgate-pilot/desktop/icons
$PNPM exec tauri build --bundles app --config "{
  \"productName\": \"EquivGate Pilot\", \"mainBinaryName\": \"equivgate-pilot\", \"identifier\": \"dev.equivgate.pilot.dev\",
  \"bundle\": {\"icon\": [\"$ICONS/icon.png\", \"$ICONS/icon.icns\"], \"publisher\": \"EquivGate\"}
}"
APP="EquivGate Pilot.app"
RESOURCES="$SRC/target/release/bundle/macos/$APP/Contents/Resources"
cp "$SRC/LICENSE" "$SRC/NOTICE" "$RESOURCES/"
cp -R "$SRC/LICENSES" "$RESOURCES/"
[ -f "$SRC/THIRD-PARTY-NOTICES.txt" ] && cp "$SRC/THIRD-PARTY-NOTICES.txt" "$RESOURCES/"
cp "$HERE/NOTICE" "$RESOURCES/NOTICE.equivgate"
OUT=${OUT:-$HERE/dist}
mkdir -p "$OUT"
rm -rf "$OUT/$APP"
ditto "$SRC/target/release/bundle/macos/$APP" "$OUT/$APP"
echo "built $OUT/$APP"
