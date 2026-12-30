# Third-Party Licenses

`calibre-xtc-crengine` is licensed under **GPL-3.0-or-later** (see [LICENSE](LICENSE)).

This project is a **clean-room implementation**. No source code, build scripts, or compiled
WebAssembly binaries are copied from `bigbag/epub-to-xtc-converter` (which uses the non-OSI
`MITNC-1.0` license). Format specifications and behavior were verified directly against the
official `crengine-ng` documentation/source and the open-source CrossPoint Reader firmware.

## Runtime & Build Dependencies (Planned / Used)

| Component | Repository / Source | License | Usage |
| --- | --- | --- | --- |
| **Calibre** (Plugin API & Pillow runtime) | https://github.com/kovidgoyal/calibre | GPL-3.0 | Host application (`OutputFormatPlugin`, Qt WebEngine, `Pillow`) |
| **Pillow** | https://github.com/python-pillow/Pillow | HPND (MIT-CMU) | Fast C-level image rotation, LUT quantization, and 1-bit packing |
| **crengine-ng** *(Stage 2)* | https://gitlab.com/coolreader-ng/crengine-ng | GPL-2.0-or-later | E-book pagination and typography engine compiled to WASM |
| **Hyphenation patterns** *(Stage 2)* | `crengine-ng/crengine/data/hyph/` | Upstream per-language TeX/LPPL/BSD/MIT notices | `.pattern` dictionaries (RU, EN-US, EN-GB, RU+EN, UK, DE, FR, ES, PL, IT) |
| **FreeType** *(Stage 2, static in WASM)* | https://freetype.org/ | FTL / GPL-2.0 | Glyph rasterization |
| **HarfBuzz** *(Stage 2, static in WASM)* | https://github.com/harfbuzz/harfbuzz | Old MIT | Text shaping, kerning, ligatures |
| **FriBiDi** *(Stage 2, static in WASM)* | https://github.com/fribidi/fribidi | LGPL-2.1-or-later | Bidirectional (RTL) text layout |
| **libunibreak** *(Stage 2, static in WASM)* | https://github.com/adah1972/libunibreak | zlib | Unicode line/word breaking |
| **utf8proc** *(Stage 2, static in WASM)* | https://github.com/JuliaStrings/utf8proc | MIT-like + Unicode | Unicode normalization and case folding |
| **zlib** *(Stage 2, static in WASM)* | https://zlib.net/ | zlib | EPUB/ZIP decompression |
| **libpng** *(Stage 2, static in WASM)* | http://www.libpng.org/pub/png/ | libpng | PNG decoding |
| **libjpeg** *(Stage 2, static in WASM)* | https://ijg.org/ | IJG (libjpeg) | JPEG decoding |
| **NanoSVG** *(Stage 2, bundled in crengine-ng)* | https://github.com/memononen/nanosvg | zlib | Basic SVG image decoding |
| **libwebp** *(Stage 2, optional in WASM)* | https://chromium.googlesource.com/webm/libwebp | BSD-3-Clause | Optional WebP decoding |
| **Fallback font** *(Stage 2)* | TBD (e.g., Literata / DejaVu Serif) | OFL-1.1 / Bitstream Vera | Bundled fallback font when no user/system font is chosen |

Exact upstream commit hashes, dependency versions, and per-language hyphenation pattern notices
will be updated in this file when Stage 2 (`feat/crengine-ng-wasm`) lands the reproducible Docker
WASM build.

## Reference Specifications (Non-Code)

- Official `crengine-ng` XTC format documentation and exporter (`XtcFormat.md`, `xtcfmt.h`, `xtcexport.cpp`).
- CrossPoint Reader firmware (`https://github.com/crosspoint-reader/crosspoint-reader`) XTC/XTH parser and display mapping (`lib/Xtc/`).
