"""Round-trip, negative verifier, and CLI tests for verify_xtc and extract_xtc."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from plugin.xtc_encoder import (
    CHAPTER_TITLE_FIELD_SIZE,
    NO_COVER_PAGE,
    XTG_MAGIC,
    XTCEncoder,
)
from tools.extract_xtc import XTCReader, parse_page_spec
from tools.verify_xtc import XTCVerifier

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_page_image(width: int, height: int, seed: int) -> Image.Image:
    palette = (0, 85, 170, 255)
    raw = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            raw[y * width + x] = palette[(x * 5 + y * 11 + seed) % 4]
    return Image.frombytes("L", (width, height), bytes(raw))


@pytest.mark.parametrize(
    ("mode", "width", "height"),
    [
        ("xtc", 480, 800),
        ("xtc", 528, 792),
        ("xtch", 480, 800),
        ("xtch", 528, 792),
        ("xtc", 13, 19),
        ("xtch", 13, 19),
    ],
)
def test_round_trip_encode_verify_extract(
    tmp_path: Path, mode: str, width: int, height: int
) -> None:
    ext = ".xtch" if mode == "xtch" else ".xtc"
    out_path = tmp_path / f"sample_{width}x{height}{ext}"
    pages = [_make_page_image(width, height, seed) for seed in range(3)]

    with XTCEncoder(mode=mode) as enc:
        enc.set_metadata(
            title="Преступление и наказание",
            author="Фёдор Достоевский",
            publisher="Test Press",
            language="ru-RU",
            create_time=1700001234,
            cover_page=0,
        )
        for p in pages:
            enc.add_page(p)
        enc.add_chapter("Часть I", 0, 1)
        enc.add_chapter("Часть II", 2, 2)
        enc.write(out_path)

    report = XTCVerifier(out_path).verify()
    assert report.valid, f"Unexpected verifier errors: {report.errors}"
    assert report.warnings == []
    assert report.format_name == mode
    assert report.header is not None
    assert report.header.page_count == 3
    assert report.metadata is not None
    assert report.metadata.title == "Преступление и наказание"
    assert report.metadata.cover_page == 0
    assert len(report.chapters) == 2
    assert (report.chapters[0].start_page, report.chapters[0].end_page) == (1, 2)
    assert (report.chapters[1].start_page, report.chapters[1].end_page) == (3, 3)

    with XTCReader(out_path) as reader:
        assert reader.page_count == 3
        for idx, original in enumerate(pages):
            decoded = reader.get_page_image(idx)
            assert decoded.size == (width, height)
            if mode == "xtc":
                expected_mono = original.point(lambda v: 255 if v >= 128 else 0, mode="1")
                assert decoded.mode == "1"
                assert decoded.tobytes() == expected_mono.tobytes()
            else:
                assert decoded.mode == "L"
                assert decoded.tobytes() == original.tobytes()


def test_round_trip_without_metadata_or_chapters(tmp_path: Path) -> None:
    out_path = tmp_path / "bare.xtc"
    with XTCEncoder(mode="xtc") as enc:
        enc.add_page(Image.new("L", (16, 16), 255))
        enc.write(out_path)

    report = XTCVerifier(out_path).verify()
    assert report.valid, report.errors
    assert report.metadata is None
    assert report.chapters == []


def _write_valid_xtch(tmp_path: Path) -> Path:
    path = tmp_path / "valid.xtch"
    with XTCEncoder(mode="xtch") as enc:
        enc.set_metadata(title="Title", author="Author", cover_page=None)
        enc.add_page(_make_page_image(16, 16, 1))
        enc.add_page(_make_page_image(16, 16, 2))
        enc.add_chapter("Chapter 1", 0, 1)
        enc.write(path)
    return path


def test_verifier_negative_cases(tmp_path: Path) -> None:
    base = _write_valid_xtch(tmp_path)
    valid_bytes = base.read_bytes()
    valid_report = XTCVerifier(base).verify()
    assert valid_report.valid
    assert valid_report.header is not None
    assert valid_report.metadata is not None
    assert valid_report.metadata.cover_page == NO_COVER_PAGE

    # Missing file
    assert not XTCVerifier(tmp_path / "missing.xtc").verify().valid

    # Bad container magic
    bad_magic = tmp_path / "bad_magic.xtch"
    raw = bytearray(valid_bytes)
    raw[0:4] = b"NOPE"
    bad_magic.write_bytes(raw)
    assert not XTCVerifier(bad_magic).verify().valid

    # Legacy 0x0001 version warns but validates
    legacy_ver = tmp_path / "legacy_ver.xtch"
    raw = bytearray(valid_bytes)
    struct.pack_into("<H", raw, 4, 0x0001)
    legacy_ver.write_bytes(raw)
    rep = XTCVerifier(legacy_ver).verify()
    assert rep.valid
    assert any("0x0001" in w for w in rep.warnings)

    # Unsupported version errors
    bad_ver = tmp_path / "bad_ver.xtch"
    raw = bytearray(valid_bytes)
    struct.pack_into("<H", raw, 4, 0x0200)
    bad_ver.write_bytes(raw)
    assert not XTCVerifier(bad_ver).verify().valid

    # Wrong page magic (XTG inside XTCH)
    bad_page_magic = tmp_path / "bad_page_magic.xtch"
    raw = bytearray(valid_bytes)
    struct.pack_into("<I", raw, valid_report.header.data_offset, XTG_MAGIC)
    bad_page_magic.write_bytes(raw)
    assert not XTCVerifier(bad_page_magic).verify().valid

    # Corrupted dataSize in page header
    bad_ds = tmp_path / "bad_ds.xtch"
    raw = bytearray(valid_bytes)
    struct.pack_into("<I", raw, valid_report.header.data_offset + 0x0A, 1234)
    bad_ds.write_bytes(raw)
    assert not XTCVerifier(bad_ds).verify().valid

    # 0-based chapter page (should fail 1-based check)
    zero_ch = tmp_path / "zero_ch.xtch"
    raw = bytearray(valid_bytes)
    ch_off = valid_report.header.chapter_offset
    struct.pack_into("<H", raw, ch_off + CHAPTER_TITLE_FIELD_SIZE, 0)
    zero_ch.write_bytes(raw)
    assert not XTCVerifier(zero_ch).verify().valid

    # Non-zero chapter reserved bytes
    bad_ch_res = tmp_path / "bad_ch_res.xtch"
    raw = bytearray(valid_bytes)
    raw[ch_off + CHAPTER_TITLE_FIELD_SIZE + 5] = 0xAA
    bad_ch_res.write_bytes(raw)
    assert not XTCVerifier(bad_ch_res).verify().valid

    # Broken UTF-8 sequence in metadata title
    bad_utf8 = tmp_path / "bad_utf8.xtch"
    raw = bytearray(valid_bytes)
    raw[valid_report.header.metadata_offset] = 0xFF
    bad_utf8.write_bytes(raw)
    rep = XTCVerifier(bad_utf8).verify()
    assert not rep.valid
    assert any("invalid UTF-8" in e for e in rep.errors)

    # Trailing garbage byte
    trailing = tmp_path / "trailing.xtch"
    trailing.write_bytes(valid_bytes + b"\x00")
    assert not XTCVerifier(trailing).verify().valid

    # Truncated file
    truncated = tmp_path / "truncated.xtch"
    truncated.write_bytes(valid_bytes[:-10])
    assert not XTCVerifier(truncated).verify().valid


def test_parse_page_spec() -> None:
    assert parse_page_spec("1-3, 5, 2", 10) == [0, 1, 2, 4]
    with pytest.raises(ValueError, match="out of bounds"):
        parse_page_spec("0-2", 5)
    with pytest.raises(ValueError, match="out of bounds"):
        parse_page_spec("6", 5)


def test_cli_tools_smoke(tmp_path: Path) -> None:
    sample = _write_valid_xtch(tmp_path)

    verify_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "verify_xtc.py"), str(sample), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(verify_proc.stdout)
    assert payload["valid"] is True
    assert payload["format"] == "xtch"
    assert payload["page_count"] == 2

    extract_dir = tmp_path / "extracted"
    extract_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "extract_xtc.py"),
            str(sample),
            "--info",
            "-o",
            str(extract_dir),
            "-p",
            "1-2",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Format: XTCH" in extract_proc.stdout
    assert sorted(p.name for p in extract_dir.iterdir()) == ["page_0001.png", "page_0002.png"]
