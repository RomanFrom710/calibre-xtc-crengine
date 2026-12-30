# calibre-xtc-crengine

A cross-platform Calibre output format plugin (`OutputFormatPlugin`) that converts any
Calibre-supported e-book into **XTC** (1-bit monochrome `XTG`) or **XTCH** (2-bit 4-level grayscale
`XTH`) format for **Xteink** e-readers (**Xteink X3** and **Xteink X4**), powered by official
**crengine-ng 0.9.15 compiled to WebAssembly** running inside Calibre's built-in Qt WebEngine.

## Features

- **Single `.zip` plugin, single output format (`xtc`):** exposes an internal switch between
  **1-bit XTC (`XTC\0` + `XTG\0`)** and **2-bit 4-level grayscale XTCH (`XTCH` + `XTH\0`)**
  containers strictly following the official `crengine-ng` v`0x0100` little-endian specification
  with 1-based chapter indexing for hardware compatibility.
- **Cross-platform pure-Python + WASM:** no OS-specific native binaries required for macOS,
  Windows, or Linux — `crengine-ng` WASM runs inside Calibre's Qt WebEngine (including headless
  `ebook-convert`).
- **Device presets & orientations:**
  - **Xteink X3** — `528 × 792 px` (259 PPI)
  - **Xteink X4** — `480 × 800 px` (220 PPI)
  - **Custom** — manual width and height (`64..4096 px`)
  - Orientations: `portrait`, `portrait-inverted`, `landscape-right`, `landscape-left`
- **Rich CREngine typography:** local/system font families (all weights via Calibre's font
  scanner) or explicit `.ttf`/`.otf`/`.ttc` file, bundled `DejaVu Serif` fallback, size, weight,
  gamma, line spacing, margins, text alignment (`justify`, `left`, `right`, `center`, `book`),
  footnotes, and real `.pattern` hyphenation dictionaries (`auto`, `off`, `algorithmic`, `ru-ru`,
  `en-us`, `en-gb`, `ru-ru,en-us`, `uk`, `de-1996`, `fr`, `es`, `pl`, `it`).
- **E-ink image pipeline:** dithering (`floyd-steinberg`, `atkinson`, `ordered`, `threshold`,
  `crengine-images-only`), uniform dark mode (inverts page content and status bar together), cover
  page as page 0 (with portrait-in-landscape and dark-mode cover options), optional EPUB CSS/data
  URI cleanup, and configurable status/progress bar with chapter boundary ticks.
- **Unified settings + live preview window:** two-column `QSplitter` conversion dialog with
  scrollable grouped settings on the left and a pinned live preview canvas on the right (`Fit` /
  `1:1` pixel-perfect scaling, page turning, chapter picker, `Text` / `Cover` toggle,
  `Sample (RU/EN)` / `Current Book` source, debounce, and two-tier grayscale caching).
- **Global defaults for all books:** one-click saving of current settings as global defaults
  (automatically excluding debug options), option to prioritize global XTC defaults over stale
  per-book overrides, and surgical reset of only `xtc_*` keys for the current book or all books.
- **English-only UI** with compact layout.

## Installation

### Build from source

```bash
python3 build_plugin.py
```

This creates `calibre-xtc-crengine.zip`.

### Install in Calibre

- **GUI:** `Preferences -> Plugins -> Load plugin from file` -> select `calibre-xtc-crengine.zip`
  -> restart Calibre.
- **CLI:**

```bash
calibre-customize -a calibre-xtc-crengine.zip
```

## Usage

### Calibre GUI

1. Select a book and click **Convert books**.
2. Choose **XTC** as the output format (top-right).
3. Open **XTC Output** on the left sidebar to configure device, format mode (`xtc` or `xtch`),
   typography, dithering, status bar, and preview pages live.
4. Click **Save current settings as global defaults** to reuse settings across all books.

### CLI (`ebook-convert`)

```bash
# Xteink X4 — 1-bit XTC, Russian + English hyphenation
ebook-convert input.epub output_x4.xtc \
  --xtc-device=xteink-x4 \
  --xtc-output-mode=xtc \
  --xtc-hyphenation=ru-ru,en-us

# Xteink X3 — 2-bit grayscale XTCH, landscape-right, dark mode
ebook-convert input.fb2 output_x3.xtc \
  --xtc-device=xteink-x3 \
  --xtc-output-mode=xtch \
  --xtc-orientation=landscape-right \
  --xtc-dark-mode
```

### Verify & Extract CLI Tools

```bash
# Validate container headers, metadata, 1-based chapters, page index, and XTG/XTH dataSize
python3 tools/verify_xtc.py output_x4.xtc --verbose
python3 tools/verify_xtc.py output_x3.xtc --json

# Inspect metadata or extract PNG pages (1-based range spec)
python3 tools/extract_xtc.py output_x4.xtc --info
python3 tools/extract_xtc.py output_x3.xtc -o extracted/ -p 1-5,10
```

## Inspiration & Alternatives

Before starting this project from scratch, two open-source tools were analyzed as inspiration and
architectural references (no code or binaries were copied from either):

- **[bigbag/epub-to-xtc-converter](https://github.com/bigbag/epub-to-xtc-converter)** — great
  CREngine WASM rendering, live preview UX, Xteink X3/X4 presets, XTC/XTCH output, and hyphenation
  ideas. *What was missing:* it is a standalone web/Node.js app rather than a native Calibre plugin,
  so it lacks conversion from arbitrary Calibre input formats, library metadata/cover integration,
  batch conversion and `ebook-convert` CLI support, global settings stored inside Calibre, and
  direct send-to-device workflows. Its WASM build also uses an older CoolReader revision without
  bundled `.pattern` hyphenation dictionaries or working `text-align`, and the repository uses a
  non-OSI (`MITNC-1.0`) license.
- **[thirteen37/calibre-xtc](https://github.com/thirteen37/calibre-xtc)** — clean native Calibre
  `OutputFormatPlugin` integration, orientation-aware rendering dimensions, progress overlay
  concepts, and XTC verification tooling. *What was missing:* it renders via Qt WebEngine HTML
  scroll/cut heuristics instead of CREngine (slower rendering, no hyphenation or footnotes, fragile
  font handling), lacks built-in Xteink X3 (`528 × 792`) preset and 2-bit XTCH support, has no
  unified window with live preview, and does not provide convenient one-click saving of selected
  settings as global defaults for all books inside the conversion dialog.

## Development

```bash
python3 -m pytest -v
ruff check plugin tools tests build_plugin.py
node tests/test_wasm_node.mjs
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full technical design and binary format
specification, and [wasm-build/README.md](wasm-build/README.md) for rebuilding `crengine.wasm`
from upstream `crengine-ng 0.9.15`.

## License

Licensed under **GPL-3.0-or-later**. See [LICENSE](LICENSE) and
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
