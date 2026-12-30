#!/usr/bin/env python3
"""Strict format validator for XTC (1-bit XTG) and XTCH (2-bit XTH) files.

Validates against the official crengine-ng v0x0100 little-endian specification
with 1-based chapter page ranges for Xteink device compatibility.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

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
    NO_COVER_PAGE,
    OFFICIAL_VERSION,
    PAGE_HEADER_SIZE,
    PAGE_HEADER_STRUCT,
    PAGE_INDEX_ENTRY_SIZE,
    PAGE_INDEX_STRUCT,
    PUBLISHER_FIELD_SIZE,
    TITLE_FIELD_SIZE,
    VALID_READ_DIRECTIONS,
    XTC_MAGIC,
    XTCH_MAGIC,
    XTG_MAGIC,
    XTH_MAGIC,
    xtg_data_size,
    xth_data_size,
)

LEGACY_SAMPLE_VERSION = 0x0001


@dataclass(frozen=True)
class XTCHeader:
    """Parsed 56-byte XTC/XTCH container header."""

    magic: int
    version: int
    page_count: int
    read_direction: int
    has_metadata: int
    has_thumbnails: int
    has_chapters: int
    current_page: int
    metadata_offset: int
    index_offset: int
    data_offset: int
    thumb_offset: int
    chapter_offset: int


@dataclass(frozen=True)
class XTCMetadata:
    """Parsed 256-byte XTC metadata section."""

    title: str
    author: str
    publisher: str
    language: str
    create_time: int
    cover_page: int
    chapter_count: int
    reserved: int


@dataclass(frozen=True)
class ChapterInfo:
    """Parsed 96-byte chapter entry (1-based start_page/end_page as stored on disk)."""

    title: str
    start_page: int
    end_page: int


@dataclass(frozen=True)
class PageIndexEntry:
    """Parsed 16-byte page index entry."""

    offset: int
    size: int
    width: int
    height: int


@dataclass
class VerificationResult:
    """Full validation report returned by XTCVerifier.verify()."""

    valid: bool
    format_name: str = "unknown"
    file_size: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    header: XTCHeader | None = None
    metadata: XTCMetadata | None = None
    chapters: list[ChapterInfo] = field(default_factory=list)
    page_index: list[PageIndexEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        """Serialize report to a JSON-friendly dictionary."""
        return {
            "valid": self.valid,
            "format": self.format_name,
            "file_size": self.file_size,
            "errors": self.errors,
            "warnings": self.warnings,
            "header": asdict(self.header) if self.header else None,
            "metadata": asdict(self.metadata) if self.metadata else None,
            "chapter_count": len(self.chapters),
            "page_count": len(self.page_index),
        }


def _decode_fixed_utf8(
    raw: bytes,
    field_name: str,
    errors: list[str],
) -> str:
    """Validate NUL-terminated, zero-padded UTF-8 fixed field and return decoded text."""
    nul_idx = raw.find(b"\x00")
    if nul_idx == -1:
        errors.append(f"{field_name}: missing NUL terminator in {len(raw)}-byte field")
        text_bytes = raw
    else:
        text_bytes = raw[:nul_idx]
        if any(b != 0 for b in raw[nul_idx:]):
            errors.append(f"{field_name}: non-zero padding byte after NUL terminator")

    try:
        return text_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        errors.append(f"{field_name}: invalid UTF-8 bytes ({exc})")
        return text_bytes.decode("utf-8", errors="replace")


class XTCVerifier:
    """Validates XTC/XTCH containers for structural and specification compliance."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def verify(self) -> VerificationResult:
        """Validate the file and return a VerificationResult."""
        result = VerificationResult(valid=False)

        try:
            data = self.path.read_bytes()
        except OSError as exc:
            result.errors.append(f"Failed to read file: {exc}")
            return result

        result.file_size = len(data)
        if result.file_size < HEADER_SIZE:
            result.errors.append(
                f"File too small for {HEADER_SIZE}-byte header: {result.file_size} bytes"
            )
            return result

        header = XTCHeader(*HEADER_STRUCT.unpack_from(data, 0))
        result.header = header

        if header.magic == XTC_MAGIC:
            result.format_name = "xtc"
            expected_page_magic = XTG_MAGIC
            is_xtch = False
        elif header.magic == XTCH_MAGIC:
            result.format_name = "xtch"
            expected_page_magic = XTH_MAGIC
            is_xtch = True
        else:
            result.errors.append(
                f"Invalid container magic: 0x{header.magic:08X} "
                f"(expected 0x{XTC_MAGIC:08X} or 0x{XTCH_MAGIC:08X})"
            )
            return result

        if header.version == LEGACY_SAMPLE_VERSION:
            result.warnings.append(
                "Non-standard version 0x0001 detected; official specification uses 0x0100"
            )
        elif header.version != OFFICIAL_VERSION:
            result.errors.append(
                f"Unsupported container version: 0x{header.version:04X} "
                f"(expected 0x{OFFICIAL_VERSION:04X})"
            )

        if header.page_count == 0:
            result.errors.append("Header pageCount must be > 0")
            return result

        if header.read_direction not in VALID_READ_DIRECTIONS:
            result.errors.append(f"Invalid readDirection: {header.read_direction}")

        for flag_name, flag_val in (
            ("hasMetadata", header.has_metadata),
            ("hasThumbnails", header.has_thumbnails),
            ("hasChapters", header.has_chapters),
        ):
            if flag_val not in (0, 1):
                result.errors.append(f"Header {flag_name} must be 0 or 1, got {flag_val}")

        # Validate metadata section
        chapter_count_hint: int | None = None
        if header.has_metadata == 1:
            if header.metadata_offset < HEADER_SIZE or (
                header.metadata_offset + METADATA_SIZE > result.file_size
            ):
                result.errors.append(
                    f"metadataOffset {header.metadata_offset} out of bounds for "
                    f"{METADATA_SIZE}-byte block in {result.file_size}-byte file"
                )
            else:
                result.metadata = self._verify_metadata(data, header, result.errors)
                chapter_count_hint = result.metadata.chapter_count

        # Validate chapters section
        if header.has_chapters == 1:
            self._verify_chapters(data, header, chapter_count_hint, result)
        elif chapter_count_hint not in (None, 0):
            result.errors.append(
                f"hasChapters is 0 but metadata chapterCount is {chapter_count_hint}"
            )

        # Validate page index table
        index_table_size = header.page_count * PAGE_INDEX_ENTRY_SIZE
        if header.index_offset < HEADER_SIZE or (
            header.index_offset + index_table_size > result.file_size
        ):
            result.errors.append(
                f"Page index table [{header.index_offset}, "
                f"{header.index_offset + index_table_size}) out of bounds"
            )
            return result

        if header.data_offset > result.file_size:
            result.errors.append(
                f"dataOffset {header.data_offset} exceeds file size {result.file_size}"
            )
            return result

        expected_offset = header.data_offset
        for page_idx in range(header.page_count):
            entry_pos = header.index_offset + page_idx * PAGE_INDEX_ENTRY_SIZE
            entry = PageIndexEntry(*PAGE_INDEX_STRUCT.unpack_from(data, entry_pos))
            result.page_index.append(entry)

            if entry.offset != expected_offset:
                result.errors.append(
                    f"Page {page_idx}: non-contiguous offset {entry.offset} "
                    f"(expected {expected_offset})"
                )
            if entry.width == 0 or entry.height == 0:
                result.errors.append(
                    f"Page {page_idx}: invalid dimensions {entry.width}x{entry.height}"
                )
            if entry.size < PAGE_HEADER_SIZE:
                result.errors.append(
                    f"Page {page_idx}: size {entry.size} smaller than "
                    f"{PAGE_HEADER_SIZE}-byte page header"
                )
            elif entry.offset + entry.size > result.file_size:
                result.errors.append(
                    f"Page {page_idx}: blob [{entry.offset}, {entry.offset + entry.size}) "
                    f"exceeds file size {result.file_size}"
                )
            else:
                self._verify_page_header(
                    data, page_idx, entry, expected_page_magic, is_xtch, result.errors
                )

            expected_offset = entry.offset + entry.size

        if header.has_thumbnails == 0 and expected_offset != result.file_size:
            result.errors.append(
                f"Trailing or missing bytes: page data ends at {expected_offset}, "
                f"file size is {result.file_size}"
            )

        result.valid = not result.errors
        return result

    def _verify_metadata(
        self,
        data: bytes,
        header: XTCHeader,
        errors: list[str],
    ) -> XTCMetadata:
        pos = header.metadata_offset
        title = _decode_fixed_utf8(data[pos : pos + TITLE_FIELD_SIZE], "metadata.title", errors)
        pos += TITLE_FIELD_SIZE
        author = _decode_fixed_utf8(data[pos : pos + AUTHOR_FIELD_SIZE], "metadata.author", errors)
        pos += AUTHOR_FIELD_SIZE
        publisher = _decode_fixed_utf8(
            data[pos : pos + PUBLISHER_FIELD_SIZE], "metadata.publisher", errors
        )
        pos += PUBLISHER_FIELD_SIZE
        language = _decode_fixed_utf8(
            data[pos : pos + LANGUAGE_FIELD_SIZE], "metadata.language", errors
        )
        pos += LANGUAGE_FIELD_SIZE
        create_time, cover_page, chapter_count, reserved = META_TAIL_STRUCT.unpack_from(data, pos)

        if cover_page != NO_COVER_PAGE and cover_page >= header.page_count:
            errors.append(
                f"metadata.coverPage {cover_page} out of range "
                f"(expected 0..{header.page_count - 1} or 0xFFFF)"
            )
        if reserved != 0:
            errors.append(f"metadata.reserved must be 0, got 0x{reserved:016X}")

        return XTCMetadata(
            title=title,
            author=author,
            publisher=publisher,
            language=language,
            create_time=create_time,
            cover_page=cover_page,
            chapter_count=chapter_count,
            reserved=reserved,
        )

    def _verify_chapters(
        self,
        data: bytes,
        header: XTCHeader,
        chapter_count_hint: int | None,
        result: VerificationResult,
    ) -> None:
        if header.chapter_offset < HEADER_SIZE or header.chapter_offset >= result.file_size:
            result.errors.append(
                f"chapterOffset {header.chapter_offset} out of bounds for "
                f"{result.file_size}-byte file"
            )
            return

        if chapter_count_hint is not None:
            chapter_count = chapter_count_hint
            if chapter_count == 0:
                result.errors.append("hasChapters is 1 but metadata chapterCount is 0")
                return
        else:
            if header.index_offset <= header.chapter_offset:
                result.errors.append(
                    "Cannot infer chapter count without metadata when indexOffset <= chapterOffset"
                )
                return
            span = header.index_offset - header.chapter_offset
            if span % CHAPTER_ENTRY_SIZE != 0:
                result.errors.append(
                    f"Chapter region size {span} is not a multiple of {CHAPTER_ENTRY_SIZE}"
                )
                return
            chapter_count = span // CHAPTER_ENTRY_SIZE

        end_pos = header.chapter_offset + chapter_count * CHAPTER_ENTRY_SIZE
        if end_pos > result.file_size:
            result.errors.append(
                f"Chapter table [{header.chapter_offset}, {end_pos}) exceeds file size "
                f"{result.file_size}"
            )
            return

        for idx in range(chapter_count):
            pos = header.chapter_offset + idx * CHAPTER_ENTRY_SIZE
            title = _decode_fixed_utf8(
                data[pos : pos + CHAPTER_TITLE_FIELD_SIZE],
                f"chapter[{idx}].title",
                result.errors,
            )
            start_page, end_page, reserved = CHAPTER_TAIL_STRUCT.unpack_from(
                data, pos + CHAPTER_TITLE_FIELD_SIZE
            )
            if reserved != b"\x00" * 12:
                result.errors.append(f"chapter[{idx}].reserved bytes must all be zero")
            if start_page < 1 or start_page > header.page_count:
                result.errors.append(
                    f"chapter[{idx}].startPage {start_page} out of 1-based range "
                    f"[1, {header.page_count}]"
                )
            if end_page < start_page or end_page > header.page_count:
                result.errors.append(
                    f"chapter[{idx}].endPage {end_page} invalid for startPage={start_page}, "
                    f"pageCount={header.page_count}"
                )
            result.chapters.append(
                ChapterInfo(title=title, start_page=start_page, end_page=end_page)
            )

    def _verify_page_header(
        self,
        data: bytes,
        page_idx: int,
        entry: PageIndexEntry,
        expected_magic: int,
        is_xtch: bool,
        errors: list[str],
    ) -> None:
        magic, width, height, color_mode, compression, data_size, _md5 = (
            PAGE_HEADER_STRUCT.unpack_from(data, entry.offset)
        )
        if magic != expected_magic:
            errors.append(
                f"Page {page_idx}: magic 0x{magic:08X} does not match expected "
                f"0x{expected_magic:08X}"
            )
        if width != entry.width or height != entry.height:
            errors.append(
                f"Page {page_idx}: header dimensions {width}x{height} != "
                f"index dimensions {entry.width}x{entry.height}"
            )
        if color_mode != 0:
            errors.append(f"Page {page_idx}: unsupported colorMode={color_mode}")
        if compression != 0:
            errors.append(f"Page {page_idx}: unsupported compression={compression}")

        expected_bitmap = xth_data_size(width, height) if is_xtch else xtg_data_size(width, height)
        if data_size != expected_bitmap:
            errors.append(
                f"Page {page_idx}: dataSize={data_size}, expected {expected_bitmap} "
                f"for {width}x{height}"
            )
        if PAGE_HEADER_SIZE + data_size != entry.size:
            errors.append(
                f"Page {page_idx}: index size {entry.size} != header + dataSize "
                f"({PAGE_HEADER_SIZE + data_size})"
            )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate an XTC or XTCH e-book file.")
    parser.add_argument("file", help="Path to the .xtc or .xtch file")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--verbose", action="store_true", help="Print metadata and chapter details")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    result = XTCVerifier(args.file).verify()

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        status = "VALID" if result.valid else "INVALID"
        print(f"{status}: {args.file} ({result.format_name.upper()}, {result.file_size} bytes)")
        if args.verbose and result.header:
            print(
                f"  Version: 0x{result.header.version:04X}, "
                f"Pages: {result.header.page_count}, "
                f"Chapters: {len(result.chapters)}"
            )
            if result.metadata:
                print(f"  Title: {result.metadata.title}")
                print(f"  Author: {result.metadata.author}")
                print(f"  Publisher: {result.metadata.publisher}")
                print(f"  Language: {result.metadata.language}")
                print(f"  Cover page: {result.metadata.cover_page}")
            for i, ch in enumerate(result.chapters):
                print(f"  Chapter {i + 1}: {ch.title!r} (pages {ch.start_page}-{ch.end_page})")
        for warning in result.warnings:
            print(f"  WARNING: {warning}")
        for error in result.errors:
            print(f"  ERROR: {error}")

    return 0 if result.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
