# calibre-xtc-crengine

A Calibre plugin that converts ebooks to XTC (1-bit) and XTCH (2-bit grayscale) for Xteink X3 and X4 e-readers. Pages are rendered by crengine-ng compiled to WebAssembly inside Calibre's built-in Qt WebEngine, so the same zip works on Windows, macOS, and Linux with no native binaries to install.

![Calibre XTC Output settings and 1:1 live preview with footnotes](docs/images/preview-gui.png)

## Install

### Quick install (recommended)

1. Download `calibre-xtc-crengine.zip` from [GitHub Releases](https://github.com/RomanFrom710/calibre-xtc-crengine/releases/latest) ([direct download](https://github.com/RomanFrom710/calibre-xtc-crengine/releases/latest/download/calibre-xtc-crengine.zip)).
2. Open Calibre and go to Preferences -> Plugins -> Load plugin from file.
3. Pick the downloaded zip file and restart Calibre.

Or install it from the command line:

```bash
calibre-customize -a calibre-xtc-crengine.zip
```

Requires Calibre 6.0 or newer.

### Build from source

```bash
python3 build_plugin.py
calibre-customize -a calibre-xtc-crengine.zip
```

## Features

- One XTC output format with a mode switch between 1-bit XTC and 2-bit grayscale XTCH (4 levels), following the crengine-ng v0x0100 format with 1-based chapter ranges.
- Presets for Xteink X3 (528x792), Xteink X4 (480x800), and custom sizes from 64 to 4096 px, in portrait or landscape orientations.
- crengine-ng layout controls: five built-in Latin/Cyrillic fonts (Literata, Source Serif 4, Bitter Pro, IBM Plex Sans, DejaVu Serif) pinned at the top of the selector, plus installed system fonts and custom TTF/OTF/TTC files, size, weight, gamma, line spacing, margins, alignment, and TeX hyphenation dictionaries (Russian, English US/GB, Russian+English, Ukrainian, German, French, Spanish, Polish, Italian).
- Footnote placement: bottom of page, inline in brackets, block after paragraph, or off (end of book), with automatic endnote detection, TOC cleanup, a Jump to example preview button, and a warning if the longest footnote may overflow a bottom-of-page layout.
- Dithering options (with hover descriptions), dark mode (including the status bar), cover as the first page, optional CSS cleanup, and a configurable progress bar with Auto height and chapter ticks.
- Split conversion window with grouped settings on the left and a live preview on the right (1:1 or Fit zoom, page and chapter navigation, cover/text toggle, and sample text or Current Book — live book preview requires the book to have an EPUB format in Calibre, while conversion itself works from any Calibre input format).
- Save current settings as global defaults for all books right from the conversion dialog (debug options excluded), plus options to ignore or clear old per-book XTC overrides.

## Usage

### GUI

1. Select a book and click Convert books.
2. Set Output format to XTC (top right).
3. Open XTC Output on the left sidebar to adjust layout, pick xtc or xtch mode, and check the live preview. Live preview of the current book requires an EPUB format; otherwise it falls back to the built-in sample text, though conversion still supports any format.
4. Click Save current settings as global defaults if you want the same setup for future conversions.

### Command line

```bash
# Xteink X4, 1-bit XTC, Russian + English hyphenation
ebook-convert input.epub output_x4.xtc \
  --xtc-device=xteink-x4 \
  --xtc-output-mode=xtc \
  --xtc-hyphenation=ru-ru,en-us

# Xteink X3, 2-bit grayscale XTCH, landscape, dark mode
ebook-convert input.fb2 output_x3.xtc \
  --xtc-device=xteink-x3 \
  --xtc-output-mode=xtch \
  --xtc-orientation=landscape-right \
  --xtc-dark-mode
```

### Inspecting output files

```bash
python3 tools/verify_xtc.py output_x4.xtc --verbose
python3 tools/extract_xtc.py output_x3.xtc -o extracted/ -p 1-5,10
```

## Inspiration

This plugin was written from scratch after looking at two existing open-source tools (no code or binaries were copied from either):

- [bigbag/epub-to-xtc-converter](https://github.com/bigbag/epub-to-xtc-converter) showed how well CREngine WASM, live preview, X3/X4 presets, and XTCH work together. Because it is a standalone web app, it cannot read arbitrary Calibre formats, reuse library metadata or covers, run batch jobs via ebook-convert, or store global defaults inside Calibre. Its WASM build also uses an older CoolReader revision without real hyphenation pattern files, and it uses a non-OSI license.
- [thirteen37/calibre-xtc](https://github.com/thirteen37/calibre-xtc) was a helpful reference for Calibre OutputFormatPlugin wiring, orientation handling, and file verification. It relies on Qt WebEngine HTML scrolling instead of CREngine (slower, no hyphenation or footnotes, rougher font handling), lacks an X3 preset and 2-bit XTCH mode, and has no live preview or one-click global defaults.

## Development

```bash
python3 -m pytest -v
ruff check plugin tools tests build_plugin.py
node tests/test_wasm_node.mjs
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and binary format notes, and [wasm-build/README.md](wasm-build/README.md) if you want to rebuild the WASM module from crengine-ng 0.9.15.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
