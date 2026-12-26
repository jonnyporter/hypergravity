#!/bin/zsh
# Makes the two engines for local models that go into the app, in engines/build/ready:
#   llama-server  llama.cpp's server as one program, for GGUF files
#   mlx           what our own program for MLX models needs of MLX and a few packages
#   licenses      what their makers want said, for the About window
#
#   build.sh [llama] [mlx]   both, if none is named
#
# The first needs git, cmake and Xcode, the second uv and Xcode. The internet is needed the first time: the
# source of llama.cpp from github.com, checked by its commit, and packages from pypi.org, checked
# by the sums in mlx-packages.txt.
set -euo pipefail
cd "$(dirname "$0")"
HERE="$PWD"
WORK="$HERE/build"
READY="$WORK/ready"
WORKER="$HERE/../../server/hypergravity_server/localmodels/mlx_worker"

LLAMA_COMMIT=7b923e60af99239b876f33c192b736623ab573cf # v1.2.0
LLAMA_MACOS=14.0
# The build of MLX for macOS 26 knows the new parts of the newest chips. The one for macOS 15 does not.
MLX_MACOS=26.0
PYTHON_VERSION=3.13

say() { print -r -- "==> $*"; }
stop() { print -r -- "engines: $*" >&2; exit 1; }

build_llama() {
  local source="$WORK/llama.cpp"
  if [[ ! -d "$source/.git" || "$(git -C "$source" rev-parse HEAD)" != "$LLAMA_COMMIT" ]]; then
    say "The source of llama.cpp from github.com"
    rm -rf "$source"
    git init --quiet "$source"
    git -C "$source" fetch --quiet --depth 1 https://github.com/ggml-org/llama.cpp "$LLAMA_COMMIT"
    git -C "$source" checkout --quiet FETCH_HEAD
  fi
  git -C "$source" checkout --quiet --force .
  git -C "$source" clean --quiet --force -d
  git -C "$source" apply "$HERE/llama.patch"

  say "llama-server"
  # No web page, no downloads, and no names of folders on this Mac in the program.
  local plain="-ffile-prefix-map=$source=llama.cpp"
  cmake -S "$source" -B "$WORK/llama" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
    -DCMAKE_OSX_DEPLOYMENT_TARGET=$LLAMA_MACOS -DCMAKE_OSX_ARCHITECTURES=arm64 \
    -DCMAKE_C_FLAGS="$plain" -DCMAKE_CXX_FLAGS="$plain" -DCMAKE_OBJC_FLAGS="$plain" -DCMAKE_ASM_FLAGS="$plain" \
    -DGGML_NATIVE=OFF -DGGML_METAL=ON -DGGML_METAL_EMBED_LIBRARY=ON -DGGML_OPENMP=OFF \
    -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_TESTS=OFF \
    -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_IS_DEV=OFF > "$WORK/llama-cmake.log" 2>&1 \
    || stop "cmake stopped, see $WORK/llama-cmake.log"
  nice cmake --build "$WORK/llama" --target llama-server -j "${JOBS:-8}" > "$WORK/llama-build.log" 2>&1 \
    || { grep -E 'error:' "$WORK/llama-build.log" | head -5 >&2; stop "llama-server did not build, see $WORK/llama-build.log"; }
  strip -x -o "$READY/llama-server" "$WORK/llama/bin/llama-server" 2>/dev/null
  chmod 755 "$READY/llama-server"

  local notes="$READY/licenses"
  cp "$source/LICENSE" "$notes/llama.cpp.txt"
  cp "$source/licenses/LICENSE-jsonhpp" "$notes/JSON for Modern C++.txt"
  cp "$source/vendor/cpp-httplib/LICENSE" "$notes/cpp-httplib.txt"
  cp "$source/vendor/wuffs/LICENSE" "$notes/Wuffs.txt"
  cp "$source/vendor/hash/rotate-bits/LICENSE.md" "$notes/rotate-bits.txt"
  # This one has its license at the top of the file.
  sed -n '/Copyright (C)/,/SUCH DAMAGE/p' "$source/vendor/hash/xxhash/xxhash.h" | sed -E 's/^ \* ?//' > "$notes/xxHash.txt"
}

build_mlx() {
  local python all
  python="$(uv python find --offline --managed-python --no-project $PYTHON_VERSION 2>/dev/null)" \
    || stop "uv has no Python $PYTHON_VERSION. Install it with: uv python install $PYTHON_VERSION"
  [[ -d "$WORKER" ]] || stop "The program for MLX models is not in the helper: $WORKER"
  say "MLX and its packages"
  all="$(mktemp -d "$WORK/mlx.XXXXXX")"
  trap "rm -rf -- '${all:?}'" EXIT
  MACOSX_DEPLOYMENT_TARGET=$MLX_MACOS uv pip install --quiet --no-deps --require-hashes \
    --no-compile-bytecode --link-mode copy --python-version $PYTHON_VERSION \
    --python-platform aarch64-apple-darwin --target "$all" -r mlx-packages.txt
  say "Of these only what our program uses"
  "$python" -I -B pick-mlx.py pick "$all" "$WORKER" "$all/picked"
  # Our own small library for the Neural Engine. Without it the program does everything on the graphics chip.
  if [[ -e "$HERE/neural/neural.m" ]]; then
    say "The part for the Neural Engine"
    xcrun clang -O3 -fobjc-arc -fvisibility=hidden -ffile-prefix-map="$HERE=engines" -arch arm64 \
      -mmacosx-version-min=$MLX_MACOS -dynamiclib -install_name @rpath/libneural.dylib \
      -framework CoreML -framework CoreVideo -framework Foundation "$HERE/neural/neural.m" -o "$all/picked/libneural.dylib"
    "$python" -I -B -c 'import ctypes, sys; ctypes.CDLL(sys.argv[1])' "$all/picked/libneural.dylib"
  fi
  "$python" -I -B pick-mlx.py check "$all/picked" "$WORKER"
  rm -rf "$READY/mlx"
  mv "$all/picked" "$READY/mlx"
}

mkdir -p "$READY/licenses"
(( $# )) || set -- llama mlx
for what in "$@"; do
  case "$what" in
    llama) build_llama ;;
    mlx) build_mlx ;;
    *) stop "There is no engine named $what." ;;
  esac
done
say "$READY: $(du -sm "$READY" | cut -f1) MB"
