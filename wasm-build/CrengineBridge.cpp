/*
 * Copyright (C) 2026 Raman Chalei <romanchaley@gmail.com>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * Clean-room Embind bridge exposing official crengine-ng 0.9.15 to JavaScript.
 */

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <set>
#include <sstream>
#include <string>
#include <sys/stat.h>
#include <vector>

#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <crhyphman.h>
#include <crlog.h>
#include <crprops.h>
#include <lvdocview.h>
#include <lvdocviewprops.h>
#include <lvfntman.h>
#include <lvgraydrawbuf.h>
#include <lvstreamutils.h>
#include <ldomdocument.h>
#include <ldomnode.h>
#include <ldomxpointer.h>
#include <lvtocitem.h>
#include <textlang.h>

using emscripten::val;

namespace {

constexpr const char* kFontDir = "/fonts";
constexpr const char* kHyphDir = "/hyph";

std::string toLowerAscii(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}

bool ensureDir(const char* path) {
    if (mkdir(path, 0755) == 0 || errno == EEXIST) {
        return true;
    }
    return false;
}

std::string sanitizeFilename(const std::string& name) {
    std::string out;
    out.reserve(name.size());
    for (unsigned char c : name) {
        if (c == '/' || c == '\\' || c == '\0') {
            out.push_back('_');
        } else {
            out.push_back(static_cast<char>(c));
        }
    }
    if (out.empty() || out == "." || out == "..") {
        return "asset.bin";
    }
    return out;
}

bool writeMemoryFile(const std::string& path, uintptr_t ptr, int len) {
    if (ptr == 0 || len <= 0) {
        return false;
    }
    FILE* f = std::fopen(path.c_str(), "wb");
    if (!f) {
        return false;
    }
    const size_t written = std::fwrite(reinterpret_cast<const void*>(ptr), 1, static_cast<size_t>(len), f);
    std::fclose(f);
    return written == static_cast<size_t>(len);
}

void ensureFontManager() {
    if (!fontMan) {
        InitFontManager(lString8(""), false);
    }
}

void walkToc(LVTocItem* item, val& out) {
    if (!item) {
        return;
    }
    if (item->getLevel() > 0) {
        val entry = val::object();
        entry.set("title", std::string(LCSTR(item->getName())));
        entry.set("page", item->getPage());
        entry.set("level", item->getLevel());
        out.call<void>("push", entry);
    }
    for (int i = 0; i < item->getChildCount(); ++i) {
        walkToc(item->getChild(i), out);
    }
}

std::string readDocProp(LVDocView* view, const char* key) {
    if (!view) {
        return "";
    }
    if (ldomDocument* doc = view->getDocument()) {
        CRPropRef dp = doc->getProps();
        if (!dp.isNull()) {
            lString32 v = dp->getStringDef(key);
            if (!v.empty()) {
                return std::string(LCSTR(v));
            }
        }
    }
    CRPropRef p = view->getDocProps();
    if (!p.isNull()) {
        lString32 v = p->getStringDef(key);
        if (!v.empty()) {
            return std::string(LCSTR(v));
        }
    }
    return "";
}

HyphDictionary* findHyphDictForMode(const std::string& modeLower) {
    HyphDictionaryList* list = HyphMan::getDictList();
    if (!list) {
        return nullptr;
    }
    const std::string expectedFile = "hyph-" + modeLower + ".pattern";
    for (int i = 0; i < list->length(); ++i) {
        HyphDictionary* dict = list->get(i);
        if (!dict || dict->getType() == HDT_NONE || dict->getType() == HDT_ALGORITHM ||
            dict->getType() == HDT_SOFTHYPHENS) {
            continue;
        }
        const std::string id = toLowerAscii(std::string(LCSTR(dict->getId())));
        const std::string lang = toLowerAscii(std::string(LCSTR(dict->getLangTag())));
        const std::string fname = toLowerAscii(std::string(LCSTR(dict->getFilename())));
        if (id == expectedFile || id == modeLower || lang == modeLower) {
            return dict;
        }
        if (fname.size() >= expectedFile.size() &&
            fname.compare(fname.size() - expectedFile.size(), expectedFile.size(), expectedFile) == 0) {
            return dict;
        }
    }
    // Prefix fallback for tags like "ru" -> "ru-RU" or "de" -> "de-1996".
    for (int i = 0; i < list->length(); ++i) {
        HyphDictionary* dict = list->get(i);
        if (!dict || dict->getType() == HDT_NONE || dict->getType() == HDT_ALGORITHM ||
            dict->getType() == HDT_SOFTHYPHENS) {
            continue;
        }
        const std::string lang = toLowerAscii(std::string(LCSTR(dict->getLangTag())));
        if (lang.find(',') == std::string::npos &&
            lang.size() > modeLower.size() &&
            lang.compare(0, modeLower.size(), modeLower) == 0 &&
            lang[modeLower.size()] == '-') {
            return dict;
        }
    }
    return nullptr;
}

std::string normalizeBaseLang(const std::string& rawLang) {
    std::string cleaned = toLowerAscii(rawLang);
    std::replace(cleaned.begin(), cleaned.end(), '_', '-');
    while (!cleaned.empty() && std::isspace(static_cast<unsigned char>(cleaned.front()))) {
        cleaned.erase(cleaned.begin());
    }
    while (!cleaned.empty() && std::isspace(static_cast<unsigned char>(cleaned.back()))) {
        cleaned.pop_back();
    }
    if (cleaned.empty()) {
        return "en-US";
    }
    if (cleaned == "ru" || cleaned == "ru-ru") {
        return "ru-RU";
    }
    if (cleaned == "en" || cleaned == "en-us") {
        return "en-US";
    }
    if (cleaned == "en-gb") {
        return "en-GB";
    }
    if (cleaned == "uk" || cleaned == "uk-ua") {
        return "uk";
    }
    if (cleaned == "de" || cleaned == "de-de" || cleaned == "de-1996") {
        return "de-1996";
    }
    return rawLang;
}

bool registerFontFromMemory(uintptr_t ptr, int len, std::string filename) {
    ensureFontManager();
    if (!ensureDir(kFontDir)) {
        return false;
    }
    const std::string path = std::string(kFontDir) + "/" + sanitizeFilename(filename);
    if (!writeMemoryFile(path, ptr, len)) {
        return false;
    }
    return fontMan->RegisterFont(lString8(path.c_str()));
}

val listFontFaces() {
    ensureFontManager();
    val out = val::array();
    lString32Collection faces;
    fontMan->getFaceList(faces);
    for (int i = 0; i < faces.length(); ++i) {
        out.call<void>("push", std::string(LCSTR(faces[i])));
    }
    return out;
}

bool registerHyphenationPattern(uintptr_t ptr, int len, std::string filename) {
    if (!ensureDir(kHyphDir)) {
        return false;
    }
    const std::string path = std::string(kHyphDir) + "/" + sanitizeFilename(filename);
    return writeMemoryFile(path, ptr, len);
}

int initHyphenationDir() {
    ensureDir(kHyphDir);
    HyphMan::initDictionaries(lString32(U"/hyph/"), true);
    HyphDictionaryList* list = HyphMan::getDictList();
    if (!list) {
        return 0;
    }
    int count = 0;
    for (int i = 0; i < list->length(); ++i) {
        HyphDictionary* dict = list->get(i);
        if (dict && dict->getType() != HDT_NONE && dict->getType() != HDT_ALGORITHM &&
            dict->getType() != HDT_SOFTHYPHENS) {
            ++count;
        }
    }
    return count;
}

val listHyphenationDicts() {
    val out = val::array();
    HyphDictionaryList* list = HyphMan::getDictList();
    if (!list) {
        return out;
    }
    for (int i = 0; i < list->length(); ++i) {
        HyphDictionary* dict = list->get(i);
        if (!dict) {
            continue;
        }
        val entry = val::object();
        entry.set("id", std::string(LCSTR(dict->getId())));
        entry.set("langTag", std::string(LCSTR(dict->getLangTag())));
        entry.set("title", std::string(LCSTR(dict->getTitle())));
        entry.set("filename", std::string(LCSTR(dict->getFilename())));
        entry.set("type", static_cast<int>(dict->getType()));
        out.call<void>("push", entry);
    }
    return out;
}

}  // namespace

class CrengineRenderer {
public:
    CrengineRenderer(int width, int height)
        : m_w(std::max(16, width))
        , m_h(std::max(16, height)) {
        ensureFontManager();
        m_view.reset(new LVDocView(8, true));
        m_view->Resize(m_w, m_h);
        m_buf.reset(new LVGrayDrawBuf(m_w, m_h, 8));
        applyInitialProps();
    }

    ~CrengineRenderer() {
        m_view.reset();
        m_buf.reset();
    }

    void setBaseStyleSheet(std::string css) {
        m_baseCss = std::move(css);
        applyCombinedStyleSheet();
        m_layoutDirty = true;
    }

    void setUserStyleSheet(std::string css) {
        m_userCss = std::move(css);
        applyCombinedStyleSheet();
        m_layoutDirty = true;
    }

    bool loadEpubFromMemory(uintptr_t ptr, int len) {
        if (ptr == 0 || len <= 0) {
            return false;
        }
        LVStreamRef stream = LVCreateMemoryStream(
            reinterpret_cast<void*>(ptr), static_cast<int>(len), true, LVOM_READ);
        if (stream.isNull()) {
            return false;
        }
        m_view->setShowCover(false);
        const bool ok = m_view->LoadDocument(stream, U"book.epub", false);
        if (!ok) {
            m_docLoaded = false;
            return false;
        }
        m_docLoaded = true;
        m_view->setShowCover(false);
        applyCombinedStyleSheet();
        applyHyphenationMode();
        m_layoutDirty = true;
        relayout();
        return true;
    }

    void setSize(int width, int height) {
        const int w = std::max(16, width);
        const int h = std::max(16, height);
        if (w == m_w && h == m_h) {
            return;
        }
        m_w = w;
        m_h = h;
        m_view->Resize(m_w, m_h);
        m_buf.reset(new LVGrayDrawBuf(m_w, m_h, 8));
        m_layoutDirty = true;
    }

    void setMargins(int left, int top, int right, int bottom) {
        CRPropRef p = m_view->propsGetCurrent();
        p->setInt(PROP_PAGE_MARGIN_LEFT, std::max(0, left));
        p->setInt(PROP_PAGE_MARGIN_TOP, std::max(0, top));
        p->setInt(PROP_PAGE_MARGIN_RIGHT, std::max(0, right));
        p->setInt(PROP_PAGE_MARGIN_BOTTOM, std::max(0, bottom));
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setFontFace(std::string face) {
        m_view->setDefaultFontFace(lString8(face.c_str()));
        CRPropRef p = m_view->propsGetCurrent();
        p->setString(PROP_FONT_FACE, lString8(face.c_str()));
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setFallbackFonts(std::string facesCsv) {
        CRPropRef p = m_view->propsGetCurrent();
        p->setString(PROP_FALLBACK_FONT_FACES, lString8(facesCsv.c_str()));
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setFontSize(int px) {
        const int clamped = std::max(8, std::min(128, px));
        m_view->setFontSize(clamped);
        CRPropRef p = m_view->propsGetCurrent();
        p->setInt(PROP_FONT_SIZE, clamped);
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setFontWeight(int weight) {
        const int clamped = std::max(100, std::min(950, weight));
        CRPropRef p = m_view->propsGetCurrent();
        p->setInt(PROP_FONT_BASE_WEIGHT, clamped);
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setFontGamma(double gamma) {
        const double clamped = std::max(0.30, std::min(4.00, gamma));
        char buf[32];
        std::snprintf(buf, sizeof(buf), "%.2f", clamped);
        CRPropRef p = m_view->propsGetCurrent();
        p->setString(PROP_FONT_GAMMA, lString8(buf));
        m_view->propsApply(p);
        if (fontMan) {
            fontMan->SetGamma(clamped);
        }
    }

    void setFontHinting(int mode) {
        const int clamped = std::max(0, std::min(2, mode));
        CRPropRef p = m_view->propsGetCurrent();
        p->setInt(PROP_FONT_HINTING, clamped);
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setInterlineSpace(int percent) {
        const int clamped = std::max(80, std::min(250, percent));
        m_view->setDefaultInterlineSpace(clamped);
        CRPropRef p = m_view->propsGetCurrent();
        p->setInt(PROP_INTERLINE_SPACE, clamped);
        m_view->propsApply(p);
        m_layoutDirty = true;
    }

    void setTextAlign(std::string align) {
        std::string mode = toLowerAscii(std::move(align));
        if (mode != "justify" && mode != "left" && mode != "right" && mode != "center" &&
            mode != "book") {
            mode = "justify";
        }
        m_textAlign = mode;
        applyCombinedStyleSheet();
        m_layoutDirty = true;
    }

    void setFootnotes(bool enabled) {
        CRPropRef p = m_view->propsGetCurrent();
        p->setBool(PROP_FOOTNOTES, enabled);
        m_view->propsApply(p);
        if (ldomDocument* doc = m_view->getDocument()) {
            doc->setDocFlag(DOC_FLAG_ENABLE_FOOTNOTES, enabled);
        }
        m_layoutDirty = true;
    }

    void setEmbeddedStyles(bool enabled) {
        CRPropRef p = m_view->propsGetCurrent();
        p->setBool(PROP_EMBEDDED_STYLES, enabled);
        m_view->propsApply(p);
        if (ldomDocument* doc = m_view->getDocument()) {
            doc->setDocFlag(DOC_FLAG_ENABLE_INTERNAL_STYLES, enabled);
        }
        m_layoutDirty = true;
    }

    void setEmbeddedFonts(bool enabled) {
        CRPropRef p = m_view->propsGetCurrent();
        p->setBool(PROP_EMBEDDED_FONTS, enabled);
        m_view->propsApply(p);
        if (ldomDocument* doc = m_view->getDocument()) {
            doc->setDocFlag(DOC_FLAG_ENABLE_DOC_FONTS, enabled);
        }
        m_layoutDirty = true;
    }

    void setHyphenation(std::string mode) {
        m_hyphMode = std::move(mode);
        applyHyphenationMode();
        m_layoutDirty = true;
    }

    int relayout() {
        if (!m_docLoaded) {
            return 0;
        }
        m_view->Render(0, 0, nullptr);
        m_layoutDirty = false;
        return m_view->getPageCount();
    }

    int getPageCount() {
        if (!m_docLoaded) {
            return 0;
        }
        if (m_layoutDirty) {
            return relayout();
        }
        return m_view->getPageCount();
    }

    val renderPageGray8(int pageIndex) {
        if (!m_docLoaded) {
            return val::undefined();
        }
        if (m_layoutDirty) {
            relayout();
        }
        const int count = m_view->getPageCount();
        if (count <= 0) {
            return val::undefined();
        }
        const int clamped = std::max(0, std::min(count - 1, pageIndex));
        m_view->goToPage(clamped, true, false);
        m_buf->Clear(0xFFFFFF);
        m_view->Draw(*m_buf, false);

        const int rowSize = m_buf->GetRowSize();
        const int totalBytes = m_w * m_h;
        if (rowSize == m_w) {
            lUInt8* data = m_buf->GetScanLine(0);
            return val(emscripten::typed_memory_view(totalBytes, data));
        }
        m_packedFrame.resize(static_cast<size_t>(totalBytes));
        for (int y = 0; y < m_h; ++y) {
            std::memcpy(
                m_packedFrame.data() + static_cast<size_t>(y) * m_w,
                m_buf->GetScanLine(y),
                static_cast<size_t>(m_w));
        }
        return val(emscripten::typed_memory_view(totalBytes, m_packedFrame.data()));
    }

    val getDocumentInfo() {
        val info = val::object();
        info.set("title", readDocProp(m_view.get(), DOC_PROP_TITLE));
        info.set("authors", readDocProp(m_view.get(), DOC_PROP_AUTHORS));
        info.set("series", readDocProp(m_view.get(), DOC_PROP_SERIES_NAME));
        info.set("language", readDocProp(m_view.get(), DOC_PROP_LANGUAGE));
        info.set("pageCount", getPageCount());
        return info;
    }

    val getToc() {
        val arr = val::array();
        if (!m_docLoaded) {
            return arr;
        }
        if (m_layoutDirty) {
            relayout();
        }
        if (LVTocItem* root = m_view->getToc()) {
            walkToc(root, arr);
        }
        return arr;
    }

    val findPagesByClass(std::string classTokensCsv) {
        val arr = val::array();
        if (!m_docLoaded) {
            return arr;
        }
        std::vector<std::string> wanted;
        std::stringstream ss(classTokensCsv);
        std::string item;
        while (std::getline(ss, item, ',')) {
            size_t start = 0;
            while (start < item.size() && std::isspace(static_cast<unsigned char>(item[start]))) {
                ++start;
            }
            size_t end = item.size();
            while (end > start && std::isspace(static_cast<unsigned char>(item[end - 1]))) {
                --end;
            }
            if (end > start) {
                wanted.push_back(toLowerAscii(item.substr(start, end - start)));
            }
        }
        if (wanted.empty()) {
            return arr;
        }
        if (m_layoutDirty) {
            relayout();
        }
        ldomDocument* doc = m_view->getDocument();
        const int pageCount = m_view->getPageCount();
        if (!doc || pageCount <= 0) {
            return arr;
        }
        ldomNode* root = doc->getRootNode();
        if (!root) {
            return arr;
        }
        std::set<int> pages;
        std::vector<ldomNode*> stack;
        stack.push_back(root);
        while (!stack.empty()) {
            ldomNode* node = stack.back();
            stack.pop_back();
            if (!node || !node->isElement()) {
                continue;
            }
            bool matched = false;
            const lString32 clsAttr = node->getAttributeValue("class");
            if (!clsAttr.empty()) {
                const std::string clsStr = toLowerAscii(std::string(LCSTR(clsAttr)));
                size_t pos = 0;
                while (pos < clsStr.size() && !matched) {
                    while (pos < clsStr.size() && std::isspace(static_cast<unsigned char>(clsStr[pos]))) {
                        ++pos;
                    }
                    size_t tokStart = pos;
                    while (pos < clsStr.size() && !std::isspace(static_cast<unsigned char>(clsStr[pos]))) {
                        ++pos;
                    }
                    if (pos > tokStart) {
                        const std::string tok = clsStr.substr(tokStart, pos - tokStart);
                        for (const std::string& w : wanted) {
                            if (tok == w) {
                                matched = true;
                                break;
                            }
                        }
                    }
                }
            }
            if (matched) {
                ldomNode* textNode = node->getFirstTextChild(true);
                ldomXPointer xp(textNode ? textNode : node, 0);
                lvPoint pt = xp.toPoint();
                if (pt.y >= 0) {
                    const int page = m_view->getBookmarkPage(xp);
                    if (page >= 0 && page < pageCount) {
                        pages.insert(page);
                    }
                }
                continue;
            }
            const int childCount = node->getChildCount();
            for (int i = childCount - 1; i >= 0; --i) {
                stack.push_back(node->getChildNode(static_cast<lUInt32>(i)));
            }
        }
        for (int p : pages) {
            arr.call<void>("push", p);
        }
        return arr;
    }

    val getActiveHyphenationInfo() {
        val info = val::object();
        info.set("mode", m_hyphMode);
        const lString32 mainLang = TextLangMan::getMainLang();
        info.set("mainLang", std::string(LCSTR(mainLang)));
        info.set("hyphEnabled", TextLangMan::getHyphenationEnabled());
        info.set("forceAlgorithmic", TextLangMan::getHyphenationForceAlgorithmic());
        info.set("embeddedLangs", TextLangMan::getEmbeddedLangsEnabled());
        std::string methodId;
        if (TextLangCfg* cfg = TextLangMan::getTextLangCfg(mainLang)) {
            if (HyphMethod* method = cfg->getHyphMethod()) {
                methodId = std::string(LCSTR(method->getId()));
            }
        }
        info.set("activeMethodId", methodId);
        return info;
    }

private:
    void applyInitialProps() {
        CRPropRef p = m_view->propsGetCurrent();
        p->setBool(PROP_PAGE_VIEW_MODE, true);
        p->setInt(PROP_LANDSCAPE_PAGES, 1);  // Never split landscape into 2 columns.
        p->setInt(PROP_STATUS_LINE, 0);
        p->setInt(PROP_FONT_ANTIALIASING, 2);  // font_aa_gray
        p->setInt(PROP_FONT_SHAPING, 2);       // full HarfBuzz shaping
        p->setInt(PROP_FONT_HINTING, 1);       // bytecode/auto hinting
        p->setBool(PROP_FONT_KERNING_ENABLED, true);
        p->setBool(PROP_FLOATING_PUNCTUATION, true);
        p->setInt(PROP_INTERLINE_SPACE, 120);
        p->setInt(PROP_FONT_SIZE, 32);
        p->setInt(PROP_FONT_BASE_WEIGHT, 400);
        p->setString(PROP_FONT_GAMMA, lString8("1.00"));
        p->setInt(PROP_PAGE_MARGIN_LEFT, 16);
        p->setInt(PROP_PAGE_MARGIN_TOP, 16);
        p->setInt(PROP_PAGE_MARGIN_RIGHT, 16);
        p->setInt(PROP_PAGE_MARGIN_BOTTOM, 16);
        p->setBool(PROP_FOOTNOTES, true);
        p->setBool(PROP_EMBEDDED_STYLES, true);
        p->setBool(PROP_EMBEDDED_FONTS, true);
        p->setColor(PROP_BACKGROUND_COLOR, 0xFFFFFF);
        p->setColor(PROP_FONT_COLOR, 0x000000);
        m_view->propsApply(p);
        m_view->setPageHeaderPosition(0);
        m_view->setPageHeaderInfo(0);
        m_view->setShowCover(false);
    }

    void applyCombinedStyleSheet() {
        std::ostringstream css;
        if (!m_baseCss.empty()) {
            css << m_baseCss << "\n";
        }
        // Keep inline code inline and preformatted blocks preformatted.
        css << "code, pre { font-family: \"Courier New\", \"DejaVu Sans Mono\", monospace; }\n";
        css << "code { display: inline; white-space: inherit; }\n";
        css << "pre { display: block; white-space: pre; }\n";
        if (m_textAlign != "book") {
            css << "body, p { text-align: " << m_textAlign << " !important; }\n";
        }
        if (!m_userCss.empty()) {
            css << m_userCss << "\n";
        }
        m_view->setStyleSheet(lString8(css.str().c_str()));
    }

    void applyHyphenationMode() {
        const std::string modeLower = toLowerAscii(m_hyphMode);
        CRPropRef p = m_view->propsGetCurrent();

        if (modeLower == "off" || modeLower == "none" || modeLower == "@none") {
            p->setBool(PROP_TEXTLANG_HYPHENATION_ENABLED, false);
            p->setBool(PROP_TEXTLANG_HYPH_FORCE_ALGORITHMIC, false);
            p->setBool(PROP_TEXTLANG_EMBEDDED_LANGS_ENABLED, false);
            p->setString(PROP_HYPHENATION_DICT, lString32(HYPH_DICT_ID_NONE));
            m_view->propsApply(p);
            return;
        }

        if (modeLower == "algorithmic" || modeLower == "@algorithm") {
            p->setBool(PROP_TEXTLANG_HYPHENATION_ENABLED, true);
            p->setBool(PROP_TEXTLANG_HYPH_FORCE_ALGORITHMIC, true);
            p->setBool(PROP_TEXTLANG_EMBEDDED_LANGS_ENABLED, false);
            p->setString(PROP_HYPHENATION_DICT, lString32(HYPH_DICT_ID_ALGORITHM));
            m_view->propsApply(p);
            return;
        }

        if (modeLower == "auto") {
            const std::string docLang = normalizeBaseLang(readDocProp(m_view.get(), DOC_PROP_LANGUAGE));
            p->setBool(PROP_TEXTLANG_HYPHENATION_ENABLED, true);
            p->setBool(PROP_TEXTLANG_HYPH_FORCE_ALGORITHMIC, false);
            p->setBool(PROP_TEXTLANG_EMBEDDED_LANGS_ENABLED, true);
            p->setString(PROP_TEXTLANG_MAIN_LANG, lString8(docLang.c_str()));
            if (HyphDictionary* dict = findHyphDictForMode(toLowerAscii(docLang))) {
                p->setString(PROP_HYPHENATION_DICT, dict->getId());
            }
            m_view->propsApply(p);
            return;
        }

        if (HyphDictionary* dict = findHyphDictForMode(modeLower)) {
            const lString32 langTag = dict->getLangTag();
            p->setBool(PROP_TEXTLANG_HYPHENATION_ENABLED, true);
            p->setBool(PROP_TEXTLANG_HYPH_FORCE_ALGORITHMIC, false);
            p->setBool(PROP_TEXTLANG_EMBEDDED_LANGS_ENABLED, false);
            p->setString(PROP_HYPHENATION_DICT, dict->getId());
            if (!langTag.empty()) {
                p->setString(PROP_TEXTLANG_MAIN_LANG, langTag);
            } else {
                p->setString(PROP_TEXTLANG_MAIN_LANG, lString8(m_hyphMode.c_str()));
            }
            m_view->propsApply(p);
            return;
        }

        // Unknown explicit dictionary name: fall back to algorithmic hyphenation.
        p->setBool(PROP_TEXTLANG_HYPHENATION_ENABLED, true);
        p->setBool(PROP_TEXTLANG_HYPH_FORCE_ALGORITHMIC, true);
        p->setBool(PROP_TEXTLANG_EMBEDDED_LANGS_ENABLED, false);
        p->setString(PROP_HYPHENATION_DICT, lString32(HYPH_DICT_ID_ALGORITHM));
        m_view->propsApply(p);
    }

    int m_w;
    int m_h;
    std::unique_ptr<LVDocView> m_view;
    std::unique_ptr<LVGrayDrawBuf> m_buf;
    std::vector<uint8_t> m_packedFrame;
    std::string m_baseCss;
    std::string m_userCss;
    std::string m_textAlign = "justify";
    std::string m_hyphMode = "auto";
    bool m_layoutDirty = true;
    bool m_docLoaded = false;
};

EMSCRIPTEN_BINDINGS(crengine_ng_bridge) {
    emscripten::function("registerFontFromMemory", &registerFontFromMemory);
    emscripten::function("listFontFaces", &listFontFaces);
    emscripten::function("registerHyphenationPattern", &registerHyphenationPattern);
    emscripten::function("initHyphenationDir", &initHyphenationDir);
    emscripten::function("listHyphenationDicts", &listHyphenationDicts);

    emscripten::class_<CrengineRenderer>("CrengineRenderer")
        .constructor<int, int>()
        .function("setBaseStyleSheet", &CrengineRenderer::setBaseStyleSheet)
        .function("setUserStyleSheet", &CrengineRenderer::setUserStyleSheet)
        .function("loadEpubFromMemory", &CrengineRenderer::loadEpubFromMemory)
        .function("setSize", &CrengineRenderer::setSize)
        .function("setMargins", &CrengineRenderer::setMargins)
        .function("setFontFace", &CrengineRenderer::setFontFace)
        .function("setFallbackFonts", &CrengineRenderer::setFallbackFonts)
        .function("setFontSize", &CrengineRenderer::setFontSize)
        .function("setFontWeight", &CrengineRenderer::setFontWeight)
        .function("setFontGamma", &CrengineRenderer::setFontGamma)
        .function("setFontHinting", &CrengineRenderer::setFontHinting)
        .function("setInterlineSpace", &CrengineRenderer::setInterlineSpace)
        .function("setTextAlign", &CrengineRenderer::setTextAlign)
        .function("setFootnotes", &CrengineRenderer::setFootnotes)
        .function("setEmbeddedStyles", &CrengineRenderer::setEmbeddedStyles)
        .function("setEmbeddedFonts", &CrengineRenderer::setEmbeddedFonts)
        .function("setHyphenation", &CrengineRenderer::setHyphenation)
        .function("relayout", &CrengineRenderer::relayout)
        .function("getPageCount", &CrengineRenderer::getPageCount)
        .function("renderPageGray8", &CrengineRenderer::renderPageGray8)
        .function("getDocumentInfo", &CrengineRenderer::getDocumentInfo)
        .function("getToc", &CrengineRenderer::getToc)
        .function("findPagesByClass", &CrengineRenderer::findPagesByClass)
        .function("getActiveHyphenationInfo", &CrengineRenderer::getActiveHyphenationInfo);
}
