#!/bin/sh
# Builds EquivGate Pilot: River Pilot's own window with EquivGate's check result on each thread.
#
#   RIVER_PILOT_SRC=/path/to/river-pilot ./build-app.sh           # an unsigned app for this computer, into ./dist
#   RIVER_PILOT_SRC=/path/to/river-pilot ./build-app.sh check     # only type-check, lint and test the window
#   OUT=/some/folder RIVER_PILOT_SRC=... ./build-app.sh           # put the app there: ./dist may be running right now
#
# Needs what build.sh needs, and Node with npx. The first run downloads the window's npm packages and the desktop's
# Rust crates, both as River Pilot's lock files pin them. desktop.patch and the files of desktop/ are put on the
# checkout for the build and taken off again; build.sh's two changes stay (see NOTICE).
#
# On a Mac it makes "EquivGate Pilot.app". On Linux, and so in WSL on Windows, it makes the folder equivgate-pilot-linux
# with the program equivgate-pilot in it, and needs the packages named below (guide/wsl.md has every step).
#
# The app has the development identity: its data, settings and sign-ins are under equivgate-pilot-dev, apart from an
# installed River Pilot, and it installs no login service. It carries no Linux daemons, so it cannot set up remote hosts.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${RIVER_PILOT_SRC:?set RIVER_PILOT_SRC to a River Pilot checkout}
export PATH="$HOME/.cargo/bin:$PATH"

SYSTEM=$(uname -s)
case "$SYSTEM" in
Darwin) ;;
Linux)
    # Said now, not after the minutes that the Rust crates take.
    missing=
    for tool in cc file git node npx perl pkg-config rsync rustup; do
        command -v "$tool" >/dev/null || missing="$missing $tool"
    done
    if command -v pkg-config >/dev/null; then
        for library in webkit2gtk-4.1 ayatana-appindicator3-0.1 librsvg-2.0 openssl; do
            pkg-config --exists "$library" || missing="$missing $library"
        done
    fi
    if [ -n "$missing" ]; then
        echo "Missing:$missing" >&2
        echo "On Ubuntu 22.04 or newer: sudo apt install build-essential file git perl pkg-config rsync" \
            "libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev" >&2
        echo "Node.js and rustup have installers of their own: see guide/wsl.md" >&2
        exit 1
    fi
    # One of River Pilot's crates takes about 5 GB to compile. Several at once fill the memory, and the system then
    # stops programs or hardly moves: one job for every 6 GB.
    if [ -z "${CARGO_BUILD_JOBS:-}" ]; then
        CARGO_BUILD_JOBS=$(awk -v cores="$(nproc)" '/^MemTotal/ { n = int($2 / 6000000); print (n < 1 ? 1 : (n > cores ? cores : n)) }' /proc/meminfo)
        export CARGO_BUILD_JOBS
        echo "Compiling with $CARGO_BUILD_JOBS at a time; set CARGO_BUILD_JOBS to change it"
    fi
    ;;
*) echo "EquivGate Pilot can be built on a Mac or on Linux, not on $SYSTEM. On Windows, use WSL: see guide/wsl.md" >&2; exit 1 ;;
esac

# Copies the module into the checkout and proves it before anything else is built.
"$HERE/build.sh" test

WINDOW="$SRC/apps/desktop"
OURS="$WINDOW/src/equivgate"
OUR_TEST="$WINDOW/tests/equivgate-check-panel.test.tsx"
take_off() {
    if git -C "$SRC" apply -R --check "$HERE/desktop.patch" 2>/dev/null; then git -C "$SRC" apply -R "$HERE/desktop.patch"; fi
    rm -rf "$OURS" "$OUR_TEST"
}
take_off # what a build left that was killed
trap take_off EXIT
# Ubuntu's sh does not run the line above when a signal ends the script, such as Ctrl-C.
trap 'exit 130' INT
trap 'exit 143' HUP TERM
git -C "$SRC" apply "$HERE/desktop.patch" || {
    echo "$SRC has other changes in apps/desktop. To drop them: git -C \"$SRC\" checkout -- apps/desktop" >&2
    exit 1
}
mkdir -p "$OURS"
cp "$HERE"/desktop/*.ts "$HERE"/desktop/*.tsx "$HERE"/desktop/*.css "$OURS/"
mv "$OURS/CheckPanel.test.tsx" "$OUR_TEST"

cd "$WINDOW"
PNPM="npx --yes $(node -p 'require("./package.json").packageManager')"
$PNPM install --frozen-lockfile
export RIVER_PILOT_FRONTEND_EXTENSION="$OURS/extension.ts"
if [ "${1:-build}" = check ]; then
    $PNPM exec tsc --noEmit & types=$!
    $PNPM exec eslint src/App.tsx src/RecordPane.tsx src/ThreadLabel.tsx src/extensions.ts src/extensionsDefault.ts \
        src/workspace.ts src/equivgate "$OUR_TEST" --max-warnings 0 & style=$!
    $PNPM exec vitest run "$OUR_TEST" & tests=$!
    failed=0
    for job in $types $style $tests; do wait "$job" || failed=1; done
    exit $failed
fi
$PNPM run build
ICONS=../../../crates/equivgate-pilot/desktop/icons
if [ "$SYSTEM" = Darwin ]; then BUNDLE="--bundles app"; else BUNDLE=--no-bundle; fi
# shellcheck disable=SC2086  # one or two words
$PNPM exec tauri build $BUNDLE --config "{
  \"productName\": \"EquivGate Pilot\", \"mainBinaryName\": \"equivgate-pilot\", \"identifier\": \"dev.equivgate.pilot.dev\",
  \"bundle\": {\"icon\": [\"$ICONS/icon.png\", \"$ICONS/icon.icns\"], \"publisher\": \"EquivGate\"}
}"

# The licences go beside the program, in the folder given.
licences() {
    cp "$SRC/LICENSE" "$SRC/NOTICE" "$1/"
    cp -R "$SRC/LICENSES" "$1/"
    [ ! -f "$SRC/THIRD-PARTY-NOTICES.txt" ] || cp "$SRC/THIRD-PARTY-NOTICES.txt" "$1/"
    cp "$HERE/NOTICE" "$1/NOTICE.equivgate"
}
OUT=${OUT:-$HERE/dist}
mkdir -p "$OUT"
if [ "$SYSTEM" = Darwin ]; then
    APP="EquivGate Pilot.app"
    licences "$SRC/target/release/bundle/macos/$APP/Contents/Resources"
    rm -rf "$OUT/$APP"
    ditto "$SRC/target/release/bundle/macos/$APP" "$OUT/$APP"
else
    APP=equivgate-pilot-linux
    rm -rf "$OUT/$APP"
    mkdir "$OUT/$APP"
    cp "$SRC/target/release/equivgate-pilot" "$HERE/desktop/icons/icon.png" "$OUT/$APP/"
    licences "$OUT/$APP"
    # Starts the program without a window: a library that is missing shows here.
    "$OUT/$APP/equivgate-pilot" --river-pilot-launch-check
fi
echo "built $OUT/$APP"
