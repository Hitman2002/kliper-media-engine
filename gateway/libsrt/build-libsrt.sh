#!/bin/sh
# Builds the shared libsrt from the pinned upstream commit and verifies it after the build.
# usage: build-libsrt.sh <install-prefix>
# Needs git, cmake, make, a C++ compiler, OpenSSL headers and network access to the upstream repo.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/pin.env"
prefix=${1:?install prefix required}
work=/tmp/libsrt-work  # fixed path: it is embedded in debug info and would make the binary differ
rm -rf "$work"; mkdir -p "$work"
trap 'rm -rf "$work"' EXIT
fail() { echo "libsrt build refused: $*" >&2; exit 1; }

# 1. Source identity: commit, tree and a manifest of every file must equal the pinned values.
git init -q "$work/src"
cd "$work/src"
git fetch -q --depth 1 "$LIBSRT_REPO" "$LIBSRT_COMMIT"
git checkout -q FETCH_HEAD
[ "$(git rev-parse HEAD)" = "$LIBSRT_COMMIT" ] || fail "commit differs from the pin"
[ "$(git rev-parse 'HEAD^{tree}')" = "$LIBSRT_TREE" ] || fail "tree differs from the pin"
manifest=$(find . -path ./.git -prune -o -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)
[ "$manifest" = "$LIBSRT_MANIFEST_SHA256" ] || fail "file manifest differs from the pin ($manifest)"

# 2. Build only the shared library (no apps, no static library, no unit tests).
cmake -S . -B "$work/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" \
    -DCMAKE_INSTALL_LIBDIR=lib -DENABLE_SHARED=ON -DENABLE_STATIC=OFF -DENABLE_APPS=OFF \
    -DENABLE_UNITTESTS=OFF -DENABLE_ENCRYPTION=ON -DUSE_ENCLIB=openssl \
    "-DCMAKE_C_FLAGS=-ffile-prefix-map=$work=." "-DCMAKE_CXX_FLAGS=-ffile-prefix-map=$work=." \
    "-DCMAKE_SHARED_LINKER_FLAGS=-Wl,--build-id=none" >"$work/cmake.log" 2>&1 \
    || { tail -30 "$work/cmake.log" >&2; fail "cmake configure failed"; }
cmake --build "$work/build" -j"$(nproc)" >"$work/make.log" 2>&1 || { tail -30 "$work/make.log" >&2; fail "build failed"; }
cmake --install "$work/build" >/dev/null

# 3. Binary verification: ask the BUILT library for its version, not the package or the pin.
cat >"$work/ver.c" <<'EOC'
#include <srt/srt.h>
#include <stdio.h>
int main(void) { unsigned v = srt_getversion(); printf("%u.%u.%u\n", v >> 16, (v >> 8) & 255, v & 255); return 0; }
EOC
cc -o "$work/ver" "$work/ver.c" -I"$prefix/include" -L"$prefix/lib" -lsrt
found=$(LD_LIBRARY_PATH="$prefix/lib" "$work/ver")
[ "$found" = "$LIBSRT_VERSION" ] || fail "built library reports $found, expected $LIBSRT_VERSION"

# 4. Build record for the image (read by the verification test).
lib=$(readlink -f "$prefix/lib/libsrt.so")
strip --strip-unneeded "$lib"
install -d "$prefix/share/kliper"
{
    echo "libsrt_version=$found"
    echo "libsrt_commit=$LIBSRT_COMMIT"
    echo "libsrt_tree=$LIBSRT_TREE"
    echo "libsrt_manifest_sha256=$manifest"
    echo "libsrt_file=$(basename "$lib")"
    echo "libsrt_sha256=$(sha256sum "$lib" | cut -d' ' -f1)"
    echo "cmake_options=Release shared-only no-apps no-unittests encryption=openssl"
} >"$prefix/share/kliper/libsrt-build.txt"
echo "libsrt $found built from $LIBSRT_COMMIT"
