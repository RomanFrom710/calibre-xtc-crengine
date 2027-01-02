/*
 * Browser-side RPC bridge running inside Calibre's Qt WebEngine.
 * Communicates with Python's ephemeral 127.0.0.1 HTTP server using raw binary
 * transfers (no Base64 overhead).
 */
(function () {
  "use strict";

  const params = new URLSearchParams(window.location.search);
  const TOKEN = params.get("token") || "";
  const BASE = window.location.origin;

  let mod = null;
  let renderer = null;
  let ready = false;
  let currentWidth = 480;
  let currentHeight = 800;

  // Reusable typed-array buffers for fast V8 JIT dithering without per-page allocations.
  const IGNORE_PUBLISHER_FONT_SIZE_CSS =
    "html, body, section, article, main, p, li, dd, dt, blockquote { font-size: 100% !important; }";
  const BAYER_4X4 = new Uint8Array([
    8, 136, 40, 168,
    200, 72, 232, 104,
    56, 184, 24, 152,
    248, 120, 216, 88,
  ]);
  let ditherOutBuf = null;
  let ditherErrRow0 = null;
  let ditherErrRow1 = null;
  let ditherErrRow2 = null;

  function ensureDitherBuffers(width, height) {
    const total = width * height;
    if (!ditherOutBuf || ditherOutBuf.length !== total) {
      ditherOutBuf = new Uint8Array(total);
    }
    if (!ditherErrRow0 || ditherErrRow0.length !== width) {
      ditherErrRow0 = new Float32Array(width);
      ditherErrRow1 = new Float32Array(width);
      ditherErrRow2 = new Float32Array(width);
    }
  }

  function ditherGray8(src, width, height, bits, ditherMode, ditherStrength, darkMode) {
    ensureDitherBuffers(width, height);
    const out = ditherOutBuf;
    const total = width * height;
    const mode = String(ditherMode || "floyd-steinberg").toLowerCase();
    const rawStrength = ditherStrength == null ? 0.7 : Number(ditherStrength);
    const factor = Math.max(0, Math.min(1, Number.isFinite(rawStrength) ? rawStrength : 0.7));
    const is1Bit = bits === 1;

    if (
      mode === "threshold" ||
      mode === "none" ||
      mode === "crengine-images-only" ||
      factor <= 0
    ) {
      if (is1Bit) {
        for (let i = 0; i < total; i++) {
          const v = darkMode ? 255 - src[i] : src[i];
          out[i] = v >= 128 ? 255 : 0;
        }
      } else {
        for (let i = 0; i < total; i++) {
          const v = darkMode ? 255 - src[i] : src[i];
          out[i] = v >= 192 ? 255 : v >= 128 ? 170 : v >= 64 ? 85 : 0;
        }
      }
      return out;
    }

    if (mode === "ordered") {
      const spread = (is1Bit ? 255.0 : 85.0) * factor;
      for (let y = 0; y < height; y++) {
        const row = y * width;
        const bayerRow = (y & 3) * 4;
        for (let x = 0; x < width; x++) {
          const idx = row + x;
          const v = darkMode ? 255 - src[idx] : src[idx];
          const bayerNorm = (BAYER_4X4[bayerRow + (x & 3)] - 128.0) / 256.0;
          const adj = v + bayerNorm * spread;
          if (is1Bit) {
            out[idx] = adj >= 128.0 ? 255 : 0;
          } else {
            out[idx] = adj >= 192.0 ? 255 : adj >= 128.0 ? 170 : adj >= 64.0 ? 85 : 0;
          }
        }
      }
      return out;
    }

    if (mode === "atkinson") {
      let r0 = ditherErrRow0;
      let r1 = ditherErrRow1;
      let r2 = ditherErrRow2;
      r0.fill(0);
      r1.fill(0);
      r2.fill(0);
      const f8 = factor / 8.0;
      for (let y = 0; y < height; y++) {
        const row = y * width;
        const hasNext1 = y + 1 < height;
        const hasNext2 = y + 2 < height;
        for (let x = 0; x < width; x++) {
          const idx = row + x;
          const old = (darkMode ? 255 - src[idx] : src[idx]) + r0[x];
          let nv;
          if (is1Bit) {
            nv = old >= 128.0 ? 255 : 0;
          } else {
            nv = old >= 192.0 ? 255 : old >= 128.0 ? 170 : old >= 64.0 ? 85 : 0;
          }
          out[idx] = nv;
          const err = (old - nv) * f8;
          if (err !== 0) {
            if (x + 1 < width) r0[x + 1] += err;
            if (x + 2 < width) r0[x + 2] += err;
            if (hasNext1) {
              if (x > 0) r1[x - 1] += err;
              r1[x] += err;
              if (x + 1 < width) r1[x + 1] += err;
            }
            if (hasNext2) {
              r2[x] += err;
            }
          }
        }
        const tmp = r0;
        r0 = r1;
        r1 = r2;
        r2 = tmp;
        r2.fill(0);
      }
      return out;
    }

    // Default: Floyd-Steinberg error diffusion with two rolling error rows.
    let r0 = ditherErrRow0;
    let r1 = ditherErrRow1;
    r0.fill(0);
    r1.fill(0);
    const f16 = factor / 16.0;
    for (let y = 0; y < height; y++) {
      const row = y * width;
      const hasNext = y + 1 < height;
      for (let x = 0; x < width; x++) {
        const idx = row + x;
        const old = (darkMode ? 255 - src[idx] : src[idx]) + r0[x];
        let nv;
        if (is1Bit) {
          nv = old >= 128.0 ? 255 : 0;
        } else {
          nv = old >= 192.0 ? 255 : old >= 128.0 ? 170 : old >= 64.0 ? 85 : 0;
        }
        out[idx] = nv;
        const err = (old - nv) * f16;
        if (err !== 0) {
          if (x + 1 < width) r0[x + 1] += err * 7.0;
          if (hasNext) {
            if (x > 0) r1[x - 1] += err * 3.0;
            r1[x] += err * 5.0;
            if (x + 1 < width) r1[x + 1] += err;
          }
        }
      }
      const tmp = r0;
      r0 = r1;
      r1 = tmp;
      r1.fill(0);
    }
    return out;
  }

  function authHeaders(extra) {
    return Object.assign({ "X-XTC-Token": TOKEN }, extra || {});
  }

  async function cancelBody(resp) {
    try {
      if (resp && resp.body) {
        await resp.body.cancel();
      }
    } catch (_) {
      // Ignore stream cancellation errors.
    }
  }

  async function apiGetBinary(path) {
    const resp = await fetch(BASE + path, {
      cache: "no-store",
      headers: authHeaders(),
    });
    if (!resp.ok) {
      await cancelBody(resp);
      throw new Error(`GET ${path} failed with HTTP ${resp.status}`);
    }
    return new Uint8Array(await resp.arrayBuffer());
  }

  async function apiGetText(path) {
    const resp = await fetch(BASE + path, {
      cache: "no-store",
      headers: authHeaders(),
    });
    if (!resp.ok) {
      await cancelBody(resp);
      throw new Error(`GET ${path} failed with HTTP ${resp.status}`);
    }
    return resp.text();
  }

  async function apiPostJson(path, payload) {
    const resp = await fetch(BASE + path, {
      method: "POST",
      cache: "no-store",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      await cancelBody(resp);
      throw new Error(`POST ${path} failed with HTTP ${resp.status}`);
    }
    // Always consume the response body so Chromium closes the Mojo DataPipe FD.
    await resp.arrayBuffer();
  }

  async function apiPostBinary(path, uint8Data, metaHeaders) {
    const resp = await fetch(BASE + path, {
      method: "POST",
      cache: "no-store",
      headers: authHeaders(
        Object.assign({ "Content-Type": "application/octet-stream" }, metaHeaders || {})
      ),
      body: uint8Data,
    });
    if (!resp.ok) {
      await cancelBody(resp);
      throw new Error(`POST ${path} failed with HTTP ${resp.status}`);
    }
    // Always consume the response body so Chromium closes the Mojo DataPipe FD.
    await resp.arrayBuffer();
  }

  function withWasmBuffer(bytes, fn) {
    const ptr = mod._malloc(bytes.length);
    if (!ptr) {
      throw new Error(`WASM malloc failed for ${bytes.length} bytes`);
    }
    try {
      mod.HEAPU8.set(bytes, ptr);
      return fn(ptr, bytes.length);
    } finally {
      mod._free(ptr);
    }
  }

  function applySettings(settings) {
    if (!renderer || !settings) return;
    const w = settings.width || currentWidth;
    const h = settings.height || currentHeight;
    if (w !== currentWidth || h !== currentHeight) {
      currentWidth = w;
      currentHeight = h;
      renderer.setSize(w, h);
    }
    if (settings.margins) {
      const m = settings.margins;
      renderer.setMargins(m.left || 0, m.top || 0, m.right || 0, m.bottom || 0);
    }
    if (settings.fontFace) {
      renderer.setFontFace(String(settings.fontFace));
    }
    if (typeof settings.fallbackFonts === "string") {
      renderer.setFallbackFonts(settings.fallbackFonts);
    }
    if (settings.fontSize != null) {
      renderer.setFontSize(Number(settings.fontSize));
    }
    if (settings.fontWeight != null) {
      renderer.setFontWeight(Number(settings.fontWeight));
    }
    if (settings.fontGamma != null) {
      renderer.setFontGamma(Number(settings.fontGamma));
    }
    if (settings.fontHinting != null) {
      renderer.setFontHinting(Number(settings.fontHinting));
    }
    if (settings.lineHeight != null) {
      renderer.setInterlineSpace(Number(settings.lineHeight));
    }
    if (settings.textAlign) {
      renderer.setTextAlign(String(settings.textAlign));
    }
    if (settings.footnotes != null) {
      renderer.setFootnotes(Boolean(settings.footnotes));
    }
    if (settings.embeddedStyles != null) {
      renderer.setEmbeddedStyles(Boolean(settings.embeddedStyles));
    }
    if (settings.ignorePublisherFontSize != null) {
      renderer.setUserStyleSheet(
        settings.ignorePublisherFontSize ? IGNORE_PUBLISHER_FONT_SIZE_CSS : ""
      );
    }
    if (settings.embeddedFonts != null) {
      renderer.setEmbeddedFonts(Boolean(settings.embeddedFonts));
    }
    if (settings.hyphenation != null) {
      renderer.setHyphenation(String(settings.hyphenation));
    }
  }

  async function initBridge() {
    mod = await window.CREngineNG({
      locateFile: function (file) {
        return `${BASE}/wasm/${file}`;
      },
    });

    // Load bundled hyphenation patterns
    const hyphListResp = await fetch(`${BASE}/assets/hyph/list`, {
      cache: "no-store",
      headers: authHeaders(),
    });
    if (hyphListResp.ok) {
      const patterns = await hyphListResp.json();
      for (const name of patterns) {
        const raw = await apiGetBinary(`/assets/hyph/${encodeURIComponent(name)}`);
        withWasmBuffer(raw, (ptr, len) => mod.registerHyphenationPattern(ptr, len, name));
      }
      mod.initHyphenationDir();
    } else {
      await cancelBody(hyphListResp);
    }

    // Load bundled fallback fonts
    const fontListResp = await fetch(`${BASE}/assets/fonts/list`, {
      cache: "no-store",
      headers: authHeaders(),
    });
    if (fontListResp.ok) {
      const fonts = await fontListResp.json();
      for (const name of fonts) {
        const raw = await apiGetBinary(`/assets/fonts/${encodeURIComponent(name)}`);
        withWasmBuffer(raw, (ptr, len) => mod.registerFontFromMemory(ptr, len, name));
      }
    } else {
      await cancelBody(fontListResp);
    }

    renderer = new mod.CrengineRenderer(currentWidth, currentHeight);
    try {
      const baseCss = await apiGetText("/assets/css/epub.css");
      renderer.setBaseStyleSheet(baseCss);
    } catch (_) {
      // Base CSS is optional if missing.
    }

    ready = true;
    await apiPostJson("/ready", {
      faces: mod.listFontFaces(),
      dicts: mod.listHyphenationDicts(),
    });
  }

  async function handleCommand(cmd) {
    if (!ready) {
      await apiPostJson(`/result/${cmd.id}`, { ok: false, error: "Bridge not ready" });
      return;
    }
    try {
      switch (cmd.op) {
        case "register_font": {
          const raw = await apiGetBinary(`/font/${encodeURIComponent(cmd.key)}`);
          const ok = withWasmBuffer(raw, (ptr, len) =>
            mod.registerFontFromMemory(ptr, len, cmd.filename || cmd.key)
          );
          await apiPostJson(`/result/${cmd.id}`, { ok, faces: mod.listFontFaces() });
          break;
        }
        case "load_epub": {
          if (cmd.settings) {
            applySettings(cmd.settings);
          }
          const epub = await apiGetBinary(`/epub/${encodeURIComponent(cmd.key)}`);
          const loaded = withWasmBuffer(epub, (ptr, len) =>
            renderer.loadEpubFromMemory(ptr, len)
          );
          if (!loaded) {
            throw new Error("crengine-ng failed to parse EPUB");
          }
          const pageCount = renderer.relayout();
          await apiPostJson(`/result/${cmd.id}`, {
            ok: true,
            pageCount,
            info: renderer.getDocumentInfo(),
            toc: renderer.getToc(),
            hyph: renderer.getActiveHyphenationInfo(),
          });
          break;
        }
        case "apply_settings": {
          applySettings(cmd.settings);
          const pageCount = renderer.relayout();
          await apiPostJson(`/result/${cmd.id}`, {
            ok: true,
            pageCount,
            toc: renderer.getToc(),
            hyph: renderer.getActiveHyphenationInfo(),
          });
          break;
        }
        case "render_page": {
          const idx = Number(cmd.pageIndex || 0);
          const view = renderer.renderPageGray8(idx);
          if (!view || view.length === 0) {
            throw new Error(`Empty frame for page ${idx}`);
          }
          // Copy or dither out of WASM heap before fetch transfers asynchronously.
          const bits = cmd.bits === 1 || cmd.bits === 2 ? cmd.bits : 0;
          const payload = bits
            ? ditherGray8(
                view,
                currentWidth,
                currentHeight,
                bits,
                cmd.ditherMode,
                cmd.ditherStrength,
                Boolean(cmd.darkMode)
              )
            : new Uint8Array(view);
          await apiPostBinary(`/frame/${cmd.id}`, payload, {
            "X-Page-Width": String(currentWidth),
            "X-Page-Height": String(currentHeight),
            "X-Page-Index": String(idx),
          });
          break;
        }
        case "find_pages_by_class": {
          const pages = renderer.findPagesByClass(String(cmd.classes || ""));
          await apiPostJson(`/result/${cmd.id}`, { ok: true, pages });
          break;
        }
        default:
          throw new Error(`Unknown command: ${cmd.op}`);
      }
    } catch (err) {
      await apiPostJson(`/result/${cmd.id}`, {
        ok: false,
        error: err && err.message ? err.message : String(err),
      });
    }
  }

  // Exposed so Python can trigger commands cleanly via runJavaScript without polling.
  window.__xtcBridgeExec = function (cmd) {
    handleCommand(cmd);
  };

  initBridge().catch(async (err) => {
    const msg = err && err.stack ? err.stack : String(err);
    try {
      await apiPostJson("/ready", { error: msg });
    } catch (_) {
      console.error("Failed to report bridge init error:", msg);
    }
  });
})();
