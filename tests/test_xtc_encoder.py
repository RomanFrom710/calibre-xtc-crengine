"""Unit and bit-exact reference tests for XTC/XTCH binary encoding."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from PIL import Image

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
    XTC_MAGIC,
    XTCH_MAGIC,
    XTG_MAGIC,
    XTH_MAGIC,
    XTCEncoder,
    encode_utf8_fixed,
    encode_xtg_bitmap,
    encode_xtg_page,
    encode_xth_bitmap,
    encode_xth_page,
    xtg_data_size,
    xth_data_size,
)


def _reference_encode_xtg(img: Image.Image) -> bytes:
    """Naive double-loop reference matching crengine-ng XtgWriter (0=black, 1=white)."""
    gray = img.convert("L")
    width, height = gray.size
    pixels = gray.load()
    row_bytes = (width + 7) // 8
    out = bytearray(row_bytes * height)

    for y in range(height):
        for x in range(width):
            val = pixels[x, y]
            if val >= 128:
                out[y * row_bytes + (x >> 3)] |= 0x80 >> (x & 7)
    return bytes(out)


def _reference_encode_xth(img: Image.Image) -> bytes:
    """Naive double-loop reference matching crengine-ng XthWriter + CrossPoint firmware."""
    gray = img.convert("L")
    width, height = gray.size
    pixels = gray.load()
    col_bytes = (height + 7) // 8
    plane_size = width * col_bytes
    plane1 = bytearray(plane_size)
    plane2 = bytearray(plane_size)

    gray_to_xth = (3, 1, 2, 0)  # 0=black->3, 1=dark->1, 2=light->2, 3=white->0

    byte_idx = 0
    for x in range(width - 1, -1, -1):
        for y in range(0, height, 8):
            b1 = 0
            b2 = 0
            for i in range(8):
                if y + i < height:
                    v8 = pixels[x, y + i]
                    if v8 < 64:
                        gray4 = 0
                    elif v8 < 128:
                        gray4 = 1
                    elif v8 < 192:
                        gray4 = 2
                    else:
                        gray4 = 3
                    v2 = gray_to_xth[gray4]
                    bit1 = (v2 >> 1) & 1
                    bit2 = v2 & 1
                    b1 |= bit1 << (7 - i)
                    b2 |= bit2 << (7 - i)
            plane1[byte_idx] = b1
            plane2[byte_idx] = b2
            byte_idx += 1

    return bytes(plane1) + bytes(plane2)


def _make_asymmetric_gray_image(width: int, height: int) -> Image.Image:
    """Generate deterministic asymmetric pattern covering all 4 gray levels & boundaries."""
    palette = (0, 63, 64, 85, 127, 128, 170, 191, 192, 255)
    raw = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            raw[y * width + x] = palette[(x * 3 + y * 7 + (x ^ y)) % len(palette)]
    return Image.frombytes("L", (width, height), bytes(raw))


def test_struct_sizes() -> None:
    assert HEADER_STRUCT.size == HEADER_SIZE == 56
    assert (
        TITLE_FIELD_SIZE
        + AUTHOR_FIELD_SIZE
        + PUBLISHER_FIELD_SIZE
        + LANGUAGE_FIELD_SIZE
        + META_TAIL_STRUCT.size
    ) == METADATA_SIZE == 256
    assert CHAPTER_TITLE_FIELD_SIZE + CHAPTER_TAIL_STRUCT.size == CHAPTER_ENTRY_SIZE == 96
    assert PAGE_INDEX_STRUCT.size == PAGE_INDEX_ENTRY_SIZE == 16
    assert PAGE_HEADER_STRUCT.size == PAGE_HEADER_SIZE == 22


@pytest.mark.parametrize(
    ("text", "field_size"),
    [
        ("", 16),
        ("Simple ASCII", 128),
        ("A" * 200, 64),
        ("Война и мир — " * 20, 128),
        ("Глава 1: Привет, мир! " * 6, 80),
        ("📖🚀" * 30, 32),
    ],
)
def test_encode_utf8_fixed_preserves_codepoints_and_nul(text: str, field_size: int) -> None:
    encoded = encode_utf8_fixed(text, field_size)
    assert len(encoded) == field_size
    assert encoded.endswith(b"\x00")
    nul_idx = encoded.index(b"\x00")
    assert all(b == 0 for b in encoded[nul_idx:])
    decoded = encoded[:nul_idx].decode("utf-8")
    assert text.startswith(decoded)


def test_encode_utf8_fixed_invalid_size() -> None:
    with pytest.raises(ValueError, match="field_size"):
        encode_utf8_fixed("abc", 0)


@pytest.mark.parametrize(("width", "height"), [(13, 7), (480, 800), (528, 792)])
def test_encode_xtg_matches_reference(width: int, height: int) -> None:
    img = _make_asymmetric_gray_image(width, height)
    ew, eh, actual = encode_xtg_bitmap(img)
    assert (ew, eh) == (width, height)
    assert len(actual) == xtg_data_size(width, height)
    assert actual == _reference_encode_xtg(img)


@pytest.mark.parametrize(("width", "height"), [(13, 19), (480, 800), (528, 792)])
def test_encode_xth_matches_reference(width: int, height: int) -> None:
    img = _make_asymmetric_gray_image(width, height)
    ew, eh, actual = encode_xth_bitmap(img)
    assert (ew, eh) == (width, height)
    assert len(actual) == xth_data_size(width, height)
    assert actual == _reference_encode_xth(img)


def test_xth_page_header_uses_uint32_data_size() -> None:
    for width, height, expected_size in ((480, 800, 96000), (528, 792, 104544)):
        assert expected_size > 0xFFFF
        img = Image.new("L", (width, height), 170)
        bw, bh, blob = encode_xth_page(img)
        assert (bw, bh) == (width, height)
        magic, hw, hh, color_mode, compression, data_size, md5 = PAGE_HEADER_STRUCT.unpack_from(
            blob, 0
        )
        assert magic == XTH_MAGIC
        assert (hw, hh) == (width, height)
        assert color_mode == 0
        assert compression == 0
        assert data_size == expected_size
        assert md5 == 0
        assert len(blob) == PAGE_HEADER_SIZE + expected_size
        # Also verify raw bytes at offset 0x0A are little-endian uint32.
        assert struct.unpack_from("<I", blob, 0x0A)[0] == expected_size


def test_xtc_encoder_container_layout_and_one_based_chapters(tmp_path: Path) -> None:
    out_file = tmp_path / "book.xtc"
    with XTCEncoder(mode="xtc") as enc:
        enc.set_metadata(
            title="Тестовая книга",
            author="Автор",
            publisher="Издательство",
            language="ru",
            create_time=1700000000,
        )
        enc.set_cover_page(0)
        for shade in (0, 127, 255):
            enc.add_page(Image.new("L", (16, 16), shade))
        enc.add_chapter("Глава 1", 0, 1)
        enc.add_chapter("Глава 2", 2, 2)
        total = enc.write(out_file)

    data = out_file.read_bytes()
    assert total == len(data)
    header = HEADER_STRUCT.unpack_from(data, 0)
    assert header[0] == XTC_MAGIC
    assert header[1] == OFFICIAL_VERSION
    assert header[2] == 3  # page_count
    assert header[4] == 1  # has_metadata
    assert header[6] == 1  # has_chapters

    chapter_offset = header[12]
    ch0_start, ch0_end, ch0_res = CHAPTER_TAIL_STRUCT.unpack_from(
        data, chapter_offset + CHAPTER_TITLE_FIELD_SIZE
    )
    ch1_start, ch1_end, ch1_res = CHAPTER_TAIL_STRUCT.unpack_from(
        data, chapter_offset + CHAPTER_ENTRY_SIZE + CHAPTER_TITLE_FIELD_SIZE
    )
    assert (ch0_start, ch0_end) == (1, 2)  # 1-based on disk
    assert (ch1_start, ch1_end) == (3, 3)  # 1-based on disk
    assert ch0_res == b"\x00" * 12
    assert ch1_res == b"\x00" * 12

    # Check metadata cover_page = 0 and chapter_count = 2.
    meta_offset = header[8]
    meta_tail = META_TAIL_STRUCT.unpack_from(data, meta_offset + 240)
    assert meta_tail == (1700000000, 0, 2, 0)


def test_xtc_encoder_no_cover_and_validation(tmp_path: Path) -> None:
    out_file = tmp_path / "nocover.xtch"
    with XTCEncoder(mode="xtch") as enc:
        enc.set_metadata(title="No Cover")
        enc.add_page(Image.new("L", (8, 8), 255))
        enc.write(out_file)

    data = out_file.read_bytes()
    header = HEADER_STRUCT.unpack_from(data, 0)
    assert header[0] == XTCH_MAGIC
    meta_tail = META_TAIL_STRUCT.unpack_from(data, header[8] + 240)
    assert meta_tail[1] == NO_COVER_PAGE

    with pytest.raises(ValueError, match="Invalid output mode"):
        XTCEncoder(mode="pdf")

    with XTCEncoder(mode="xtc") as enc:
        with pytest.raises(ValueError, match="zero pages"):
            enc.write(tmp_path / "empty.xtc")

    with XTCEncoder(mode="xtc") as enc:
        enc.add_page(Image.new("L", (8, 8), 255))
        enc.add_chapter("Bad", 0, 5)
        with pytest.raises(ValueError, match="end_page=5"):
            enc.write(tmp_path / "bad_ch.xtc")

    with XTCEncoder(mode="xtc") as enc:
        enc.add_page(Image.new("L", (8, 8), 255))
        enc.set_cover_page(2)
        with pytest.raises(ValueError, match="cover_page=2"):
            enc.write(tmp_path / "bad_cover.xtc")

    with XTCEncoder(mode="xtc") as enc:
        _, _, xth_blob = encode_xth_page(Image.new("L", (8, 8), 0))
        with pytest.raises(ValueError, match="does not match container mode"):
            enc.add_raw_page(8, 8, xth_blob)
        _, _, xtg_blob = encode_xtg_page(Image.new("L", (8, 8), 0))
        assert enc.add_raw_page(8, 8, xtg_blob) == 0

    enc_closed = XTCEncoder(mode="xtc")
    enc_closed.close()
    with pytest.raises(ValueError, match="already closed"):
        enc_closed.add_page(Image.new("L", (8, 8), 0))
    assert XTG_MAGIC == 0x00475458
