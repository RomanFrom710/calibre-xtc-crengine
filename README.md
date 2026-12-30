# calibre-xtc-crengine

A cross-platform Calibre output format plugin (`OutputFormatPlugin`) that converts any Calibre-supported
e-book into **XTC** (1-bit monochrome `XTG`) or **XTCH** (2-bit 4-level grayscale `XTH`) format for
**Xteink** e-readers (**Xteink X3** and **Xteink X4**), powered by **crengine-ng compiled to WebAssembly**
running inside Calibre's built-in Qt WebEngine.

> **Status:** Stage 1 (`feat/foundation-and-encoder`) — repository foundation, strict streaming
> XTC/XTCH encoder, orientation model, verification/extraction CLI tools, and unit tests.

## Design Highlights

- **Single `.zip` plugin, single output format (`xtc`):** exposes an internal switch between
  **1-bit XTC (`XTC\0` + `XTG\0`)** and **2-bit 4-level grayscale XTCH (`XTCH` + `XTH\0`)** containers
  with strict official `crengine-ng` v`0x0100` little-endian binary compliance and 1-based chapter
  indexing for hardware compatibility.
- **Cross-platform pure-Python + WASM:** no OS-specific native binaries needed for macOS, Windows,
  or Linux — `crengine-ng` WASM runs inside Calibre's Qt WebEngine (including headless `ebook-convert`).
- **Device presets & orientations:**
  - **Xteink X3** — `528 × 792 px` (259 PPI)
  - **Xteink X4** — `480 × 800 px` (220 PPI)
  - **Custom** — manual width and height
  - Orientations: `portrait`, `portrait-inverted`, `landscape-right`, `landscape-left`
- **Rich CREngine typography (planned in Stages 2–5):** local/system `.ttf`/`.otf` fonts, size,
  weight/gamma, line spacing, margins, text alignment, footnotes, and real `.pattern` hyphenation
  dictionaries (including Russian and English).
- **E-ink image pipeline (planned in Stage 4):** dithering (Floyd-Steinberg, Atkinson, Ordered,
  Threshold, and image-only), dark mode (consistent across page content and status bar), cover page
  as page 0, and configurable status/progress bar with chapter ticks.
- **Unified settings + live preview window (planned in Stage 5):** two-column `QSplitter` dialog
  with live preview (`Fit` / `1:1 pixel-perfect`), page turning, cover/text toggle, and sample vs.
  current book rendering.
- **Global defaults for all books (planned in Stage 5):** save conversion settings directly as
  global defaults (excluding debug options), prioritize global XTC settings over stale per-book
  overrides, and surgically clear per-book `xtc_*` keys.
- **English-only UI** with clean, compact layout.

## Inspiration & Alternatives

Before starting this project from scratch, two excellent open-source tools were analyzed as
inspiration and architectural references (no code or binaries were copied from either):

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

## CLI Tools (Available Now)

### Verify an XTC or XTCH file

```bash
python3 tools/verify_xtc.py path/to/book.xtc
python3 tools/verify_xtc.py path/to/book.xtch --json --verbose
```

Validates container header (`0x0100`, LE, flags, offsets), metadata (UTF-8 validity, NUL padding,
`coverPage`, `chapterCount`, reserved bytes), chapters (1-based ranges, reserved bytes), page index
contiguity, 22-byte XTG/XTH headers (`uint32 dataSize`), and exact file length.

### Inspect metadata or extract pages as PNG

```bash
python3 tools/extract_xtc.py path/to/book.xtc --info
python3 tools/extract_xtc.py path/to/book.xtch -o extracted/ -p 1-5,10
```

## Development

### Run tests and linter

```bash
python3 -m pytest -v
ruff check plugin tools tests
```

### Roadmap

1. **Stage 1 (`feat/foundation-and-encoder`)** — Project setup, GPLv3 license, architecture docs,
   constants, orientation model, streaming XTC/XTCH encoder, verifier/extractor tools, unit tests.
2. **Stage 2 (`feat/crengine-ng-wasm`)** — Reproducible Docker + Emscripten build of the latest
   official `crengine-ng` with `.pattern` hyphenation dictionaries and Node.js integration tests.
3. **Stage 3 (`feat/calibre-mvp-pipeline`)** — Ephemeral `127.0.0.1:0` HTTP bridge to Qt WebEngine,
   `OEBBook` packager, font manager, MVP Calibre plugin `.zip`, and headless `ebook-convert`.
4. **Stage 4 (`feat/image-pipeline-and-overlays`)** — Dithering modes, status/progress bar with
   chapter ticks, cover handling, dark mode, and full orientation support.
5. **Stage 5 (`feat/gui-live-preview-and-globals`)** — Unified `QSplitter` settings + live preview
   window, two-tier preview cache, and global defaults / per-book `xtc_*` reset.
6. **Stage 6 (`feat/ci-and-release`)** — GitHub Actions CI, reproducible WASM build workflow,
   benchmarks, and release polish.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full technical design and binary format
specification.

## License

Licensed under **GPL-3.0-or-later**. See [LICENSE](LICENSE) and
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
