#!/bin/sh
# Builds EquivGate Pilot: River Pilot's daemon with the EquivGate module compiled in.
#
#   RIVER_PILOT_SRC=/path/to/river-pilot ./build.sh        # release build into ./dist
#   RIVER_PILOT_SRC=/path/to/river-pilot ./build.sh test   # the module's tests
#
# RIVER_PILOT_SRC is a git checkout of https://github.com/riverai-org/river-pilot at PINNED (the commit this module
# was built and tested against; another commit may change the extension API). Needs rustup; the checkout's
# rust-toolchain.toml picks the compiler. The module is copied in as crates/equivgate-pilot, a workspace member. Two
# River Pilot files are changed, and stay so in the checkout: the member list in Cargo.toml, and core.patch, without which
# the mapper's agent would keep River Pilot's own tools for reading files.
set -eu
PINNED=0ddf0a45cf84bc33a65c93eb3af2b9c015d90662
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${RIVER_PILOT_SRC:?set RIVER_PILOT_SRC to a River Pilot checkout}
export PATH="$HOME/.cargo/bin:$PATH"

AT=$(git -C "$SRC" rev-parse HEAD)
[ "$AT" = "$PINNED" ] || echo "warning: $SRC is at $AT, this module was tested at $PINNED" >&2

mkdir -p "$SRC/crates/equivgate-pilot"
rsync -a --delete --exclude dist --exclude target "$HERE/" "$SRC/crates/equivgate-pilot/"
grep -q '"crates/equivgate-pilot"' "$SRC/Cargo.toml" ||
    perl -0pi -e 's/(\nmembers = \[\n)/$1    "crates\/equivgate-pilot",\n/' "$SRC/Cargo.toml"

git -C "$SRC" apply --reverse --check "$HERE/core.patch" 2>/dev/null || git -C "$SRC" apply "$HERE/core.patch"

cd "$SRC"
if [ "${1:-build}" = test ]; then
    exec cargo test -p equivgate-pilot --lib
fi
cargo build -p equivgate-pilot --release
mkdir -p "$HERE/dist"
# A new file, not one copied over the old: macOS kills a binary rewritten in place after it has run.
rm -f "$HERE/dist/equivgate-pilot-daemon"
cp target/release/equivgate-pilot-daemon "$HERE/dist/"
cp -R LICENSE NOTICE LICENSES "$HERE/dist/"
[ -f THIRD-PARTY-NOTICES.txt ] && cp THIRD-PARTY-NOTICES.txt "$HERE/dist/"
cp "$HERE/NOTICE" "$HERE/dist/NOTICE.equivgate"
echo "built $HERE/dist/equivgate-pilot-daemon"
