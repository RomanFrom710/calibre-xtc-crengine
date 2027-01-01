# Reproducible `crengine-ng` WASM Build

Compiles official [`crengine-ng`](https://gitlab.com/coolreader-ng/crengine-ng) tag `0.9.15`
(commit `f03be5bb9b045c9de639a4e800188414204d7539`) to WebAssembly via Emscripten and links it
with our GPL-3.0-or-later Embind bridge (`CrengineBridge.cpp`).

## Pinned Dependency Versions

| Component | Version |
| --- | --- |
| Emscripten SDK | `3.1.74` |
| `crengine-ng` | `0.9.15` (`f03be5bb9b045c9de639a4e800188414204d7539`) |
| zlib | `1.3.1` |
| libpng | `1.6.44` |
| libjpeg-turbo | `3.0.4` |
| FreeType | `2.13.3` |
| HarfBuzz | `10.1.0` |
| FriBiDi | `1.0.16` |
| libunibreak | `6.1` |
| utf8proc | `2.9.0` |

Disabled unused features (Calibre always provides EPUB): `fontconfig`, `chmlib`, `antiword`,
`md4c`, `cmark-gfm`, `libwebp`, `libjxl`, `zstd`, `xxhash`.

## Build Commands

```bash
docker build -t calibre-xtc-crengine-wasm wasm-build
mkdir -p wasm-build/out
docker run --rm -v "$PWD/wasm-build/out:/out" calibre-xtc-crengine-wasm

cp wasm-build/out/crengine.js wasm-build/out/crengine.wasm plugin/resources/wasm/
cp wasm-build/out/data/css/epub.css plugin/resources/css/
cp wasm-build/out/data/hyph/*.pattern plugin/resources/hyph/
```

## Local Patches

- `patches/soft-hyphen-fallback.patch`: modern OpenType/Google Fonts (such as Literata and IBM Plex Sans) map `U+00AD` (soft hyphen) to an empty zero-width glyph. This patch makes `LVFreeTypeFace::getCharIndex` fall back to the font's visible hyphen (`U+2010` or `-`) when `U+00AD` has no visible width or advance, while keeping mid-word `&shy;` characters invisible.

## JavaScript API

Initialized via `const mod = await CREngineNG();`:

- Module functions:
  - `registerFontFromMemory(ptr, len, filename) -> bool`
  - `listFontFaces() -> string[]`
  - `registerHyphenationPattern(ptr, len, filename) -> bool`
  - `initHyphenationDir() -> number`
  - `listHyphenationDicts() -> Array<{id, langTag, title, filename, type}>`
- Class `new mod.CrengineRenderer(width, height)`:
  - Stylesheets: `setBaseStyleSheet(css)`, `setUserStyleSheet(css)`
  - Document I/O: `loadEpubFromMemory(ptr, len) -> bool`
  - Layout & typography: `setSize(w, h)`, `setMargins(l, t, r, b)`, `setFontFace(face)`,
    `setFallbackFonts(csv)`, `setFontSize(px)`, `setFontWeight(weight)`, `setFontGamma(gamma)`,
    `setFontHinting(mode)`, `setInterlineSpace(percent)`, `setTextAlign(align)`,
    `setFootnotes(bool)`, `setEmbeddedStyles(bool)`, `setEmbeddedFonts(bool)`,
    `setHyphenation(mode)`
  - Rendering & queries: `relayout() -> number`, `getPageCount() -> number`,
    `renderPageGray8(pageIndex) -> Uint8Array`, `getDocumentInfo()`, `getToc()`,
    `getActiveHyphenationInfo()`, `delete()`
