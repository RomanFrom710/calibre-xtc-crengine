# Architecture & Format Specification

This document records the authoritative design decisions and binary format rules for
`calibre-xtc-crengine`.

## Settled Decisions

- **Single Calibre plugin & output format:** one `.zip` plugin implementing `OutputFormatPlugin`
  with `file_type = 'xtc'`. An internal mode switch selects between:
  - `xtc` — 1-bit monochrome container (`XTC\0` magic, `XTG\0` page blobs)
  - `xtch` — 2-bit 4-level grayscale container (`XTCH` magic, `XTH\0` page blobs)
- **Rendering engine:** latest official [`crengine-ng`](https://gitlab.com/coolreader-ng/crengine-ng)
  compiled to WebAssembly via Emscripten and executed inside Calibre's built-in Qt WebEngine.
- **UI language:** English only (no localization catalog overhead).
- **License:** `GPL-3.0-or-later` (compatible with both `crengine-ng` GPLv2+ and Calibre GPLv3).
- **Clean-room rule:** no source code or compiled binaries from `bigbag/epub-to-xtc-converter`.

## Binary Format Specification (XTC / XTCH)

All multi-byte integers are **little-endian**. Section order produced by `XTCEncoder`:

```text
[Header: 56 bytes]
[Metadata: 256 bytes]                 (optional, when hasMetadata == 1)
[Chapters: N * 96 bytes]              (optional, when hasChapters == 1)
[Page Index Table: M * 16 bytes]
[Page Data Area: M * (22 + dataSize)]
```

### Container Header (56 bytes, struct `<IHHBBBBIQQQQQ`)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `magic` | `0x00435458` (`"XTC\0"`) or `0x48435458` (`"XTCH"`) |
| `0x04` | 2 | `uint16` | `version` | `0x0100` (official CREngine v1.0) |
| `0x06` | 2 | `uint16` | `pageCount` | Total page count (`1..65535`) |
| `0x08` | 1 | `uint8` | `readDirection` | `0` = L→R, `1` = R→L, `2` = Top→Bottom |
| `0x09` | 1 | `uint8` | `hasMetadata` | `0` or `1` |
| `0x0A` | 1 | `uint8` | `hasThumbnails` | `0` (not currently generated) |
| `0x0B` | 1 | `uint8` | `hasChapters` | `0` or `1` |
| `0x0C` | 4 | `uint32` | `currentPage` | `0` on write |
| `0x10` | 8 | `uint64` | `metadataOffset` | `0` if absent |
| `0x18` | 8 | `uint64` | `indexOffset` | Absolute byte offset to page index table |
| `0x20` | 8 | `uint64` | `dataOffset` | Absolute byte offset to first page blob |
| `0x28` | 8 | `uint64` | `thumbOffset` | `0` if absent |
| `0x30` | 8 | `uint64` | `chapterOffset` | `0` if absent |

### Metadata Block (256 bytes)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 128 | `char[128]` | `title` | UTF-8, NUL-terminated, zero-padded |
| `0x80` | 64 | `char[64]` | `author` | UTF-8, NUL-terminated, zero-padded |
| `0xC0` | 32 | `char[32]` | `publisher` | UTF-8, NUL-terminated, zero-padded |
| `0xE0` | 16 | `char[16]` | `language` | UTF-8, NUL-terminated, zero-padded |
| `0xF0` | 4 | `uint32` | `createTime` | Unix timestamp |
| `0xF4` | 2 | `uint16` | `coverPage` | **0-based** index, or `0xFFFF` if none |
| `0xF6` | 2 | `uint16` | `chapterCount` | Number of chapter entries |
| `0xF8` | 8 | `uint64` | `reserved` | Zero-filled |

Strings are truncated strictly on UTF-8 codepoint boundaries to at most `field_size - 1` bytes so
multi-byte characters are never split and a trailing `\0` byte is always preserved.

### Chapter Entry (96 bytes each)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 80 | `char[80]` | `chapterName` | UTF-8, NUL-terminated, zero-padded |
| `0x50` | 2 | `uint16` | `startPage` | **1-based** inclusive (`1..pageCount`) |
| `0x52` | 2 | `uint16` | `endPage` | **1-based** inclusive (`startPage..pageCount`) |
| `0x54` | 12 | `bytes[12]` | `reserved` | Zero-filled |

Internal APIs (`ChapterEntry`, `XTCEncoder.add_chapter`) use **0-based** page indices; `+1` is
applied solely during serialization (and `-1` on decoding), matching CrossPoint Reader hardware
compatibility.

### Page Index Entry (16 bytes each, struct `<QIHH`)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 8 | `uint64` | `offset` | Absolute offset of 22-byte XTG/XTH header |
| `0x08` | 4 | `uint32` | `size` | Total page blob size (`22 + dataSize`) |
| `0x0C` | 2 | `uint16` | `width` | Physical page width in pixels |
| `0x0E` | 2 | `uint16` | `height` | Physical page height in pixels |

### XTG / XTH Page Header (22 bytes, struct `<IHHBBIQ`)

| Offset | Size | Type | Field | Notes |
| --- | --- | --- | --- | --- |
| `0x00` | 4 | `uint32` | `magic` | `0x00475458` (`"XTG\0"`) or `0x00485458` (`"XTH\0"`) |
| `0x04` | 2 | `uint16` | `width` | Image width in pixels |
| `0x06` | 2 | `uint16` | `height` | Image height in pixels |
| `0x08` | 1 | `uint8` | `colorMode` | `0` |
| `0x09` | 1 | `uint8` | `compression` | `0` (uncompressed) |
| `0x0A` | 4 | `uint32` | `dataSize` | Bitmap byte count (must be `uint32`, exceeds `65535` for XTH!) |
| `0x0E` | 8 | `uint64` | `md5` | Optional (written as `0`) |

### Pixel Layouts

- **XTG (1-bit monochrome):** row-major, top-to-bottom, left-to-right, 8 pixels per byte, MSB =
  leftmost pixel. Polarity: **`0` = black, `1` = white**.
  `dataSize = ((width + 7) // 8) * height` (`480×800` → `48 000` bytes; `528×792` → `52 272` bytes).
- **XTH (2-bit 4-level grayscale):** two sequential bit planes (`plane1`, then `plane2`),
  **column-major, right-to-left** (`x = width - 1` down to `0`), each column packed vertically
  top-to-bottom at 8 pixels per byte (MSB = topmost pixel in group).
  `dataSize = width * ((height + 7) // 8) * 2` (`480×800` → `96 000` bytes; `528×792` → `104 544` bytes).
  Combined pixel value `pixelValue = (bit1 << 1) | bit2` (verified against `crengine-ng` `XthWriter`
  and CrossPoint Reader `lib/Xtc/Xtc.cpp`):
  - `0` (`bit1=0, bit2=0`): **White** (`gray >= 192`)
  - `1` (`bit1=0, bit2=1`): **Dark Gray** (`64 <= gray < 128`)
  - `2` (`bit1=1, bit2=0`): **Light Gray** (`128 <= gray < 192`)
  - `3` (`bit1=1, bit2=1`): **Black** (`gray < 64`)

Using Pillow, `img.transpose(Image.Transpose.ROTATE_90)` maps column `x = width - 1 - ny` and
vertical pixel `y = nx` onto row-major coordinates, allowing both planes to be packed in C code in
under 1 ms per page.

## Planned Runtime Pipeline (Stages 2–5)

```text
OEBBook -> epub_packager.py (temp EPUB + cover + optional CSS cleanup)
        -> local 127.0.0.1:0 HTTP server (ephemeral token, raw binary)
        -> Qt WebEngine (bridge.html / bridge.js) <-> crengine-ng WASM (LVGrayDrawBuf 8-bit gray)
        -> image_pipeline.py (cover, status/progress bar, dark mode, dithering, orientation rotation)
        -> xtc_encoder.py (streaming temp file -> .xtc output, O(1) RAM)
```

### Key Architectural Choices

1. **Localhost HTTP bridge instead of Base64 IPC or custom URL schemes:** `127.0.0.1` is a Chromium
   secure context (supports `WebAssembly.instantiateStreaming`), works inside an already running
   Calibre GUI `QApplication` without pre-registering custom schemes, and streams large EPUBs,
   fonts, and 8-bit grayscale pages as raw binary buffers.
2. **Headless CLI support:** follows Calibre's `pdf_output.py` pattern by importing `qt.webengine`
   and calling `must_use_qt(headless=True)` inside `specialize_options()`.
3. **Minimal WASM footprint:** builds official `crengine-ng` with `USE_FONTCONFIG=OFF`,
   `USE_CHM=OFF`, `USE_ANTIWORD=OFF`, `USE_MD4C=OFF`, `USE_CMARK_GFM=OFF`, `WITH_LIBJXL=OFF` since
   Calibre always supplies EPUB. Ships `.pattern` hyphenation dictionaries and a compact fallback font.
4. **Two-tier live preview cache:** post-processing tweaks (dithering, dark mode, status bar,
   orientation) reuse cached 8-bit grayscale frames (< 15 ms); typography tweaks update the active
   `LVDocView` without reloading the EPUB.
5. **Global defaults management:** saves non-debug options via Calibre's `save_defaults()`, exposes
   a preference to prioritize global XTC settings over stale per-book `specifics`, and can
   surgically strip only `xtc_*` keys from per-book conversion options in Calibre's DB.
