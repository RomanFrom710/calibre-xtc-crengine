"""Strict streaming binary encoder for XTC (1-bit XTG) and XTCH (2-bit XTH).

Implements the official crengine-ng v0x0100 little-endian specification with:
- 22-byte XTG/XTH headers containing a uint32 dataSize field at offset 0x0A
- UTF-8 strings truncated strictly at character boundaries with trailing NUL
- 1-based chapter page ranges on disk (0-based internally)
- Fast C-level bitmap packing via Pillow (no per-pixel Python loops)
- Constant-memory page streaming via an unlinked temporary file
"""

from __future__ import annotations

import shutil
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from PIL import Image

from .constants import OUTPUT_MODES

# Magic identifiers (little-endian uint32)
XTC_MAGIC = 0x00435458   # "XTC\0" (1-bit monochrome container)
XTCH_MAGIC = 0x48435458  # "XTCH"   (2-bit grayscale container)
XTG_MAGIC = 0x00475458   # "XTG\0" (1-bit page image)
XTH_MAGIC = 0x00485458   # "XTH\0" (2-bit page image)

OFFICIAL_VERSION = 0x0100
NO_COVER_PAGE = 0xFFFF
MAX_PAGES = 0xFFFF

READ_DIR_LTR = 0
READ_DIR_RTL = 1
READ_DIR_TTB = 2
VALID_READ_DIRECTIONS = (READ_DIR_LTR, READ_DIR_RTL, READ_DIR_TTB)

# Section sizes
HEADER_SIZE = 56
METADATA_SIZE = 256
CHAPTER_ENTRY_SIZE = 96
PAGE_INDEX_ENTRY_SIZE = 16
PAGE_HEADER_SIZE = 22

# Fixed-width UTF-8 string field sizes
TITLE_FIELD_SIZE = 128
AUTHOR_FIELD_SIZE = 64
PUBLISHER_FIELD_SIZE = 32
LANGUAGE_FIELD_SIZE = 16
CHAPTER_TITLE_FIELD_SIZE = 80

# Little-endian binary layouts
HEADER_STRUCT = struct.Struct("<IHHBBBBIQQQQQ")
META_TAIL_STRUCT = struct.Struct("<IHHQ")
CHAPTER_TAIL_STRUCT = struct.Struct("<HH12s")
PAGE_INDEX_STRUCT = struct.Struct("<QIHH")
PAGE_HEADER_STRUCT = struct.Struct("<IHHBBIQ")

assert HEADER_STRUCT.size == HEADER_SIZE
assert (
    TITLE_FIELD_SIZE + AUTHOR_FIELD_SIZE + PUBLISHER_FIELD_SIZE + LANGUAGE_FIELD_SIZE
    + META_TAIL_STRUCT.size
) == METADATA_SIZE
assert CHAPTER_TITLE_FIELD_SIZE + CHAPTER_TAIL_STRUCT.size == CHAPTER_ENTRY_SIZE
assert PAGE_INDEX_STRUCT.size == PAGE_INDEX_ENTRY_SIZE
assert PAGE_HEADER_STRUCT.size == PAGE_HEADER_SIZE

# Official crengine-ng / CrossPoint XTH 2-bit grayscale mapping:
#   gray >= 192       -> level 0 (0b00): White      (bit1=0, bit2=0)
#   64 <= gray < 128  -> level 1 (0b01): Dark Gray  (bit1=0, bit2=1)
#   128 <= gray < 192 -> level 2 (0b10): Light Gray (bit1=1, bit2=0)
#   gray < 64         -> level 3 (0b11): Black      (bit1=1, bit2=1)
_XTH_PLANE1_LUT: list[int] = [255 if (v < 64 or 128 <= v < 192) else 0 for v in range(256)]
_XTH_PLANE2_LUT: list[int] = [255 if v < 128 else 0 for v in range(256)]
_MONO_LUT: list[int] = [255 if v >= 128 else 0 for v in range(256)]

_COPY_CHUNK_SIZE = 1024 * 1024  # 1 MiB


@dataclass
class BookMetadata:
    """Metadata written into the 256-byte XTC metadata section."""

    title: str = ""
    author: str = ""
    publisher: str = ""
    language: str = ""
    create_time: int | None = None
    cover_page: int | None = None  # 0-based page index, or None for 0xFFFF


@dataclass(frozen=True)
class ChapterEntry:
    """Chapter TOC entry using 0-based inclusive page indices internally."""

    title: str
    start_page: int
    end_page: int


def encode_utf8_fixed(text: str, field_size: int) -> bytes:
    """Encode text as NUL-terminated, zero-padded UTF-8 of exact field_size bytes.

    Truncates strictly at Unicode codepoint boundaries so multi-byte characters
    are never split and at least one trailing NUL byte is always present.
    """
    if field_size <= 0:
        raise ValueError(f"field_size must be positive, got {field_size}")
    if not text:
        return b"\x00" * field_size

    max_bytes = field_size - 1
    encoded = text.encode("utf-8")
    if len(encoded) > max_bytes:
        # Walk codepoints rather than slicing raw UTF-8 bytes.
        out = bytearray()
        for ch in text:
            ch_bytes = ch.encode("utf-8")
            if len(out) + len(ch_bytes) > max_bytes:
                break
            out.extend(ch_bytes)
        encoded = bytes(out)

    return encoded.ljust(field_size, b"\x00")


def xtg_data_size(width: int, height: int) -> int:
    """Return expected 1-bit XTG bitmap payload size in bytes."""
    return ((width + 7) // 8) * height


def xth_data_size(width: int, height: int) -> int:
    """Return expected 2-bit XTH bitmap payload size in bytes (both planes)."""
    return width * ((height + 7) // 8) * 2


def encode_xtg_bitmap(img: Image.Image) -> tuple[int, int, bytes]:
    """Pack an image into 1-bit row-major XTG bitmap bytes (0=black, 1=white)."""
    if img.width <= 0 or img.height <= 0:
        raise ValueError(f"Image dimensions must be positive, got {img.width}x{img.height}")

    if img.mode != "1":
        gray = img if img.mode == "L" else img.convert("L")
        mono = gray.point(_MONO_LUT, mode="1")
    else:
        mono = img

    bitmap = mono.tobytes()
    expected = xtg_data_size(img.width, img.height)
    if len(bitmap) != expected:
        raise RuntimeError(f"Unexpected XTG bitmap size: got {len(bitmap)}, expected {expected}")
    return img.width, img.height, bitmap


def encode_xtg_page(img: Image.Image) -> tuple[int, int, bytes]:
    """Encode an image into a full XTG page blob (22-byte header + 1-bit bitmap)."""
    width, height, bitmap = encode_xtg_bitmap(img)
    header = PAGE_HEADER_STRUCT.pack(XTG_MAGIC, width, height, 0, 0, len(bitmap), 0)
    return width, height, header + bitmap


def encode_xth_bitmap(img: Image.Image) -> tuple[int, int, bytes]:
    """Pack an image into 2-bit column-major right-to-left XTH bitmap bytes.

    ROTATE_90 maps original column x = (width - 1 - ny) onto row ny and vertical
    pixel y = nx onto column nx, allowing Pillow's C encoder to pack both bit
    planes directly in row-major order.
    """
    if img.width <= 0 or img.height <= 0:
        raise ValueError(f"Image dimensions must be positive, got {img.width}x{img.height}")

    gray = img if img.mode == "L" else img.convert("L")
    rotated = gray.transpose(Image.Transpose.ROTATE_90)
    plane1 = rotated.point(_XTH_PLANE1_LUT, mode="1").tobytes()
    plane2 = rotated.point(_XTH_PLANE2_LUT, mode="1").tobytes()

    bitmap = plane1 + plane2
    expected = xth_data_size(img.width, img.height)
    if len(bitmap) != expected:
        raise RuntimeError(f"Unexpected XTH bitmap size: got {len(bitmap)}, expected {expected}")
    return img.width, img.height, bitmap


def encode_xth_page(img: Image.Image) -> tuple[int, int, bytes]:
    """Encode an image into a full XTH page blob (22-byte header + 2-bit planes)."""
    width, height, bitmap = encode_xth_bitmap(img)
    header = PAGE_HEADER_STRUCT.pack(XTH_MAGIC, width, height, 0, 0, len(bitmap), 0)
    return width, height, header + bitmap


class XTCEncoder:
    """Streaming writer for official XTC (1-bit) and XTCH (2-bit) containers."""

    def __init__(self, mode: str = "xtc", read_direction: int = READ_DIR_LTR) -> None:
        if mode not in OUTPUT_MODES:
            valid = ", ".join(OUTPUT_MODES)
            raise ValueError(f"Invalid output mode {mode!r}; expected one of: {valid}")
        if read_direction not in VALID_READ_DIRECTIONS:
            raise ValueError(f"Invalid read_direction {read_direction!r}; expected 0, 1, or 2")

        self.mode = mode
        self.read_direction = read_direction
        self._container_magic = XTCH_MAGIC if mode == "xtch" else XTC_MAGIC
        self._page_magic = XTH_MAGIC if mode == "xtch" else XTG_MAGIC

        self._metadata: BookMetadata | None = None
        self._chapters: list[ChapterEntry] = []
        self._page_entries: list[tuple[int, int, int]] = []  # (blob_size, width, height)
        self._data_file: BinaryIO | None = tempfile.TemporaryFile(mode="w+b")

    def __enter__(self) -> XTCEncoder:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close and release the temporary page stream file."""
        if self._data_file is not None:
            self._data_file.close()
            self._data_file = None

    def _require_open(self) -> BinaryIO:
        if self._data_file is None:
            raise ValueError("XTCEncoder is already closed")
        return self._data_file

    @property
    def page_count(self) -> int:
        """Return the number of pages added so far."""
        return len(self._page_entries)

    def set_metadata(
        self,
        title: str = "",
        author: str = "",
        publisher: str = "",
        language: str = "",
        create_time: int | None = None,
        cover_page: int | None = None,
    ) -> None:
        """Set container metadata (optional; enables hasMetadata flag)."""
        if cover_page is None and self._metadata is not None:
            cover_page = self._metadata.cover_page
        self._metadata = BookMetadata(
            title=title,
            author=author,
            publisher=publisher,
            language=language,
            create_time=create_time,
            cover_page=cover_page,
        )

    def set_cover_page(self, page_index: int | None) -> None:
        """Set the 0-based cover page index, or None when no cover is included."""
        if page_index is not None and page_index < 0:
            raise ValueError(f"cover_page must be >= 0 or None, got {page_index}")
        if self._metadata is None:
            self._metadata = BookMetadata(cover_page=page_index)
        else:
            self._metadata.cover_page = page_index

    def add_chapter(self, title: str, start_page: int, end_page: int) -> None:
        """Append a chapter entry using 0-based inclusive page indices."""
        if start_page < 0 or end_page < start_page:
            raise ValueError(
                f"Invalid chapter range [{start_page}, {end_page}] for chapter {title!r}"
            )
        self._chapters.append(ChapterEntry(title=title, start_page=start_page, end_page=end_page))

    def add_page(self, img: Image.Image) -> int:
        """Encode and stream a page image; return its 0-based page index."""
        if len(self._page_entries) >= MAX_PAGES:
            raise ValueError(f"Cannot exceed {MAX_PAGES} pages in XTC container")

        if self.mode == "xtch":
            width, height, blob = encode_xth_page(img)
        else:
            width, height, blob = encode_xtg_page(img)

        return self._append_blob(width, height, blob)

    def add_raw_page(self, width: int, height: int, page_blob: bytes) -> int:
        """Validate and stream a pre-encoded XTG/XTH page blob (including 22-byte header)."""
        if len(self._page_entries) >= MAX_PAGES:
            raise ValueError(f"Cannot exceed {MAX_PAGES} pages in XTC container")
        if len(page_blob) < PAGE_HEADER_SIZE:
            raise ValueError(f"Page blob shorter than {PAGE_HEADER_SIZE}-byte header")

        magic, bw, bh, color_mode, compression, data_size, _md5 = PAGE_HEADER_STRUCT.unpack_from(
            page_blob, 0
        )
        if magic != self._page_magic:
            raise ValueError(
                f"Page magic 0x{magic:08X} does not match container mode {self.mode!r} "
                f"(expected 0x{self._page_magic:08X})"
            )
        if bw != width or bh != height:
            raise ValueError(f"Page header size {bw}x{bh} does not match {width}x{height}")
        if color_mode != 0 or compression != 0:
            raise ValueError(
                f"Unsupported page colorMode={color_mode} / compression={compression}"
            )
        expected_size = xth_data_size(width, height) if self.mode == "xtch" else xtg_data_size(
            width, height
        )
        if data_size != expected_size or len(page_blob) != PAGE_HEADER_SIZE + data_size:
            raise ValueError(
                f"Invalid page payload length: header dataSize={data_size}, "
                f"expected={expected_size}, blob={len(page_blob)}"
            )

        return self._append_blob(width, height, page_blob)

    def _append_blob(self, width: int, height: int, blob: bytes) -> int:
        data_file = self._require_open()
        data_file.write(blob)
        index = len(self._page_entries)
        self._page_entries.append((len(blob), width, height))
        return index

    def write(self, output_path: str | Path) -> int:
        """Finalize and write the XTC/XTCH container to output_path.

        Returns the total number of bytes written.
        """
        data_file = self._require_open()
        page_count = len(self._page_entries)
        if page_count == 0:
            raise ValueError("Cannot write an XTC container with zero pages")
        if page_count > MAX_PAGES:
            raise ValueError(f"Page count {page_count} exceeds uint16 limit {MAX_PAGES}")

        for chapter in self._chapters:
            if chapter.end_page >= page_count:
                raise ValueError(
                    f"Chapter {chapter.title!r} end_page={chapter.end_page} "
                    f"exceeds last page index {page_count - 1}"
                )

        if self._metadata is not None and self._metadata.cover_page is not None:
            if self._metadata.cover_page >= page_count:
                raise ValueError(
                    f"cover_page={self._metadata.cover_page} exceeds last page index "
                    f"{page_count - 1}"
                )

        has_metadata = 1 if self._metadata is not None else 0
        has_chapters = 1 if self._chapters else 0

        # Section order: header -> metadata -> chapters -> page index -> page data
        offset = HEADER_SIZE
        metadata_offset = offset if has_metadata else 0
        if has_metadata:
            offset += METADATA_SIZE

        chapter_offset = offset if has_chapters else 0
        if has_chapters:
            offset += len(self._chapters) * CHAPTER_ENTRY_SIZE

        index_offset = offset
        offset += page_count * PAGE_INDEX_ENTRY_SIZE
        data_offset = offset

        header_bytes = HEADER_STRUCT.pack(
            self._container_magic,
            OFFICIAL_VERSION,
            page_count,
            self.read_direction,
            has_metadata,
            0,  # hasThumbnails
            has_chapters,
            0,  # currentPage
            metadata_offset,
            index_offset,
            data_offset,
            0,  # thumbOffset
            chapter_offset,
        )

        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        with out_path.open("wb") as out:
            out.write(header_bytes)

            if self._metadata is not None:
                create_time = (
                    int(time.time())
                    if self._metadata.create_time is None
                    else int(self._metadata.create_time)
                ) & 0xFFFFFFFF
                cover_page = (
                    NO_COVER_PAGE
                    if self._metadata.cover_page is None
                    else self._metadata.cover_page
                )
                out.write(encode_utf8_fixed(self._metadata.title, TITLE_FIELD_SIZE))
                out.write(encode_utf8_fixed(self._metadata.author, AUTHOR_FIELD_SIZE))
                out.write(encode_utf8_fixed(self._metadata.publisher, PUBLISHER_FIELD_SIZE))
                out.write(encode_utf8_fixed(self._metadata.language, LANGUAGE_FIELD_SIZE))
                out.write(
                    META_TAIL_STRUCT.pack(create_time, cover_page, len(self._chapters), 0)
                )

            for chapter in self._chapters:
                out.write(encode_utf8_fixed(chapter.title, CHAPTER_TITLE_FIELD_SIZE))
                # Write 1-based inclusive page numbers for device compatibility.
                out.write(
                    CHAPTER_TAIL_STRUCT.pack(
                        chapter.start_page + 1,
                        chapter.end_page + 1,
                        b"\x00" * 12,
                    )
                )

            current_offset = data_offset
            for blob_size, width, height in self._page_entries:
                out.write(PAGE_INDEX_STRUCT.pack(current_offset, blob_size, width, height))
                current_offset += blob_size

            data_file.flush()
            data_file.seek(0)
            shutil.copyfileobj(data_file, out, length=_COPY_CHUNK_SIZE)
            total_written = out.tell()

        if total_written != current_offset:
            raise RuntimeError(
                f"Output size mismatch: wrote {total_written} bytes, expected {current_offset}"
            )
        return total_written
