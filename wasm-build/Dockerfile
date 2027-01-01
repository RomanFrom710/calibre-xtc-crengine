FROM emscripten/emsdk:3.1.74

ENV DEBIAN_FRONTEND=noninteractive \
    PREFIX=/opt/wasm-deps \
    PKG_CONFIG_PATH=/opt/wasm-deps/lib/pkgconfig

RUN apt-get update && apt-get install -y --no-install-recommends \
    autoconf \
    automake \
    ca-certificates \
    cmake \
    curl \
    git \
    libtool \
    ninja-build \
    pkg-config \
    python3 \
    xz-utils \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/src

# 1. zlib 1.3.1
RUN curl -sfL https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz \
      -o zlib.tar.gz \
 && tar -xf zlib.tar.gz && rm zlib.tar.gz \
 && cd zlib-1.3.1 \
 && emconfigure ./configure --prefix="${PREFIX}" --static \
 && emmake make -j"$(nproc)" \
 && emmake make install \
 && cd .. && rm -rf zlib-1.3.1

# 2. libpng 1.6.44
RUN curl -sfL https://github.com/pnggroup/libpng/archive/refs/tags/v1.6.44.tar.gz \
      -o libpng.tar.gz \
 && tar -xf libpng.tar.gz && rm libpng.tar.gz \
 && emcmake cmake -S libpng-1.6.44 -B build-libpng -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX="${PREFIX}" \
      -DCMAKE_PREFIX_PATH="${PREFIX}" \
      -DCMAKE_FIND_ROOT_PATH="${PREFIX}" \
      -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=BOTH \
      -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=BOTH \
      -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH \
      -DPNG_SHARED=OFF \
      -DPNG_STATIC=ON \
      -DPNG_TESTS=OFF \
      -DPNG_EXECUTABLES=OFF \
      -DPNG_HARDWARE_OPTIMIZATIONS=OFF \
 && cmake --build build-libpng --target install \
 && rm -rf libpng-1.6.44 build-libpng

# 3. libjpeg-turbo 3.0.4
RUN curl -sfL https://github.com/libjpeg-turbo/libjpeg-turbo/releases/download/3.0.4/libjpeg-turbo-3.0.4.tar.gz \
      -o libjpeg.tar.gz \
 && tar -xf libjpeg.tar.gz && rm libjpeg.tar.gz \
 && emcmake cmake -S libjpeg-turbo-3.0.4 -B build-libjpeg -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX="${PREFIX}" \
      -DENABLE_SHARED=OFF \
      -DENABLE_STATIC=ON \
      -DWITH_SIMD=OFF \
      -DWITH_TURBOJPEG=OFF \
 && cmake --build build-libjpeg --target install \
 && rm -rf libjpeg-turbo-3.0.4 build-libjpeg

# 4. FreeType 2.13.3
RUN curl -sfL https://download-mirror.savannah.gnu.org/releases/freetype/freetype-2.13.3.tar.gz \
      -o freetype.tar.gz \
 && tar -xf freetype.tar.gz && rm freetype.tar.gz \
 && emcmake cmake -S freetype-2.13.3 -B build-freetype -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX="${PREFIX}" \
      -DCMAKE_PREFIX_PATH="${PREFIX}" \
      -DCMAKE_FIND_ROOT_PATH="${PREFIX}" \
      -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=BOTH \
      -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=BOTH \
      -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH \
      -DBUILD_SHARED_LIBS=OFF \
      -DFT_DISABLE_ZLIB=OFF \
      -DFT_DISABLE_PNG=OFF \
      -DFT_DISABLE_BZIP2=ON \
      -DFT_DISABLE_BROTLI=ON \
      -DFT_DISABLE_HARFBUZZ=ON \
 && cmake --build build-freetype --target install \
 && rm -rf freetype-2.13.3 build-freetype

# 5. HarfBuzz 10.1.0 (with FreeType integration for shaping/kerning/ligatures)
RUN curl -sfL https://github.com/harfbuzz/harfbuzz/releases/download/10.1.0/harfbuzz-10.1.0.tar.xz \
      -o harfbuzz.tar.xz \
 && tar -xf harfbuzz.tar.xz && rm harfbuzz.tar.xz \
 && emcmake cmake -S harfbuzz-10.1.0 -B build-harfbuzz -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX="${PREFIX}" \
      -DCMAKE_PREFIX_PATH="${PREFIX}" \
      -DCMAKE_FIND_ROOT_PATH="${PREFIX}" \
      -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=BOTH \
      -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=BOTH \
      -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH \
      -DBUILD_SHARED_LIBS=OFF \
      -DHB_HAVE_FREETYPE=ON \
      -DHB_BUILD_SUBSET=OFF \
      -DHB_BUILD_UTILS=OFF \
      -DHB_HAVE_ICU=OFF \
      -DHB_HAVE_GLIB=OFF \
      -DHB_HAVE_GOBJECT=OFF \
      -DHB_BUILD_TESTS=OFF \
 && cmake --build build-harfbuzz --target install \
 && test -f "${PREFIX}/include/harfbuzz/hb-ft.h" \
 && rm -rf harfbuzz-10.1.0 build-harfbuzz

# 6. FriBiDi 1.0.16 (RTL text support)
RUN curl -sfL https://github.com/fribidi/fribidi/releases/download/v1.0.16/fribidi-1.0.16.tar.xz \
      -o fribidi.tar.xz \
 && tar -xf fribidi.tar.xz && rm fribidi.tar.xz \
 && cd fribidi-1.0.16 \
 && emconfigure ./configure \
      --prefix="${PREFIX}" \
      --host=wasm32-unknown-emscripten \
      --disable-shared \
      --enable-static \
      --disable-docs \
      --disable-debug \
 && emmake make -j"$(nproc)" \
 && emmake make install \
 && cd .. && rm -rf fribidi-1.0.16

# 7. libunibreak 6.1 (Unicode line/word breaking)
RUN curl -sfL https://github.com/adah1972/libunibreak/releases/download/libunibreak_6_1/libunibreak-6.1.tar.gz \
      -o libunibreak.tar.gz \
 && tar -xf libunibreak.tar.gz && rm libunibreak.tar.gz \
 && cd libunibreak-6.1 \
 && emconfigure ./configure \
      --prefix="${PREFIX}" \
      --disable-shared \
      --enable-static \
 && emmake make -j"$(nproc)" \
 && emmake make install \
 && cd .. && rm -rf libunibreak-6.1

# 8. utf8proc 2.9.0 (Unicode normalization & case folding)
RUN curl -sfL https://github.com/JuliaStrings/utf8proc/archive/refs/tags/v2.9.0.tar.gz \
      -o utf8proc.tar.gz \
 && tar -xf utf8proc.tar.gz && rm utf8proc.tar.gz \
 && emcmake cmake -S utf8proc-2.9.0 -B build-utf8proc -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX="${PREFIX}" \
      -DBUILD_SHARED_LIBS=OFF \
      -DUTF8PROC_INSTALL=ON \
      -DUTF8PROC_ENABLE_TESTING=OFF \
 && cmake --build build-utf8proc --target install \
 && rm -rf utf8proc-2.9.0 build-utf8proc

# 9. Official crengine-ng 0.9.15
RUN git clone --depth 1 --branch 0.9.15 https://gitlab.com/coolreader-ng/crengine-ng.git /opt/crengine-ng \
 && ACTUAL_SHA="$(git -C /opt/crengine-ng rev-parse HEAD)" \
 && echo "crengine-ng commit: ${ACTUAL_SHA}" \
 && test "${ACTUAL_SHA}" = "f03be5bb9b045c9de639a4e800188414204d7539"

COPY patches/ /opt/wasm-patches/
RUN for p in /opt/wasm-patches/*.patch; do \
      [ -f "$p" ] && git -C /opt/crengine-ng apply "$p"; \
    done

COPY CrengineBridge.cpp /opt/wasm-bridge/CrengineBridge.cpp
COPY build.sh /opt/wasm-bridge/build.sh
RUN chmod +x /opt/wasm-bridge/build.sh

VOLUME ["/out"]
CMD ["/opt/wasm-bridge/build.sh"]
