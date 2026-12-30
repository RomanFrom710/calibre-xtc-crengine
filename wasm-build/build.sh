#!/usr/bin/env bash
set -euo pipefail

PREFIX="${PREFIX:-/opt/wasm-deps}"
SRC="${SRC:-/opt/crengine-ng}"
BRIDGE="${BRIDGE:-/opt/wasm-bridge/CrengineBridge.cpp}"
BUILD="${BUILD:-/opt/build-crengine}"
OUT="${OUT:-/out}"

export PKG_CONFIG_PATH="${PREFIX}/lib/pkgconfig"

echo "==> Compiler version"
em++ --version | head -n 1

echo "==> Configuring crengine-ng 0.9.15"
if [ "${SKIP_RECONFIGURE:-0}" != "1" ] || [ ! -f "${BUILD}/build.ninja" ]; then
  mkdir -p "${BUILD}"
  emcmake cmake -S "${SRC}" -B "${BUILD}" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="${PREFIX}" \
  -DCMAKE_FIND_ROOT_PATH="${PREFIX}" \
  -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=BOTH \
  -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=BOTH \
  -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH \
  -DCRE_BUILD_SHARED=OFF \
  -DCRE_BUILD_STATIC=ON \
  -DWITH_LIBPNG=ON \
  -DWITH_LIBJPEG=ON \
  -DWITH_FREETYPE=ON \
  -DWITH_HARFBUZZ=ON \
  -DWITH_FRIBIDI=ON \
  -DWITH_LIBUNIBREAK=ON \
  -DWITH_UTF8PROC=ON \
  -DWITH_LIBWEBP=OFF \
  -DWITH_LIBJXL=OFF \
  -DWITH_ZSTD=OFF \
  -DWITH_XXHASH=OFF \
  -DWITH_FONTCONFIG=OFF \
  -DUSE_GIF=ON \
  -DUSE_NANOSVG=ON \
  -DUSE_CHM=OFF \
  -DUSE_ANTIWORD=OFF \
  -DUSE_MD4C=OFF \
  -DUSE_CMARK_GFM=OFF \
  -DUSE_SHASUM=OFF \
  -DUSE_LOCALE_DATA=ON \
  -DUSE_COLOR_BACKBUFFER=ON \
  -DENABLE_LARGEFILE_SUPPORT=OFF \
  -DBUILD_TOOLS=OFF \
  -DENABLE_UNITTESTING=OFF \
  -DHarfBuzz_INCLUDE_DIR="${PREFIX}/include/harfbuzz" \
  -DHarfBuzz_LIBRARY="${PREFIX}/lib/libharfbuzz.a" \
  -DFriBidi_INCLUDE_DIR="${PREFIX}/include/fribidi" \
  -DFriBidi_LIBRARY="${PREFIX}/lib/libfribidi.a" \
  -Dlibunibreak_INCLUDE_DIR="${PREFIX}/include" \
  -Dlibunibreak_LIBRARY="${PREFIX}/lib/libunibreak.a" \
  -Dutf8proc_INCLUDE_DIR="${PREFIX}/include" \
  -Dutf8proc_LIBRARY="${PREFIX}/lib/libutf8proc.a" \
  -DJPEG_INCLUDE_DIR="${PREFIX}/include" \
  -DJPEG_LIBRARY="${PREFIX}/lib/libjpeg.a" \
  -DPNG_PNG_INCLUDE_DIR="${PREFIX}/include" \
  -DPNG_LIBRARY="${PREFIX}/lib/libpng16.a" \
  -DZLIB_INCLUDE_DIR="${PREFIX}/include" \
  -DZLIB_LIBRARY="${PREFIX}/lib/libz.a" \
  -DFREETYPE_INCLUDE_DIR_ft2build="${PREFIX}/include/freetype2" \
  -DFREETYPE_INCLUDE_DIR_freetype2="${PREFIX}/include/freetype2" \
  -DFREETYPE_LIBRARY="${PREFIX}/lib/libfreetype.a"
fi

echo "==> Building libcrengine-ng.a"
cmake --build "${BUILD}" --target crengine-ng -j"$(nproc)"
ls -lh "${BUILD}/crengine/libcrengine-ng.a"

echo "==> Linking crengine.js + crengine.wasm"
mkdir -p "${OUT}/data/css" "${OUT}/data/hyph"
em++ -O3 -std=c++17 \
  -I "${SRC}/crengine/include" \
  -I "${SRC}/crengine/src" \
  -I "${BUILD}" \
  -I "${BUILD}/crengine" \
  -I "${BUILD}/crengine/include" \
  -I "${PREFIX}/include" \
  -I "${PREFIX}/include/freetype2" \
  -I "${PREFIX}/include/harfbuzz" \
  -I "${PREFIX}/include/fribidi" \
  -DCR_EMULATE_GETTEXT=1 \
  -DLINUX=1 -D_LINUX=1 \
  -DNDEBUG=1 \
  "${BRIDGE}" \
  "${BUILD}/crengine/libcrengine-ng.a" \
  "${PREFIX}/lib/libharfbuzz.a" \
  "${PREFIX}/lib/libfreetype.a" \
  "${PREFIX}/lib/libpng16.a" \
  "${PREFIX}/lib/libjpeg.a" \
  "${PREFIX}/lib/libfribidi.a" \
  "${PREFIX}/lib/libunibreak.a" \
  "${PREFIX}/lib/libutf8proc.a" \
  "${PREFIX}/lib/libz.a" \
  -lembind \
  -sMODULARIZE=1 \
  -sEXPORT_NAME=CREngineNG \
  -sALLOW_MEMORY_GROWTH=1 \
  -sSTACK_SIZE=4MB \
  -sINITIAL_MEMORY=64MB \
  -sMAXIMUM_MEMORY=512MB \
  -sENVIRONMENT=web,node \
  -sEXPORTED_RUNTIME_METHODS="['HEAPU8']" \
  -sEXPORTED_FUNCTIONS="['_malloc','_free']" \
  -o "${OUT}/crengine.js"

echo "==> Copying epub.css and hyphenation patterns"
cp "${SRC}/crengine/data/css/epub.css" "${OUT}/data/css/epub.css"
for pattern in \
  hyph-ru-ru.pattern \
  hyph-en-us.pattern \
  hyph-en-gb.pattern \
  hyph-ru-ru,en-us.pattern \
  hyph-uk.pattern \
  hyph-de-1996.pattern \
  hyph-fr.pattern \
  hyph-es.pattern \
  hyph-pl.pattern \
  hyph-it.pattern; do
  cp "${SRC}/crengine/data/hyph/${pattern}" "${OUT}/data/hyph/${pattern}"
done

echo "==> Build complete:"
ls -lh "${OUT}/crengine.js" "${OUT}/crengine.wasm" "${OUT}/data/css/" "${OUT}/data/hyph/"
