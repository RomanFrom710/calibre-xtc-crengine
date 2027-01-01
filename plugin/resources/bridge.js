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

  function authHeaders(extra) {
    return Object.assign({ "X-XTC-Token": TOKEN }, extra || {});
  }

  async function apiGetBinary(path) {
    const resp = await fetch(BASE + path, { headers: authHeaders() });
    if (!resp.ok) {
      throw new Error(`GET ${path} failed with HTTP ${resp.status}`);
    }
    return new Uint8Array(await resp.arrayBuffer());
  }

  async function apiGetText(path) {
    const resp = await fetch(BASE + path, { headers: authHeaders() });
    if (!resp.ok) {
      throw new Error(`GET ${path} failed with HTTP ${resp.status}`);
    }
    return resp.text();
  }

  async function apiPostJson(path, payload) {
    const resp = await fetch(BASE + path, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      throw new Error(`POST ${path} failed with HTTP ${resp.status}`);
    }
    return resp;
  }

  async function apiPostBinary(path, uint8Data, metaHeaders) {
    const resp = await fetch(BASE + path, {
      method: "POST",
      headers: authHeaders(
        Object.assign({ "Content-Type": "application/octet-stream" }, metaHeaders || {})
      ),
      body: uint8Data,
    });
    if (!resp.ok) {
      throw new Error(`POST ${path} failed with HTTP ${resp.status}`);
    }
    return resp;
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
    const hyphListResp = await fetch(`${BASE}/assets/hyph/list`, { headers: authHeaders() });
    if (hyphListResp.ok) {
      const patterns = await hyphListResp.json();
      for (const name of patterns) {
        const raw = await apiGetBinary(`/assets/hyph/${encodeURIComponent(name)}`);
        withWasmBuffer(raw, (ptr, len) => mod.registerHyphenationPattern(ptr, len, name));
      }
      mod.initHyphenationDir();
    }

    // Load bundled fallback fonts
    const fontListResp = await fetch(`${BASE}/assets/fonts/list`, { headers: authHeaders() });
    if (fontListResp.ok) {
      const fonts = await fontListResp.json();
      for (const name of fonts) {
        const raw = await apiGetBinary(`/assets/fonts/${encodeURIComponent(name)}`);
        withWasmBuffer(raw, (ptr, len) => mod.registerFontFromMemory(ptr, len, name));
      }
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
          // Copy out of WASM heap before fetch transfers asynchronously.
          const copy = new Uint8Array(view);
          await apiPostBinary(`/frame/${cmd.id}`, copy, {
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
