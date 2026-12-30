#!/usr/bin/env python3
"""Inspect metadata/TOC and extract PNG page images from XTC or XTCH files."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plugin.xtc_encoder import (
    AUTHOR_FIELD_SIZE,
    CHAPTER_ENTRY_SIZE,
    CHAPTER_TAIL_STRUCT,
    CHAPTER_TITLE_FIELD_SIZE,
    HEADER_SIZE,
    HEADER_STRUCT,
    LANGUAGE_FIELD_SIZE,
    META_TAIL_STRUCT,
    METADATA_SIZE,
    PAGE_HEADER_SIZE,
    PAGE_HEADER_STRUCT,
    PAGE_INDEX_ENTRY_SIZE,
    PAGE_INDEX_STRUCT,
    PUBLISHER_FIELD_SIZE,
    TITLE_FIELD_SIZE,
    XTC_MAGIC,
    XTCH_MAGIC,
    XTG_MAGIC,
    XTH_MAGIC,
    xtg_data_size,
    xth_data_size,
)
from tools.verify_xtc import ChapterInfo, PageIndexEntry, XTCHeader, XTCMetadata


def _read_c_str(raw: bytes) -> str:
    nul = raw.find(b"\x00")
    chunk = raw if nul == -1 else raw[:nul]
    return chunk.decode("utf-8", errors="replace")


def decode_xtg_bitmap(width: int, height: int, bitmap: bytes) -> Image.Image:
    """Decode a 1-bit row-major XTG bitmap into a Pillow mode '1' image."""
    expected = xtg_data_size(width, height)
    if len(bitmap) != expected:
        raise ValueError(f"XTG bitmap length {len(bitmap)} != expected {expected}")
    return Image.frombytes("1", (width, height), bitmap)


def decode_xth_bitmap(width: int, height: int, bitmap: bytes) -> Image.Image:
    """Decode a 2-bit column-major right-to-left XTH bitmap into a mode 'L' image.

    Reverses the official crengine-ng / CrossPoint XTH mapping:
      0 (bit1=0, bit2=0) -> 255 (White)
      1 (bit1=0, bit2=1) ->  85 (Dark Gray)
      2 (bit1=1, bit2=0) -> 170 (Light Gray)
      3 (bit1=1, bit2=1) ->   0 (Black)
    """
    expected = xth_data_size(width, height)
    if len(bitmap) != expected:
        raise ValueError(f"XTH bitmap length {len(bitmap)} != expected {expected}")

    plane_size = expected // 2
    plane1 = bitmap[:plane_size]
    plane2 = bitmap[plane_size:]

    # Each plane is stored rotated 90 deg CCW: size (height, width).
    mask1 = Image.frombytes("1", (height, width), plane1)
    mask2 = Image.frombytes("1", (height, width), plane2)

    img_white = Image.new("L", (height, width), 255)
    img_light = Image.new("L", (height, width), 170)
    img_dark = Image.new("L", (height, width), 85)
    img_black = Image.new("L", (height, width), 0)

    # Select gray value from (bit1, bit2) in C code without Python loops.
    when_bit2_0 = Image.composite(img_light, img_white, mask1)
    when_bit2_1 = Image.composite(img_black, img_dark, mask1)
    rotated = Image.composite(when_bit2_1, when_bit2_0, mask2)

    return rotated.transpose(Image.Transpose.ROTATE_270)


class XTCReader:
    """Random-access reader for XTC and XTCH container files."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._fp = self.path.open("rb")
        try:
            self._load_structure()
        except Exception:
            self._fp.close()
            raise

    def __enter__(self) -> XTCReader:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying file handle."""
        if not self._fp.closed:
            self._fp.close()

    def _load_structure(self) -> None:
        header_bytes = self._fp.read(HEADER_SIZE)
        if len(header_bytes) != HEADER_SIZE:
            raise ValueError(f"File too short for {HEADER_SIZE}-byte header")

        self.header = XTCHeader(*HEADER_STRUCT.unpack(header_bytes))
        if self.header.magic == XTC_MAGIC:
            self.format_name = "xtc"
        elif self.header.magic == XTCH_MAGIC:
            self.format_name = "xtch"
        else:
            raise ValueError(f"Unknown container magic: 0x{self.header.magic:08X}")

        self.metadata: XTCMetadata | None = None
        if self.header.has_metadata == 1:
            self._fp.seek(self.header.metadata_offset)
            raw_meta = self._fp.read(METADATA_SIZE)
            if len(raw_meta) != METADATA_SIZE:
                raise ValueError("Truncated metadata section")
            pos = 0
            title = _read_c_str(raw_meta[pos : pos + TITLE_FIELD_SIZE])
            pos += TITLE_FIELD_SIZE
            author = _read_c_str(raw_meta[pos : pos + AUTHOR_FIELD_SIZE])
            pos += AUTHOR_FIELD_SIZE
            publisher = _read_c_str(raw_meta[pos : pos + PUBLISHER_FIELD_SIZE])
            pos += PUBLISHER_FIELD_SIZE
            language = _read_c_str(raw_meta[pos : pos + LANGUAGE_FIELD_SIZE])
            pos += LANGUAGE_FIELD_SIZE
            create_time, cover_page, chapter_count, reserved = META_TAIL_STRUCT.unpack_from(
                raw_meta, pos
            )
            self.metadata = XTCMetadata(
                title=title,
                author=author,
                publisher=publisher,
                language=language,
                create_time=create_time,
                cover_page=cover_page,
                chapter_count=chapter_count,
                reserved=reserved,
            )

        self.chapters: list[ChapterInfo] = []
        if self.header.has_chapters == 1:
            if self.metadata is not None:
                count = self.metadata.chapter_count
            else:
                span = self.header.index_offset - self.header.chapter_offset
                count = span // CHAPTER_ENTRY_SIZE
            self._fp.seek(self.header.chapter_offset)
            for _ in range(count):
                raw_ch = self._fp.read(CHAPTER_ENTRY_SIZE)
                if len(raw_ch) != CHAPTER_ENTRY_SIZE:
                    raise ValueError("Truncated chapter section")
                title = _read_c_str(raw_ch[:CHAPTER_TITLE_FIELD_SIZE])
                start_page, end_page, _reserved = CHAPTER_TAIL_STRUCT.unpack_from(
                    raw_ch, CHAPTER_TITLE_FIELD_SIZE
                )
                self.chapters.append(
                    ChapterInfo(title=title, start_page=start_page, end_page=end_page)
                )

        self.page_index: list[PageIndexEntry] = []
        self._fp.seek(self.header.index_offset)
        for _ in range(self.header.page_count):
            raw_entry = self._fp.read(PAGE_INDEX_ENTRY_SIZE)
            if len(raw_entry) != PAGE_INDEX_ENTRY_SIZE:
                raise ValueError("Truncated page index table")
            self.page_index.append(PageIndexEntry(*PAGE_INDEX_STRUCT.unpack(raw_entry)))

    @property
    def page_count(self) -> int:
        """Return the total number of pages in the container."""
        return self.header.page_count

    def get_page_image(self, index: int) -> Image.Image:
        """Decode the 0-based page at index into a Pillow Image ('1' for XTG, 'L' for XTH)."""
        if not (0 <= index < self.header.page_count):
            raise IndexError(f"Page index {index} out of range [0, {self.header.page_count - 1}]")

        entry = self.page_index[index]
        self._fp.seek(entry.offset)
        raw_header = self._fp.read(PAGE_HEADER_SIZE)
        if len(raw_header) != PAGE_HEADER_SIZE:
            raise ValueError(f"Truncated page header for page {index}")

        magic, width, height, color_mode, compression, data_size, _md5 = PAGE_HEADER_STRUCT.unpack(
            raw_header
        )
        if color_mode != 0 or compression != 0:
            raise ValueError(
                f"Unsupported page encoding for page {index}: "
                f"colorMode={color_mode}, compression={compression}"
            )
        bitmap = self._fp.read(data_size)
        if len(bitmap) != data_size:
            raise ValueError(f"Truncated page bitmap for page {index}")

        if magic == XTG_MAGIC:
            return decode_xtg_bitmap(width, height, bitmap)
        if magic == XTH_MAGIC:
            return decode_xth_bitmap(width, height, bitmap)
        raise ValueError(f"Unknown page magic 0x{magic:08X} for page {index}")


def parse_page_spec(spec: str, page_count: int) -> list[int]:
    """Parse a 1-based page selection like '1-5,10' into sorted 0-based indices."""
    indices: set[int] = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start_str, end_str = token.split("-", 1)
            start = int(start_str.strip())
            end = int(end_str.strip())
            if start < 1 or end < start or end > page_count:
                raise ValueError(f"Page range {token!r} out of bounds [1, {page_count}]")
            indices.update(range(start - 1, end))
        else:
            page = int(token)
            if page < 1 or page > page_count:
                raise ValueError(f"Page {page} out of bounds [1, {page_count}]")
            indices.add(page - 1)
    return sorted(indices)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect or extract PNG pages from XTC/XTCH.")
    parser.add_argument("file", help="Path to the .xtc or .xtch file")
    parser.add_argument("--info", action="store_true", help="Print container metadata and TOC")
    parser.add_argument("-o", "--output", help="Directory to save extracted PNG pages")
    parser.add_argument("-p", "--pages", help="1-based page range spec, e.g. '1-5,10'")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if not args.info and not args.output:
        args.info = True

    with XTCReader(args.file) as reader:
        if args.info:
            print(f"File: {args.file}")
            print(f"Format: {reader.format_name.upper()} (version 0x{reader.header.version:04X})")
            print(f"Pages: {reader.page_count}")
            if reader.page_index:
                first = reader.page_index[0]
                print(f"First page size: {first.width}x{first.height}")
            if reader.metadata:
                print(f"Title: {reader.metadata.title}")
                print(f"Author: {reader.metadata.author}")
                print(f"Publisher: {reader.metadata.publisher}")
                print(f"Language: {reader.metadata.language}")
                print(f"Cover page: {reader.metadata.cover_page}")
            if reader.chapters:
                print(f"Chapters ({len(reader.chapters)}):")
                for i, ch in enumerate(reader.chapters):
                    print(f"  {i + 1}. {ch.title} (pages {ch.start_page}-{ch.end_page})")

        if args.output:
            out_dir = Path(args.output)
            out_dir.mkdir(parents=True, exist_ok=True)
            indices = (
                parse_page_spec(args.pages, reader.page_count)
                if args.pages
                else list(range(reader.page_count))
            )
            digits = max(4, len(str(reader.page_count)))
            for idx in indices:
                img = reader.get_page_image(idx)
                out_path = out_dir / f"page_{idx + 1:0{digits}d}.png"
                img.save(out_path)
            print(f"Extracted {len(indices)} page(s) to {out_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
