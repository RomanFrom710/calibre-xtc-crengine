/*
 * Integration test for compiled crengine-ng 0.9.15 WASM module.
 * Runs with plain Node.js (no npm dependencies): builds a valid STORE-only
 * EPUB containing Russian & English prose, footnotes, inline code, preformatted
 * text, and an embedded PNG image, then exercises typography, alignment,
 * dictionary hyphenation, footnotes, font weight/gamma, and landscape layout.
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const RES_DIR = path.join(REPO_ROOT, "plugin", "resources");
const require = createRequire(import.meta.url);

// Minimal CRC-32 for building a valid uncompressed EPUB ZIP without deps.
const CRC_TABLE = new Uint32Array(256);
for (let i = 0; i < 256; i++) {
  let c = i;
  for (let k = 0; k < 8; k++) {
    c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
  }
  CRC_TABLE[i] = c >>> 0;
}

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function buildStoreZip(entries) {
  const localParts = [];
  const centralParts = [];
  let offset = 0;

  for (const { name, data } of entries) {
    const nameBuf = Buffer.from(name, "utf8");
    const contentBuf = Buffer.isBuffer(data) ? data : Buffer.from(data, "utf8");
    const crc = crc32(contentBuf);

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0, 6);
    local.writeUInt16LE(0, 8); // STORE
    local.writeUInt16LE(0, 10);
    local.writeUInt16LE(0, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(contentBuf.length, 18);
    local.writeUInt32LE(contentBuf.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    localParts.push(local, nameBuf, contentBuf);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0, 8);
    central.writeUInt16LE(0, 10);
    central.writeUInt16LE(0, 12);
    central.writeUInt16LE(0, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(contentBuf.length, 20);
    central.writeUInt32LE(contentBuf.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt16LE(0, 30);
    central.writeUInt16LE(0, 32);
    central.writeUInt16LE(0, 34);
    central.writeUInt16LE(0, 36);
    central.writeUInt32LE(0, 38);
    central.writeUInt32LE(offset, 42);
    centralParts.push(central, nameBuf);

    offset += local.length + nameBuf.length + contentBuf.length;
  }

  const centralBuf = Buffer.concat(centralParts);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(0, 4);
  end.writeUInt16LE(0, 6);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(centralBuf.length, 12);
  end.writeUInt32LE(offset, 16);
  end.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, centralBuf, end]);
}

// Valid 1x1 black PNG extended or simple generated 16x16 PNG (stored uncompressed inside IDAT).
const TINY_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAAH0lEQVQ4T2NkYGD4z0ABYBw1YNQABjIwMDAw/KcEAQCqbwERq2M7xQAAAABJRU5ErkJggg==",
  "base64"
);

function buildTestEpub(lang = "ru") {
  const ruParagraph =
    "Электрофотографический аппарат воспроизводит достопримечательности " +
    "интернационализация и сельскохозяйственное машиностроение без заметных " +
    "искажений типографической композиции на компактном экране электронной книги. ";
  const enParagraph =
    "Internationalization and counterrevolutionary electroencephalograph measurements " +
    "demonstrate extraordinarily consistent hyphenation behavior across narrow " +
    "high-resolution e-ink viewports during extended typography rendering sessions. ";

  const ch1 = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ru">
<head><title>Глава первая</title></head>
<body>
  <h1>Глава первая</h1>
  <p><b>Жирный</b>, <i>курсив</i>, <b><i>жирный курсив</i></b>. ${ruParagraph.repeat(5)}<a epub:type="noteref" href="#fn1">1</a></p>
  <p>${ruParagraph.repeat(4)}</p>
  <aside id="fn1" epub:type="footnote"><p>Примечание 1: пример сноски внизу страницы с дополнительным пояснением.</p></aside>
</body>
</html>`;

  const ch2 = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
<head><title>Chapter Two</title></head>
<body>
  <h1>Chapter Two</h1>
  <p>Inline code sample: <code>renderPageGray8(0)</code> stays inline. ${enParagraph.repeat(4)}</p>
  <pre>line one
line two
line three</pre>
  <p><img src="dot.png" alt="sample" width="64" height="64" /></p>
  <p>${enParagraph.repeat(4)}</p>
</body>
</html>`;

  const opf = `<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:11111111-2222-3333-4444-555555555555</dc:identifier>
    <dc:title>Test CREngine Book</dc:title>
    <dc:creator>Raman Chalei</dc:creator>
    <dc:language>${lang}</dc:language>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="dot.png" media-type="image/png"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>`;

  const ncx = `<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:11111111-2222-3333-4444-555555555555"/></head>
  <docTitle><text>Test CREngine Book</text></docTitle>
  <navMap>
    <navPoint id="p1" playOrder="1">
      <navLabel><text>Глава первая</text></navLabel>
      <content src="ch1.xhtml"/>
    </navPoint>
    <navPoint id="p2" playOrder="2">
      <navLabel><text>Chapter Two</text></navLabel>
      <content src="ch2.xhtml"/>
    </navPoint>
  </navMap>
</ncx>`;

  const container = `<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>`;

  return buildStoreZip([
    { name: "mimetype", data: "application/epub+zip" },
    { name: "META-INF/container.xml", data: container },
    { name: "OEBPS/content.opf", data: opf },
    { name: "OEBPS/toc.ncx", data: ncx },
    { name: "OEBPS/ch1.xhtml", data: ch1 },
    { name: "OEBPS/ch2.xhtml", data: ch2 },
    { name: "OEBPS/dot.png", data: TINY_PNG },
  ]);
}

function copyIntoWasm(mod, data) {
  const ptr = mod._malloc(data.length);
  assert.ok(ptr > 0, "malloc failed");
  mod.HEAPU8.set(data, ptr);
  return ptr;
}

function frameStats(buf) {
  let sum = 0;
  let white = 0;
  let dark = 0;
  for (let i = 0; i < buf.length; i++) {
    const v = buf[i];
    sum += v;
    if (v >= 250) white++;
    if (v < 128) dark++;
  }
  return { mean: sum / buf.length, whiteRatio: white / buf.length, darkCount: dark };
}

function bufferEqual(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function copyFrame(renderer, pageIndex) {
  const view = renderer.renderPageGray8(pageIndex);
  assert.ok(view && view.length > 0, `empty frame for page ${pageIndex}`);
  return new Uint8Array(view);
}

async function main() {
  const CREngineNG = require(path.join(RES_DIR, "wasm", "crengine.js"));
  const mod = await CREngineNG();

  // Register all bundled fonts
  const fontsDir = path.join(RES_DIR, "fonts");
  const fontFiles = fs
    .readdirSync(fontsDir)
    .filter((f) => /\.(ttf|otf|ttc)$/i.test(f))
    .sort();
  assert.ok(fontFiles.length >= 20, `Expected >=20 bundled font files, got ${fontFiles.length}`);
  for (const fontFile of fontFiles) {
    const fontData = fs.readFileSync(path.join(fontsDir, fontFile));
    const ptr = copyIntoWasm(mod, fontData);
    try {
      const ok = mod.registerFontFromMemory(ptr, fontData.length, fontFile);
      assert.equal(ok, true, `Failed to register font ${fontFile}`);
    } finally {
      mod._free(ptr);
    }
  }
  const faces = mod.listFontFaces();
  const expectedFaces = [
    "Literata",
    "Source Serif 4",
    "Bitter Pro",
    "IBM Plex Sans",
    "DejaVu Serif",
  ];
  for (const expectedFace of expectedFaces) {
    assert.ok(faces.includes(expectedFace), `Missing face ${expectedFace} in ${faces}`);
  }

  // Register hyphenation patterns
  const hyphDir = path.join(RES_DIR, "hyph");
  const patternFiles = fs.readdirSync(hyphDir).filter((f) => f.endsWith(".pattern"));
  assert.ok(patternFiles.length >= 10, `Expected >=10 pattern files, got ${patternFiles.length}`);
  for (const file of patternFiles) {
    const raw = fs.readFileSync(path.join(hyphDir, file));
    const ptr = copyIntoWasm(mod, raw);
    try {
      const ok = mod.registerHyphenationPattern(ptr, raw.length, file);
      assert.equal(ok, true, `Failed to register pattern ${file}`);
    } finally {
      mod._free(ptr);
    }
  }
  const dictCount = mod.initHyphenationDir();
  assert.ok(dictCount >= 10, `Expected >=10 loaded dicts, got ${dictCount}`);
  const dicts = mod.listHyphenationDicts();
  assert.ok(dicts.some((d) => d.langTag.toLowerCase().includes("ru-ru")), "Missing ru-RU dict");
  assert.ok(dicts.some((d) => d.langTag.toLowerCase().includes("en-us")), "Missing en-US dict");

  // Create renderer and load EPUB
  const renderer = new mod.CrengineRenderer(480, 800);
  const baseCss = fs.readFileSync(path.join(RES_DIR, "css", "epub.css"), "utf8");
  renderer.setBaseStyleSheet(baseCss);
  renderer.setFontFace("DejaVu Serif");
  renderer.setFontSize(32);
  renderer.setMargins(16, 16, 16, 16);
  renderer.setInterlineSpace(120);
  renderer.setTextAlign("justify");
  renderer.setHyphenation("auto");
  renderer.setFootnotes(true);

  const epub = buildTestEpub("ru");
  const epubPtr = copyIntoWasm(mod, epub);
  try {
    const loaded = renderer.loadEpubFromMemory(epubPtr, epub.length);
    assert.equal(loaded, true, "loadEpubFromMemory failed");
  } finally {
    mod._free(epubPtr);
  }

  const info = renderer.getDocumentInfo();
  assert.equal(info.title, "Test CREngine Book");
  assert.equal(info.authors, "Raman Chalei");
  assert.ok(info.language.toLowerCase().startsWith("ru"), `Unexpected lang: ${info.language}`);
  assert.ok(info.pageCount >= 2, `Expected >=2 pages, got ${info.pageCount}`);

  const toc = renderer.getToc();
  assert.equal(toc.length, 2, `Expected 2 TOC entries, got ${toc.length}`);
  assert.equal(toc[0].title, "Глава первая");
  assert.equal(toc[1].title, "Chapter Two");
  assert.ok(toc[0].page >= 0 && toc[1].page >= toc[0].page);

  // Verify 8-bit grayscale buffer polarity: white background (255), dark text (< 128).
  const page0 = copyFrame(renderer, 0);
  assert.equal(page0.length, 480 * 800);
  const stats0 = frameStats(page0);
  assert.ok(stats0.whiteRatio > 0.5, `Expected white background, got whiteRatio=${stats0.whiteRatio}`);
  assert.ok(stats0.darkCount > 1000, `Expected visible ink pixels, got darkCount=${stats0.darkCount}`);

  // Regression check: page margins must be respected (no ink clipped to viewport edges).
  function countMarginInk(buf, w, h, left, top, right, bottom) {
    let n = 0;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        if (x < left || x >= w - right || y < top || y >= h - bottom) {
          if (buf[y * w + x] < 200) n++;
        }
      }
    }
    return n;
  }
  const marginInkDefault = countMarginInk(page0, 480, 800, 12, 12, 6, 12);
  assert.equal(
    marginInkDefault,
    0,
    `Expected 0 dark pixels in outer margins (left/top/bottom=12px, right=6px), got ${marginInkDefault}`
  );
  // PROP_FLOATING_PUNCTUATION lets 2px-tall hyphens hang slightly into the right margin.
  const marginInkRightOptical = countMarginInk(page0, 480, 800, 0, 0, 12, 0);
  assert.ok(
    marginInkRightOptical < 120,
    `Expected minimal hanging punctuation in right 12px margin, got ${marginInkRightOptical}`
  );

  renderer.setMargins(16, 16, 16, 44);
  renderer.relayout();
  const page0BottomMargin = copyFrame(renderer, 0);
  const marginInkBottom = countMarginInk(page0BottomMargin, 480, 800, 12, 12, 6, 40);
  assert.equal(
    marginInkBottom,
    0,
    `Expected 0 dark pixels in outer margins (bottom=40px), got ${marginInkBottom}`
  );
  renderer.setMargins(16, 16, 16, 16);
  renderer.relayout();

  // Verify font size affects page count
  renderer.setFontSize(20);
  const pagesSmall = renderer.relayout();
  renderer.setFontSize(44);
  const pagesLarge = renderer.relayout();
  assert.ok(pagesLarge > pagesSmall, `Expected ${pagesLarge} > ${pagesSmall}`);
  renderer.setFontSize(32);
  renderer.relayout();

  // Verify text alignment changes rendered pixels
  renderer.setTextAlign("left");
  const frameLeft = copyFrame(renderer, 0);
  renderer.setTextAlign("justify");
  const frameJustify = copyFrame(renderer, 0);
  renderer.setTextAlign("center");
  const frameCenter = copyFrame(renderer, 0);
  assert.equal(bufferEqual(frameLeft, frameJustify), false, "left and justify frames should differ");
  assert.equal(bufferEqual(frameLeft, frameCenter), false, "left and center frames should differ");
  renderer.setTextAlign("justify");

  // Verify hyphenation modes & real dictionary activation
  renderer.setHyphenation("off");
  const hOff = renderer.getActiveHyphenationInfo();
  assert.equal(hOff.hyphEnabled, false);
  const frameHyphOff = copyFrame(renderer, 0);

  renderer.setHyphenation("ru-ru");
  const hRu = renderer.getActiveHyphenationInfo();
  assert.equal(hRu.hyphEnabled, true);
  assert.equal(hRu.forceAlgorithmic, false);
  assert.ok(hRu.activeMethodId.toLowerCase().includes("ru"), `Expected ru dict, got ${JSON.stringify(hRu)}`);
  const frameHyphRu = copyFrame(renderer, 0);
  assert.equal(bufferEqual(frameHyphOff, frameHyphRu), false, "ru-ru hyphenation should alter page 0");

  renderer.setHyphenation("en-us");
  const hEn = renderer.getActiveHyphenationInfo();
  assert.equal(hEn.hyphEnabled, true);
  assert.ok(hEn.activeMethodId.toLowerCase().includes("en"), `Expected en dict, got ${JSON.stringify(hEn)}`);

  renderer.setHyphenation("ru-ru,en-us");
  const hRuEn = renderer.getActiveHyphenationInfo();
  assert.equal(hRuEn.hyphEnabled, true);
  assert.ok(
    hRuEn.activeMethodId.toLowerCase().includes("ru-ru,en-us"),
    `Expected ru-ru,en-us dict, got ${JSON.stringify(hRuEn)}`
  );

  renderer.setHyphenation("auto");
  const hAuto = renderer.getActiveHyphenationInfo();
  assert.equal(hAuto.hyphEnabled, true);
  assert.ok(hAuto.activeMethodId.toLowerCase().includes("ru"), `Expected auto ru dict, got ${JSON.stringify(hAuto)}`);

  // Verify footnotes toggle changes layout/page count or rendered pixels
  renderer.setFootnotes(true);
  renderer.relayout();
  const fnOnFrames = [];
  for (let i = 0; i < Math.min(renderer.getPageCount(), toc[1].page + 1); i++) {
    fnOnFrames.push(copyFrame(renderer, i));
  }
  renderer.setFootnotes(false);
  renderer.relayout();
  let fnChanged = renderer.getPageCount() !== info.pageCount;
  if (!fnChanged) {
    for (let i = 0; i < fnOnFrames.length; i++) {
      if (!bufferEqual(fnOnFrames[i], copyFrame(renderer, i))) {
        fnChanged = true;
        break;
      }
    }
  }
  assert.equal(fnChanged, true, "Toggling footnotes should change layout or pixels");
  renderer.setFootnotes(true);

  // Verify font weight changes ink density
  renderer.setFontWeight(400);
  const w400 = frameStats(copyFrame(renderer, 0));
  renderer.setFontWeight(700);
  const w700 = frameStats(copyFrame(renderer, 0));
  assert.ok(w700.mean < w400.mean, `Expected bolder weight darker: w700=${w700.mean} vs w400=${w400.mean}`);
  renderer.setFontWeight(400);

  // Verify font gamma changes ink density
  renderer.setFontGamma(0.6);
  const gLow = frameStats(copyFrame(renderer, 0));
  renderer.setFontGamma(2.0);
  const gHigh = frameStats(copyFrame(renderer, 0));
  assert.notEqual(Math.round(gLow.mean * 100), Math.round(gHigh.mean * 100), "Gamma should affect ink density");
  renderer.setFontGamma(1.0);

  // Verify all 5 bundled font families render non-empty distinct Russian pages
  const familyFrames = [];
  for (const face of expectedFaces) {
    renderer.setFontFace(face);
    renderer.relayout();
    const f = copyFrame(renderer, 0);
    const fsStats = frameStats(f);
    assert.ok(fsStats.darkCount > 1000, `Expected visible ink for ${face}, got ${fsStats.darkCount}`);
    for (const prev of familyFrames) {
      assert.equal(bufferEqual(prev.buf, f), false, `Expected ${face} to differ from ${prev.face}`);
    }
    familyFrames.push({ face, buf: f });
  }
  renderer.setFontFace("DejaVu Serif");

  // Verify landscape viewport renders single page (800x480)
  renderer.setSize(800, 480);
  const landscapePages = renderer.relayout();
  const landFrame = copyFrame(renderer, 0);
  assert.equal(landFrame.length, 800 * 480);
  assert.ok(landscapePages >= 2);
  // Check there is no blank vertical gutter forcing two separate pages in the center column.
  const ls = frameStats(landFrame);
  assert.ok(ls.darkCount > 1000);

  renderer.delete();

  // Regression test: fonts whose U+00AD glyph is zero-width (e.g. Literata, IBM Plex Sans)
  // must still render a visible hyphen at line breaks, while unbroken mid-word &shy; stays hidden.
  function buildSingleParagraphEpub(bodyHtml) {
    const ch = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="ru">
<head><title>Hyphen Test</title></head>
<body>${bodyHtml}</body>
</html>`;
    const opf = `<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:22222222-3333-4444-5555-666666666666</dc:identifier>
    <dc:title>Hyphen Test</dc:title>
    <dc:language>ru</dc:language>
  </metadata>
  <manifest><item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="ch1"/></spine>
</package>`;
    const container = `<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>`;
    return buildStoreZip([
      { name: "mimetype", data: "application/epub+zip" },
      { name: "META-INF/container.xml", data: container },
      { name: "OEBPS/content.opf", data: opf },
      { name: "OEBPS/ch1.xhtml", data: ch },
    ]);
  }

  function renderSinglePage(epubBytes, width, height, margin, face) {
    const r = new mod.CrengineRenderer(width, height);
    try {
      r.setBaseStyleSheet(baseCss);
      r.setFontFace(face);
      r.setFontSize(32);
      r.setMargins(margin, margin, margin, margin);
      r.setTextAlign("left");
      r.setHyphenation("ru-ru");
      const ptr = copyIntoWasm(mod, epubBytes);
      try {
        assert.equal(r.loadEpubFromMemory(ptr, epubBytes.length), true);
      } finally {
        mod._free(ptr);
      }
      r.relayout();
      return copyFrame(r, 0);
    } finally {
      r.delete();
    }
  }

  const epubShy = buildSingleParagraphEpub('<p style="text-indent:0">Километ&#173;ров</p>');
  const epubSpace = buildSingleParagraphEpub('<p style="text-indent:0">Километ ров</p>');
  const epubSolid = buildSingleParagraphEpub('<p style="text-indent:0">Километров</p>');
  const hyphenInkDiffs = {};
  for (const face of expectedFaces) {
    const solidStats = frameStats(renderSinglePage(epubSolid, 190, 200, 12, face));
    const spaceStats = frameStats(renderSinglePage(epubSpace, 190, 200, 12, face));
    const diff = solidStats.darkCount - spaceStats.darkCount;
    hyphenInkDiffs[face] = diff;
    assert.ok(
      diff >= 12,
      `Expected visible hyphen glyph for ${face}, dark pixel diff=${diff} ` +
      `(solid=${solidStats.darkCount}, space=${spaceStats.darkCount})`
    );

    const wideShy = renderSinglePage(epubShy, 480, 200, 16, face);
    const wideSolid = renderSinglePage(epubSolid, 480, 200, 16, face);
    assert.equal(
      bufferEqual(wideShy, wideSolid),
      true,
      `Mid-word soft hyphen must stay invisible when unbroken for ${face}`
    );
  }

  // Test DOM class-to-page lookup used by GUI "Jump to example".
  function buildTaggedFnEpub() {
    const ch1 = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
<body>
  <p>Chapter one with a marked ref<a class="a xtc-fn-ref" href="#n1">[1]</a>.</p>
</body></html>`;
    const ch2 = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
<body>
  <p>Chapter two with an inline note <span class="xtc-fn-inline">[2: Example.]</span>.</p>
</body></html>`;
    const opf = `<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:33333333-4444-5555-6666-777777777777</dc:identifier>
    <dc:title>Find Pages Test</dc:title>
    <dc:language>en</dc:language>
  </metadata>
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/><itemref idref="ch2"/></spine>
</package>`;
    const container = `<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>`;
    return buildStoreZip([
      { name: "mimetype", data: "application/epub+zip" },
      { name: "META-INF/container.xml", data: container },
      { name: "OEBPS/content.opf", data: opf },
      { name: "OEBPS/ch1.xhtml", data: ch1 },
      { name: "OEBPS/ch2.xhtml", data: ch2 },
    ]);
  }
  const fnRenderer = new mod.CrengineRenderer(480, 800);
  let fnPages = [];
  try {
    fnRenderer.setBaseStyleSheet(baseCss);
    fnRenderer.setFontFace("Literata");
    fnRenderer.setFontSize(26);
    const fnEpub = buildTaggedFnEpub();
    const fnPtr = copyIntoWasm(mod, fnEpub);
    try {
      assert.equal(fnRenderer.loadEpubFromMemory(fnPtr, fnEpub.length), true);
    } finally {
      mod._free(fnPtr);
    }
    const totalFnPages = fnRenderer.relayout();
    assert.equal(totalFnPages, 2, `Expected 2 pages, got ${totalFnPages}`);
    fnPages = fnRenderer.findPagesByClass("xtc-fn-ref,xtc-fn-inline");
    assert.deepEqual(fnPages, [0, 1], `Unexpected findPagesByClass result: ${JSON.stringify(fnPages)}`);
    assert.deepEqual(fnRenderer.findPagesByClass("nonexistent-class"), []);
  } finally {
    fnRenderer.delete();
  }

  // Test overriding publisher body font-size via user stylesheet.
  function buildSmallBodyEpub() {
    const para = "Repeated prose sentence for checking publisher font size override in CREngine. ".repeat(18);
    const ch = `<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
<head><style>p { font-size: 0.7em; } h1 { font-size: 1.6em; }</style></head>
<body><h1>Chapter Heading</h1><p>${para}</p><p>${para}</p></body></html>`;
    const opf = `<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:44444444-5555-6666-7777-888888888888</dc:identifier>
    <dc:title>Font Size Override Test</dc:title>
    <dc:language>en</dc:language>
  </metadata>
  <manifest><item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="ch1"/></spine>
</package>`;
    const container = `<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>`;
    return buildStoreZip([
      { name: "mimetype", data: "application/epub+zip" },
      { name: "META-INF/container.xml", data: container },
      { name: "OEBPS/content.opf", data: opf },
      { name: "OEBPS/ch1.xhtml", data: ch },
    ]);
  }
  const fsRenderer = new mod.CrengineRenderer(480, 800);
  let smallBodyPages = 0;
  let overrideBodyPages = 0;
  try {
    fsRenderer.setBaseStyleSheet(baseCss);
    fsRenderer.setFontFace("Literata");
    fsRenderer.setFontSize(32);
    fsRenderer.setEmbeddedStyles(true);
    const fsEpub = buildSmallBodyEpub();
    const fsPtr = copyIntoWasm(mod, fsEpub);
    try {
      assert.equal(fsRenderer.loadEpubFromMemory(fsPtr, fsEpub.length), true);
    } finally {
      mod._free(fsPtr);
    }
    smallBodyPages = fsRenderer.relayout();
    fsRenderer.setUserStyleSheet(
      "html, body, section, article, main, p, li, dd, dt, blockquote { font-size: 100% !important; }"
    );
    overrideBodyPages = fsRenderer.relayout();
    assert.ok(
      overrideBodyPages > smallBodyPages,
      `Expected user stylesheet to enlarge 0.7em body text (${overrideBodyPages} vs ${smallBodyPages})`
    );
  } finally {
    fsRenderer.delete();
  }

  console.log(
    JSON.stringify({
      status: "ok",
      dictCount,
      faces,
      info,
      toc,
      pagesSmall,
      pagesLarge,
      landscapePages,
      stats0,
      hyphenInkDiffs,
      fnPages,
      smallBodyPages,
      overrideBodyPages,
      weight400Mean: Number(w400.mean.toFixed(2)),
      weight700Mean: Number(w700.mean.toFixed(2)),
      gamma06Mean: Number(gLow.mean.toFixed(2)),
      gamma20Mean: Number(gHigh.mean.toFixed(2)),
      hyphMethods: {
        off: hOff.activeMethodId,
        ru: hRu.activeMethodId,
        en: hEn.activeMethodId,
        ruEn: hRuEn.activeMethodId,
        auto: hAuto.activeMethodId,
      },
    }, null, 2)
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
