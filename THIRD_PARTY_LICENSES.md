# Third-Party Licenses

`calibre-xtc-crengine` is licensed under **GPL-3.0-or-later** (see [LICENSE](LICENSE)).

This project is a **clean-room implementation**. No source code, build scripts, or compiled
WebAssembly binaries are copied from `bigbag/epub-to-xtc-converter` (which uses the non-OSI
`MITNC-1.0` license). Format specifications and behavior were verified directly against the
official `crengine-ng` documentation/source and the open-source CrossPoint Reader firmware.

## Runtime & Build Dependencies

| Component | Version / Pin | Repository / Source | License | Usage |
| --- | --- | --- | --- | --- |
| **Calibre** (Plugin API & runtime) | `>= 6.0` (tested on `7.6`) | https://github.com/kovidgoyal/calibre | GPL-3.0 | Host application (`OutputFormatPlugin`, Qt WebEngine, `Pillow`) |
| **Pillow** | Bundled by Calibre | https://github.com/python-pillow/Pillow | HPND (MIT-CMU) | Fast C-level image rotation, LUT quantization, and 1-bit packing |
| **Emscripten SDK** | `3.1.74` | https://github.com/emscripten-core/emsdk | MIT / NCSA | Compiles `crengine-ng` and dependencies to WebAssembly |
| **crengine-ng** | `0.9.15` (`f03be5bb9b045c9de639a4e800188414204d7539`) | https://gitlab.com/coolreader-ng/crengine-ng | GPL-2.0-or-later | E-book pagination and typography engine compiled to WASM |
| **Hyphenation patterns** | From `crengine-ng 0.9.15` `crengine/data/hyph/` | `crengine-ng` (TeX / Russian Spellpack) | Unlicense / MIT / BSD / MPL / GPL-2.0 / LGPL-2.1 | `.pattern` dictionaries (`ru-ru`, `en-us`, `en-gb`, `ru-ru,en-us`, `uk`, `de-1996`, `fr`, `es`, `pl`, `it`) |
| **FreeType** *(static in WASM)* | `2.13.3` | https://freetype.org/ | FTL / GPL-2.0 | Glyph rasterization |
| **HarfBuzz** *(static in WASM)* | `10.1.0` | https://github.com/harfbuzz/harfbuzz | Old MIT | Text shaping, kerning, ligatures |
| **FriBiDi** *(static in WASM)* | `1.0.16` | https://github.com/fribidi/fribidi | LGPL-2.1-or-later | Bidirectional (RTL) text layout |
| **libunibreak** *(static in WASM)* | `6.1` | https://github.com/adah1972/libunibreak | zlib | Unicode line/word breaking |
| **utf8proc** *(static in WASM)* | `2.9.0` | https://github.com/JuliaStrings/utf8proc | MIT-like + Unicode | Unicode normalization and case folding |
| **zlib** *(static in WASM)* | `1.3.1` | https://zlib.net/ | zlib | EPUB/ZIP decompression |
| **libpng** *(static in WASM)* | `1.6.44` | http://www.libpng.org/pub/png/ | libpng | PNG decoding |
| **libjpeg-turbo** *(static in WASM)* | `3.0.4` | https://github.com/libjpeg-turbo/libjpeg-turbo | IJG / BSD-3-Clause / zlib | JPEG decoding |
| **NanoSVG** *(bundled in crengine-ng)* | `0.9.15` tree | https://github.com/memononen/nanosvg | zlib | Basic SVG image decoding |
| **DejaVu Serif** *(bundled fallback font)* | System TrueType (`DejaVuSerif.ttf`, `DejaVuSerif-Bold.ttf`) | https://dejavu-fonts.github.io/ | Bitstream Vera / Arev | Bundled fallback font with Latin + Cyrillic coverage |

## Reference Specifications (Non-Code)

- Official `crengine-ng` XTC format documentation and exporter (`XtcFormat.md`, `xtcfmt.h`, `xtcexport.cpp`).
- CrossPoint Reader firmware (`https://github.com/crosspoint-reader/crosspoint-reader`) XTC/XTH parser and display mapping (`lib/Xtc/`).
