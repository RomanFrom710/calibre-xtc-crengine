"""Create the bundled sample.epub (Russian + English prose, footnotes, inline code, cover)."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw


def make_sample_cover(width: int = 480, height: int = 720) -> bytes:
    img = Image.new("RGB", (width, height), (244, 240, 232))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(24, 24), (width - 24, height - 24)], outline=(30, 30, 30), width=4)
    draw.rectangle([(38, 38), (width - 38, height - 38)], outline=(90, 90, 90), width=1)
    # Minimal geometric illustration so dithering and 2-bit gray levels show clearly.
    for i in range(6):
        shade = 40 + i * 32
        pad = 90 + i * 18
        draw.ellipse(
            [(pad, 220 + i * 12), (width - pad, 500 - i * 12)],
            fill=(shade, shade, shade),
        )
    draw.rectangle([(70, 560), (width - 70, 564)], fill=(20, 20, 20))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_sample_epub(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cover_png = make_sample_cover()

    ru_p1 = (
        "Электрофотографический аппарат воспроизводит достопримечательности "
        "интернационализации и сложнейшие типографические композиции на компактном "
        "экране электронной книги Xteink. Аккуратные словарные переносы помогают "
        "избежать широких пробелов при выравнивании по ширине страницы."
    )
    ru_p2 = (
        "Небольшой абзац со сноской<a epub:type=\"noteref\" href=\"#fn1\">1</a> демонстрирует "
        "возможности движка crengine-ng: правильное размещение примечаний внизу полосы, "
        "чёткое сглаживание шрифтов с учётом гаммы и насыщенности, а также поддержку "
        "кириллицы и латиницы одновременно."
    )
    en_p1 = (
        "Internationalization and counterrevolutionary electroencephalograph measurements "
        "demonstrate extraordinarily consistent hyphenation behavior across compact "
        "e-ink displays. Inline code such as <code>renderPageGray8(0)</code> remains "
        "seamlessly aligned with surrounding prose."
    )

    ch1 = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ru">
<head><title>Chapter 1 — Russian Typography</title></head>
<body>
  <h1>Глава 1. Типографика</h1>
  <p>{ru_p1}</p>
  <p>{ru_p2}</p>
  <p>{ru_p1} {ru_p1}</p>
  <aside id="fn1" epub:type="footnote">
    <p>Примечание 1: сноска автоматически переносится в нижнюю часть страницы.</p>
  </aside>
</body>
</html>"""

    ch2 = f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
<head><title>Chapter 2 — English &amp; Code</title></head>
<body>
  <h1>Chapter 2. English &amp; Code</h1>
  <p>{en_p1}</p>
  <pre>mode   = "xtch" (2-bit XTH)
device = "xteink-x4" (480x800)
align  = "justify"</pre>
  <p>{en_p1}</p>
</body>
</html>"""

    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:00000000-0000-4000-8000-000000000001</dc:identifier>
    <dc:title>XTC Preview Sample</dc:title>
    <dc:creator>calibre-xtc-crengine</dc:creator>
    <dc:language>ru</dc:language>
    <meta name="cover" content="cover-img"/>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="cover-img" href="cover.png" media-type="image/png" properties="cover-image"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>"""

    ncx = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:00000000-0000-4000-8000-000000000001"/></head>
  <docTitle><text>XTC Preview Sample</text></docTitle>
  <navMap>
    <navPoint id="p1" playOrder="1">
      <navLabel><text>Глава 1. Типографика</text></navLabel>
      <content src="ch1.xhtml"/>
    </navPoint>
    <navPoint id="p2" playOrder="2">
      <navLabel><text>Chapter 2. English &amp; Code</text></navLabel>
      <content src="ch2.xhtml"/>
    </navPoint>
  </navMap>
</ncx>"""

    container = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        zf.writestr(info, "application/epub+zip")
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/toc.ncx", ncx)
        zf.writestr("OEBPS/cover.png", cover_png)
        zf.writestr("OEBPS/ch1.xhtml", ch1)
        zf.writestr("OEBPS/ch2.xhtml", ch2)

    return output_path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "plugin" / "resources" / "sample" / "sample.epub"
    build_sample_epub(out)
    print(f"Generated {out} ({out.stat().st_size} bytes)")
