"""Live preview widget and unified two-column configuration GUI for Calibre.

Layout (inside QSplitter):
- Left: compact scrollable grouped settings + "Save as global defaults" /
  "Prefer global XTC settings" / "Clear per-book XTC overrides" controls.
- Right: pinned live preview canvas with Fit / 1:1 pixel-perfect scaling,
  page navigation, chapter dropdown, Text / Cover toggle, and Sample / Current Book.
"""

from __future__ import annotations

import html
import shutil
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from .constants import (
    BUNDLED_FONT_SUFFIX,
    COVER_FIT_MODES,
    DEFAULT_FONT_FAMILY,
    DEFAULT_FOOTNOTE_MODE,
    DEVICE_PRESETS,
    DITHER_MODE_DESCRIPTIONS,
    DITHER_MODES,
    FALLBACK_FONT_FAMILY,
    FOOTNOTE_MODE_LABELS,
    HYPHENATION_MODES,
    ORIENTATIONS,
    OUTPUT_MODES,
    PLUGIN_COMMIT_NAME,
    PROGRESS_POSITIONS,
    TEXT_ALIGNMENTS,
    normalize_footnote_mode,
    resolve_device_dimensions,
)
from .epub_packager import postprocess_epub_zip_with_stats
from .font_manager import (
    list_font_family_choices,
    normalize_font_family_name,
    resolve_font_selection,
)
from .footnotes import (
    FootnoteStats,
    analyze_epub_footnotes,
    analyze_fb2_footnotes,
    build_footnote_warning,
)
from .global_settings import (
    clear_all_books_xtc_overrides,
    clear_book_xtc_overrides,
    get_prefer_global_settings,
    load_global_xtc_defaults,
    save_global_xtc_defaults,
    set_prefer_global_settings,
)
from .image_pipeline import (
    ChapterSpan,
    PipelineOptions,
    effective_page_margins,
    prepare_cover_image,
    process_page_image,
)
from .orientation import OrientationConfig
from .resource_loader import materialize_resource
from .wasm_host import CrengineWasmSession
from .xtc_output import build_chapter_spans

# All conversion option names registered by XTCOutputPlugin.
ALL_XTC_OPTIONS: tuple[str, ...] = (
    "xtc_device",
    "xtc_width",
    "xtc_height",
    "xtc_output_mode",
    "xtc_orientation",
    "xtc_font_family",
    "xtc_custom_font_path",
    "xtc_font_size",
    "xtc_font_weight",
    "xtc_font_gamma",
    "xtc_line_height",
    "xtc_margin_left",
    "xtc_margin_top",
    "xtc_margin_right",
    "xtc_margin_bottom",
    "xtc_text_align",
    "xtc_hyphenation",
    "xtc_footnote_mode",
    "xtc_embedded_styles",
    "xtc_ignore_publisher_font_size",
    "xtc_embedded_fonts",
    "xtc_dither_mode",
    "xtc_dither_strength",
    "xtc_dark_mode",
    "xtc_dark_mode_invert_cover",
    "xtc_include_cover",
    "xtc_cover_fit",
    "xtc_keep_cover_portrait",
    "xtc_show_page_number",
    "xtc_show_chapter_progress",
    "xtc_show_chapter_number",
    "xtc_show_chapter_title",
    "xtc_progress_percentage",
    "xtc_show_progress_bar",
    "xtc_progress_bar_ticks",
    "xtc_progress_position",
    "xtc_progress_height",
    "xtc_progress_font_size",
    "xtc_clean_epub_css",
    "xtc_debug_dir",
    "xtc_max_pages",
    "xtc_start_spine",
)


def _qt_imports() -> dict[str, Any]:
    try:
        from qt.core import (
            QCheckBox,
            QComboBox,
            QDoubleSpinBox,
            QEvent,
            QFileDialog,
            QFormLayout,
            QGridLayout,
            QGroupBox,
            QHBoxLayout,
            QImage,
            QLabel,
            QLineEdit,
            QMessageBox,
            QObject,
            QPainter,
            QPixmap,
            QPushButton,
            QScrollArea,
            QSizePolicy,
            QSpinBox,
            QSplitter,
            Qt,
            QTimer,
            QVBoxLayout,
            QWidget,
        )
    except ImportError:
        from PyQt6.QtCore import QEvent, QObject, Qt, QTimer
        from PyQt6.QtGui import QImage, QPainter, QPixmap
        from PyQt6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDoubleSpinBox,
            QFileDialog,
            QFormLayout,
            QGridLayout,
            QGroupBox,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMessageBox,
            QPushButton,
            QScrollArea,
            QSizePolicy,
            QSpinBox,
            QSplitter,
            QVBoxLayout,
            QWidget,
        )
    return {
        "QCheckBox": QCheckBox,
        "QComboBox": QComboBox,
        "QDoubleSpinBox": QDoubleSpinBox,
        "QEvent": QEvent,
        "QFileDialog": QFileDialog,
        "QFormLayout": QFormLayout,
        "QGridLayout": QGridLayout,
        "QGroupBox": QGroupBox,
        "QHBoxLayout": QHBoxLayout,
        "QImage": QImage,
        "QLabel": QLabel,
        "QLineEdit": QLineEdit,
        "QMessageBox": QMessageBox,
        "QObject": QObject,
        "QPainter": QPainter,
        "QPixmap": QPixmap,
        "QPushButton": QPushButton,
        "QScrollArea": QScrollArea,
        "QSizePolicy": QSizePolicy,
        "QSpinBox": QSpinBox,
        "QSplitter": QSplitter,
        "Qt": Qt,
        "QTimer": QTimer,
        "QVBoxLayout": QVBoxLayout,
        "QWidget": QWidget,
    }


def _pil_to_qpixmap(img: Image.Image, QImage: Any, QPixmap: Any) -> Any:
    rgba = img.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    qimg = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888)
    # Copy ensures qimg does not dangle after Python frees `data`.
    return QPixmap.fromImage(qimg.copy())


def build_plugin_widget_class() -> type:
    """Construct PluginWidget lazily so pure-Python tests do not require Calibre/Qt."""
    from calibre.gui2.convert import Widget

    qt = _qt_imports()
    QCheckBox = qt["QCheckBox"]
    QComboBox = qt["QComboBox"]
    QDoubleSpinBox = qt["QDoubleSpinBox"]
    QEvent = qt["QEvent"]
    QFileDialog = qt["QFileDialog"]
    QFormLayout = qt["QFormLayout"]
    QGridLayout = qt["QGridLayout"]
    QGroupBox = qt["QGroupBox"]
    QHBoxLayout = qt["QHBoxLayout"]
    QImage = qt["QImage"]
    QLabel = qt["QLabel"]
    QLineEdit = qt["QLineEdit"]
    QMessageBox = qt["QMessageBox"]
    QObject = qt["QObject"]
    QPainter = qt["QPainter"]
    QPixmap = qt["QPixmap"]
    QPushButton = qt["QPushButton"]
    QScrollArea = qt["QScrollArea"]
    QSizePolicy = qt["QSizePolicy"]
    QSpinBox = qt["QSpinBox"]
    QSplitter = qt["QSplitter"]
    Qt = qt["Qt"]
    QTimer = qt["QTimer"]
    QVBoxLayout = qt["QVBoxLayout"]
    QWidget = qt["QWidget"]

    class _NoWheelEventFilter(QObject):
        """Ignore wheel/trackpad scroll on inputs so scrolling never alters values."""

        def eventFilter(self, obj: Any, event: Any) -> bool:  # noqa: N802
            if event.type() == QEvent.Type.Wheel:
                event.ignore()
                return True
            return False

    class PreviewCanvas(QWidget):
        """Crisp device-aspect canvas supporting Fit and 1:1 pixel-perfect modes."""

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self._pixmap: Any = None
            self._fit_mode = False
            self._status_text = "Preview loading..."
            self.setMinimumSize(260, 360)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        def set_pixmap(self, pixmap: Any) -> None:
            self._pixmap = pixmap
            self._status_text = ""
            if not self._fit_mode and pixmap is not None:
                dpr = self.devicePixelRatioF() or 1.0
                self.setMinimumSize(int(pixmap.width() / dpr) + 4, int(pixmap.height() / dpr) + 4)
            else:
                self.setMinimumSize(260, 360)
            self.update()

        def set_status(self, text: str) -> None:
            self._status_text = text
            self.update()

        def set_fit_mode(self, fit: bool) -> None:
            self._fit_mode = fit
            if self._pixmap is not None:
                self.set_pixmap(self._pixmap)
            else:
                self.update()

        def paintEvent(self, event: Any) -> None:  # noqa: N802
            painter = QPainter(self)
            painter.fillRect(self.rect(), self.palette().window())
            if self._pixmap is None or self._pixmap.isNull():
                painter.drawText(
                    self.rect(),
                    Qt.AlignmentFlag.AlignCenter,
                    self._status_text or "No preview available",
                )
                return

            if self._fit_mode:
                scaled = self._pixmap.scaled(
                    max(1, self.width() - 16),
                    max(1, self.height() - 16),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = (self.width() - scaled.width()) // 2
                y = (self.height() - scaled.height()) // 2
                painter.drawPixmap(x, y, scaled)
            else:
                dpr = self.devicePixelRatioF() or 1.0
                target_w = int(self._pixmap.width() / dpr)
                target_h = int(self._pixmap.height() / dpr)
                x = max(2, (self.width() - target_w) // 2)
                y = max(2, (self.height() - target_h) // 2)
                self._pixmap.setDevicePixelRatio(dpr)
                painter.drawPixmap(x, y, self._pixmap)
                painter.drawRect(x - 1, y - 1, target_w + 1, target_h + 1)

    class XTCPluginWidget(Widget):
        """Unified settings + live preview configuration pane for Calibre."""

        TITLE = "XTC Output"
        HELP = "Convert books to XTC (1-bit) or XTCH (2-bit) using crengine-ng WASM"
        COMMIT_NAME = PLUGIN_COMMIT_NAME
        ICON = "convert.png"

        def __init__(
            self,
            parent: Any,
            get_option: Any,
            get_help: Any,
            db: Any = None,
            book_id: Any = None,
        ) -> None:
            self.db = db
            self.book_id = book_id
            self._session: CrengineWasmSession | None = None
            self._preview_work_dir: Path | None = None
            self._loaded_source_key: str | None = None
            self._loaded_font_key: str | None = None
            self._last_layout_key: tuple[Any, ...] | None = None
            self._cached_gray_key: tuple[Any, ...] | None = None
            self._cached_gray_img: Image.Image | None = None
            self._toc_entries: list[dict[str, Any]] = []
            self._chapters: list[ChapterSpan] = []
            self._doc_pages = 0
            self._current_page = 0
            self._cover_offset = 0
            self._cover_image: Image.Image | None = None
            self._preview_closed = False
            self._footnote_stats_cache: dict[str, FootnoteStats] = {}
            self._processed_preview_cache: dict[tuple[str, str, bool, bool], Path] = {}
            self._book_footnote_stats_loaded = False
            self._book_footnote_stats: FootnoteStats | None = None
            self._active_preview_stats: FootnoteStats | None = None
            self._cached_fn_pages_key: tuple[Any, ...] | None = None
            self._cached_fn_pages: list[int] = []

            Widget.__init__(self, parent, list(ALL_XTC_OPTIONS))
            self.initialize_options(get_option, get_help, db, book_id)

            # Respect "prefer global XTC settings" over stale per-book xtc_* specifics.
            if self.db is not None and self.book_id is not None and get_prefer_global_settings():
                global_vals = load_global_xtc_defaults()
                if global_vals:
                    migrated = dict(global_vals)
                    if "xtc_footnote_mode" not in migrated and "xtc_footnotes" in migrated:
                        migrated["xtc_footnote_mode"] = normalize_footnote_mode(
                            migrated["xtc_footnotes"]
                        )
                    self.apply_recommendations(migrated)

            self._sync_custom_dims_enabled()
            self.opt_xtc_ignore_publisher_font_size.setEnabled(
                self.opt_xtc_embedded_styles.isChecked()
            )
            self._init_preview_timer()
            self._update_footnote_warning()
            QTimer.singleShot(150, self._refresh_preview)

        def setupUi(self, widget: Any) -> None:  # noqa: N802
            root = QHBoxLayout(widget)
            root.setContentsMargins(0, 0, 0, 0)
            splitter = QSplitter(Qt.Orientation.Horizontal, widget)
            root.addWidget(splitter)

            # Left: scrollable grouped controls
            scroll = QScrollArea(splitter)
            scroll.setWidgetResizable(True)
            scroll.setMinimumWidth(390)
            left = QWidget()
            left_layout = QVBoxLayout(left)
            left_layout.setSpacing(6)
            scroll.setWidget(left)

            # 1. Device & Output
            dev_group = QGroupBox("Device && Output")
            dev_form = QFormLayout(dev_group)
            self.opt_xtc_device = QComboBox()
            self.opt_xtc_device.addItems(list(DEVICE_PRESETS.keys()))
            self.opt_xtc_device.currentTextChanged.connect(
                lambda _: self._sync_custom_dims_enabled()
            )
            dev_form.addRow("Device:", self.opt_xtc_device)

            self.opt_xtc_output_mode = QComboBox()
            self.opt_xtc_output_mode.addItems(list(OUTPUT_MODES))
            dev_form.addRow("Format Mode:", self.opt_xtc_output_mode)

            dims_row = QHBoxLayout()
            self.opt_xtc_width = QSpinBox()
            self.opt_xtc_width.setRange(64, 4096)
            self.opt_xtc_width.setSuffix(" px")
            self.opt_xtc_height = QSpinBox()
            self.opt_xtc_height.setRange(64, 4096)
            self.opt_xtc_height.setSuffix(" px")
            dims_row.addWidget(self.opt_xtc_width)
            dims_row.addWidget(QLabel("×"))
            dims_row.addWidget(self.opt_xtc_height)
            dev_form.addRow("Custom Size:", dims_row)

            self.opt_xtc_orientation = QComboBox()
            self.opt_xtc_orientation.addItems(list(ORIENTATIONS))
            dev_form.addRow("Orientation:", self.opt_xtc_orientation)
            left_layout.addWidget(dev_group)

            # 2. Font & Typography
            font_group = QGroupBox("Font && Typography")
            font_form = QFormLayout(font_group)
            self.opt_xtc_font_family = QComboBox()
            self.opt_xtc_font_family.setEditable(True)
            bundled_fonts, system_fonts = list_font_family_choices()
            for family in bundled_fonts:
                self.opt_xtc_font_family.addItem(f"{family}{BUNDLED_FONT_SUFFIX}", family)
            if system_fonts:
                self.opt_xtc_font_family.insertSeparator(self.opt_xtc_font_family.count())
                for family in system_fonts:
                    self.opt_xtc_font_family.addItem(family, family)
            font_form.addRow("Font Family:", self.opt_xtc_font_family)

            font_file_row = QHBoxLayout()
            self.opt_xtc_custom_font_path = QLineEdit()
            self.opt_xtc_custom_font_path.setPlaceholderText("Optional .ttf / .otf / .ttc path")
            browse_font = QPushButton("Browse...")
            browse_font.clicked.connect(self._browse_font_file)
            font_file_row.addWidget(self.opt_xtc_custom_font_path)
            font_file_row.addWidget(browse_font)
            font_form.addRow("Custom Font:", font_file_row)

            self.opt_xtc_font_size = QSpinBox()
            self.opt_xtc_font_size.setRange(10, 96)
            self.opt_xtc_font_size.setSuffix(" px")
            font_form.addRow("Font Size:", self.opt_xtc_font_size)

            self.opt_xtc_font_weight = QSpinBox()
            self.opt_xtc_font_weight.setRange(100, 900)
            self.opt_xtc_font_weight.setSingleStep(50)
            font_form.addRow("Font Weight:", self.opt_xtc_font_weight)

            self.opt_xtc_font_gamma = QDoubleSpinBox()
            self.opt_xtc_font_gamma.setRange(0.30, 4.00)
            self.opt_xtc_font_gamma.setSingleStep(0.10)
            self.opt_xtc_font_gamma.setDecimals(2)
            font_form.addRow("Font Gamma:", self.opt_xtc_font_gamma)

            self.opt_xtc_line_height = QSpinBox()
            self.opt_xtc_line_height.setRange(80, 250)
            self.opt_xtc_line_height.setSuffix(" %")
            font_form.addRow("Line Spacing:", self.opt_xtc_line_height)
            left_layout.addWidget(font_group)

            # 3. Margins & Alignment
            margin_group = QGroupBox("Margins (px) && Layout")
            margin_vbox = QVBoxLayout(margin_group)
            mgrid = QGridLayout()

            def _mspin() -> Any:
                s = QSpinBox()
                s.setRange(0, 200)
                s.setFixedWidth(68)
                return s

            self.opt_xtc_margin_top = _mspin()
            self.opt_xtc_margin_left = _mspin()
            self.opt_xtc_margin_right = _mspin()
            self.opt_xtc_margin_bottom = _mspin()
            mgrid.addWidget(self.opt_xtc_margin_top, 0, 1, Qt.AlignmentFlag.AlignCenter)
            mgrid.addWidget(self.opt_xtc_margin_left, 1, 0, Qt.AlignmentFlag.AlignRight)
            mgrid.addWidget(self.opt_xtc_margin_right, 1, 2, Qt.AlignmentFlag.AlignLeft)
            mgrid.addWidget(self.opt_xtc_margin_bottom, 2, 1, Qt.AlignmentFlag.AlignCenter)
            margin_vbox.addLayout(mgrid)

            layout_form = QFormLayout()
            self.opt_xtc_text_align = QComboBox()
            self.opt_xtc_text_align.addItems(list(TEXT_ALIGNMENTS))
            layout_form.addRow("Text Align:", self.opt_xtc_text_align)

            self.opt_xtc_hyphenation = QComboBox()
            self.opt_xtc_hyphenation.addItems(list(HYPHENATION_MODES))
            layout_form.addRow("Hyphenation:", self.opt_xtc_hyphenation)

            footnote_row = QHBoxLayout()
            self.opt_xtc_footnote_mode = QComboBox()
            for mode_key, mode_label in FOOTNOTE_MODE_LABELS.items():
                self.opt_xtc_footnote_mode.addItem(mode_label, mode_key)
            self.btn_jump_footnote = QPushButton("Jump to example")
            self.btn_jump_footnote.setEnabled(False)
            self.btn_jump_footnote.setToolTip("No footnotes detected in the current preview source")
            self.btn_jump_footnote.clicked.connect(self._jump_to_footnote_example)
            footnote_row.addWidget(self.opt_xtc_footnote_mode, stretch=1)
            footnote_row.addWidget(self.btn_jump_footnote)
            layout_form.addRow("Footnotes:", footnote_row)

            self.lbl_footnote_warning = QLabel()
            self.lbl_footnote_warning.setWordWrap(True)
            self.lbl_footnote_warning.setVisible(False)
            self.lbl_footnote_warning.setStyleSheet(
                "QLabel { background-color: #fff3cd; color: #7a4600; "
                "border: 1px solid #e0b958; border-radius: 3px; "
                "padding: 5px 7px; font-size: 11px; }"
            )
            layout_form.addRow(self.lbl_footnote_warning)

            self.opt_xtc_embedded_styles = QCheckBox("Use publisher CSS styles")
            layout_form.addRow(self.opt_xtc_embedded_styles)
            self.opt_xtc_ignore_publisher_font_size = QCheckBox("Ignore publisher font-size")
            self.opt_xtc_embedded_styles.toggled.connect(
                self.opt_xtc_ignore_publisher_font_size.setEnabled
            )
            layout_form.addRow(self.opt_xtc_ignore_publisher_font_size)
            self.opt_xtc_embedded_fonts = QCheckBox("Use embedded EPUB fonts")
            layout_form.addRow(self.opt_xtc_embedded_fonts)
            margin_vbox.addLayout(layout_form)
            left_layout.addWidget(margin_group)

            # 4. Dithering & Dark Mode
            img_group = QGroupBox("Rendering && Dark Mode")
            img_form = QFormLayout(img_group)
            self.opt_xtc_dither_mode = QComboBox()
            for idx, mode in enumerate(DITHER_MODES):
                self.opt_xtc_dither_mode.addItem(mode)
                desc = DITHER_MODE_DESCRIPTIONS.get(mode, "")
                if desc:
                    self.opt_xtc_dither_mode.setItemData(idx, desc, Qt.ItemDataRole.ToolTipRole)
            lbl_dither = QLabel("Dithering:")
            lbl_dither.setBuddy(self.opt_xtc_dither_mode)
            img_form.addRow(lbl_dither, self.opt_xtc_dither_mode)

            self.opt_xtc_dither_strength = QDoubleSpinBox()
            self.opt_xtc_dither_strength.setRange(0.0, 1.0)
            self.opt_xtc_dither_strength.setSingleStep(0.1)
            self.opt_xtc_dither_strength.setDecimals(2)
            lbl_dither_str = QLabel("Dither Strength:")
            lbl_dither_str.setBuddy(self.opt_xtc_dither_strength)
            img_form.addRow(lbl_dither_str, self.opt_xtc_dither_strength)

            self.opt_xtc_dark_mode = QCheckBox("Dark mode (invert page and status bar)")
            img_form.addRow(self.opt_xtc_dark_mode)
            self.opt_xtc_dark_mode_invert_cover = QCheckBox("Invert cover in dark mode")
            img_form.addRow(self.opt_xtc_dark_mode_invert_cover)
            left_layout.addWidget(img_group)

            # 5. Cover & Cleanup
            cov_group = QGroupBox("Cover && Preprocessing")
            cov_form = QFormLayout(cov_group)
            self.opt_xtc_include_cover = QCheckBox("Include cover as first page")
            cov_form.addRow(self.opt_xtc_include_cover)
            self.opt_xtc_cover_fit = QComboBox()
            self.opt_xtc_cover_fit.addItems(list(COVER_FIT_MODES))
            cov_form.addRow("Cover Fit:", self.opt_xtc_cover_fit)
            self.opt_xtc_keep_cover_portrait = QCheckBox("Keep cover portrait in landscape mode")
            cov_form.addRow(self.opt_xtc_keep_cover_portrait)
            self.opt_xtc_clean_epub_css = QCheckBox("Sanitize problematic EPUB CSS/data URIs")
            cov_form.addRow(self.opt_xtc_clean_epub_css)
            left_layout.addWidget(cov_group)

            # 6. Status / Progress Bar
            prog_group = QGroupBox("Status && Progress Bar")
            prog_form = QFormLayout(prog_group)
            self.opt_xtc_show_page_number = QCheckBox("Show book page number")
            prog_form.addRow(self.opt_xtc_show_page_number)
            self.opt_xtc_show_chapter_progress = QCheckBox("Show chapter progress")
            prog_form.addRow(self.opt_xtc_show_chapter_progress)
            self.opt_xtc_show_chapter_number = QCheckBox("Show chapter number (left)")
            prog_form.addRow(self.opt_xtc_show_chapter_number)
            self.opt_xtc_show_chapter_title = QCheckBox("Show chapter title (left)")
            prog_form.addRow(self.opt_xtc_show_chapter_title)
            self.opt_xtc_progress_percentage = QCheckBox("Show progress as percentage")
            prog_form.addRow(self.opt_xtc_progress_percentage)
            self.opt_xtc_show_progress_bar = QCheckBox("Show progress bar")
            prog_form.addRow(self.opt_xtc_show_progress_bar)
            self.opt_xtc_progress_bar_ticks = QCheckBox("Show chapter ticks on progress bar")
            prog_form.addRow(self.opt_xtc_progress_bar_ticks)
            self.opt_xtc_progress_position = QComboBox()
            self.opt_xtc_progress_position.addItems(list(PROGRESS_POSITIONS))
            prog_form.addRow("Position:", self.opt_xtc_progress_position)
            self.opt_xtc_progress_height = QSpinBox()
            self.opt_xtc_progress_height.setRange(0, 48)
            self.opt_xtc_progress_height.setSpecialValueText("Auto")
            self.opt_xtc_progress_height.setSuffix(" px")
            prog_form.addRow("Bar Height:", self.opt_xtc_progress_height)
            self.opt_xtc_progress_font_size = QSpinBox()
            self.opt_xtc_progress_font_size.setRange(8, 28)
            self.opt_xtc_progress_font_size.setSuffix(" px")
            prog_form.addRow("Bar Font Size:", self.opt_xtc_progress_font_size)
            left_layout.addWidget(prog_group)

            # 7. Global Defaults Management
            glob_group = QGroupBox("Global Defaults (All Books)")
            glob_layout = QVBoxLayout(glob_group)
            self.chk_prefer_global = QCheckBox("Prioritize global XTC defaults over per-book saved")
            self.chk_prefer_global.setChecked(get_prefer_global_settings())
            self.chk_prefer_global.toggled.connect(self._on_toggle_prefer_global)
            glob_layout.addWidget(self.chk_prefer_global)

            btn_save_global = QPushButton("Save current settings as global defaults")
            btn_save_global.clicked.connect(self._save_as_global_defaults)
            glob_layout.addWidget(btn_save_global)

            reset_row = QHBoxLayout()
            btn_reset_book = QPushButton("Reset this book XTC")
            btn_reset_book.clicked.connect(self._reset_current_book_overrides)
            btn_reset_all = QPushButton("Reset ALL books XTC")
            btn_reset_all.clicked.connect(self._reset_all_books_overrides)
            reset_row.addWidget(btn_reset_book)
            reset_row.addWidget(btn_reset_all)
            glob_layout.addLayout(reset_row)
            left_layout.addWidget(glob_group)

            # 8. Debug Options (automatically excluded from global defaults)
            dbg_group = QGroupBox("Debug (Excluded from Global Defaults)")
            dbg_form = QFormLayout(dbg_group)
            self.opt_xtc_debug_dir = QLineEdit()
            self.opt_xtc_debug_dir.setPlaceholderText("Optional folder for PNG dumps")
            dbg_form.addRow("Debug Dir:", self.opt_xtc_debug_dir)
            self.opt_xtc_max_pages = QSpinBox()
            self.opt_xtc_max_pages.setRange(0, 9999)
            self.opt_xtc_max_pages.setSpecialValueText("Unlimited")
            dbg_form.addRow("Max Pages:", self.opt_xtc_max_pages)
            self.opt_xtc_start_spine = QSpinBox()
            self.opt_xtc_start_spine.setRange(0, 999)
            self.opt_xtc_start_spine.setSpecialValueText("Beginning")
            dbg_form.addRow("Start Spine:", self.opt_xtc_start_spine)
            left_layout.addWidget(dbg_group)
            left_layout.addStretch()

            # Right: pinned live preview pane
            right = QWidget(splitter)
            right_layout = QVBoxLayout(right)
            right_layout.setContentsMargins(6, 0, 0, 0)

            top_bar = QHBoxLayout()
            self.preview_source = QComboBox()
            if self.db is not None and self.book_id is not None:
                self.preview_source.addItem("Current Book", "book")
            self.preview_source.addItem("Sample (RU/EN)", "sample")
            if self.db is not None and self.book_id is not None and not self._has_book_epub():
                sample_idx = self.preview_source.findData("sample")
                if sample_idx >= 0:
                    self.preview_source.setCurrentIndex(sample_idx)
            self.preview_source.currentIndexChanged.connect(self._on_source_changed)
            top_bar.addWidget(QLabel("Source:"))
            top_bar.addWidget(self.preview_source)

            self.preview_view_mode = QComboBox()
            self.preview_view_mode.addItems(["Text", "Cover"])
            self.preview_view_mode.currentIndexChanged.connect(self._refresh_preview)
            top_bar.addWidget(self.preview_view_mode)

            self.preview_scale = QComboBox()
            self.preview_scale.addItems(["1:1", "Fit"])
            self.preview_scale.currentIndexChanged.connect(self._on_scale_changed)
            top_bar.addWidget(self.preview_scale)
            right_layout.addLayout(top_bar)

            self.preview_scroll = QScrollArea()
            self.preview_scroll.setWidgetResizable(True)
            self.preview_canvas = PreviewCanvas()
            self.preview_scroll.setWidget(self.preview_canvas)
            right_layout.addWidget(self.preview_scroll, stretch=1)

            nav_bar = QHBoxLayout()
            self.btn_prev = QPushButton("◀ Prev")
            self.btn_prev.setMaximumWidth(82)
            self.btn_prev.clicked.connect(lambda: self._step_page(-1))
            self.lbl_page = QLabel("Page - / -")
            self.lbl_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lbl_page.setMinimumWidth(88)
            self.btn_next = QPushButton("Next ▶")
            self.btn_next.setMaximumWidth(82)
            self.btn_next.clicked.connect(lambda: self._step_page(1))
            self.chapter_combo = QComboBox()
            self.chapter_combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            self.chapter_combo.setMinimumContentsLength(10)
            if hasattr(self.chapter_combo, "setPlaceholderText"):
                self.chapter_combo.setPlaceholderText("Front matter")
            self.chapter_combo.currentIndexChanged.connect(self._on_chapter_selected)
            nav_bar.addWidget(self.btn_prev)
            nav_bar.addWidget(self.lbl_page)
            nav_bar.addWidget(self.btn_next)
            nav_bar.addWidget(self.chapter_combo, stretch=1)
            right_layout.addLayout(nav_bar)

            splitter.setStretchFactor(0, 0)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([430, 520])

            # Prevent accidental mouse-wheel / trackpad value changes while scrolling.
            self._no_wheel_filter = _NoWheelEventFilter(self)
            for ctrl in widget.findChildren((QComboBox, QSpinBox, QDoubleSpinBox)):
                ctrl.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                ctrl.installEventFilter(self._no_wheel_filter)

        def set_value_handler(self, g: Any, val: Any) -> bool:
            if g is self.opt_xtc_footnote_mode:
                mode = normalize_footnote_mode(val)
                idx = g.findData(mode)
                if idx >= 0:
                    g.setCurrentIndex(idx)
                return True
            if g is self.opt_xtc_font_family:
                target = normalize_font_family_name(val) or DEFAULT_FONT_FAMILY
                for idx in range(g.count()):
                    data = g.itemData(idx)
                    if isinstance(data, str) and data.lower() == target.lower():
                        g.setCurrentIndex(idx)
                        return True
                g.setEditText(target)
                return True
            return False

        def get_value_handler(self, g: Any) -> Any:
            if g is self.opt_xtc_footnote_mode:
                return str(g.currentData() or DEFAULT_FOOTNOTE_MODE)
            if g is self.opt_xtc_font_family:
                text = g.currentText().strip()
                idx = g.currentIndex()
                if idx >= 0 and g.itemText(idx) == text:
                    data = g.itemData(idx)
                    if isinstance(data, str) and data:
                        return data
                return normalize_font_family_name(text) or DEFAULT_FONT_FAMILY
            return "this is a dummy return value, xcswx1avcx4x"

        def setup_help_handler(self, g: Any, help: str) -> bool:  # noqa: A002
            if g in (self.opt_xtc_dither_mode, self.opt_xtc_dither_strength):
                g._help = help
                self.setup_widget_help(g)
                body = "<br>".join(html.escape(line) for line in help.splitlines())
                htext = f"<div>{body}</div>"
                g.setToolTip(htext)
                g.setWhatsThis(htext)
                return True
            return False

        def _init_preview_timer(self) -> None:
            self._debounce_timer = QTimer(self)
            self._debounce_timer.setSingleShot(True)
            self._debounce_timer.setInterval(200)
            self._debounce_timer.timeout.connect(self._refresh_preview)
            self.changed_signal.connect(self._schedule_preview)

        def _schedule_preview(self) -> None:
            if not self._preview_closed:
                self._update_footnote_warning()
                self._debounce_timer.start()

        def _get_book_footnote_stats(self) -> FootnoteStats | None:
            if self._book_footnote_stats_loaded:
                return self._book_footnote_stats
            self._book_footnote_stats_loaded = True
            if self.db is None or self.book_id is None:
                return None
            try:
                epub_path = self.db.new_api.format_abspath(self.book_id, "EPUB")
                if epub_path and Path(epub_path).is_file():
                    self._book_footnote_stats = analyze_epub_footnotes(Path(epub_path))
                    return self._book_footnote_stats
            except Exception:
                pass
            try:
                fb2_path = self.db.new_api.format_abspath(self.book_id, "FB2")
                if fb2_path and Path(fb2_path).is_file():
                    self._book_footnote_stats = analyze_fb2_footnotes(Path(fb2_path))
                    return self._book_footnote_stats
            except Exception:
                pass
            return None

        def _prepare_preview_epub(
            self,
            source_key: str,
            raw_epub: Path,
            footnote_mode: str,
            clean_css: bool,
            strip_cover_spine: bool = False,
        ) -> tuple[Path, FootnoteStats]:
            cache_key = (source_key, footnote_mode, clean_css, strip_cover_spine)
            cached_path = self._processed_preview_cache.get(cache_key)
            if cached_path is not None and cached_path.is_file():
                return cached_path, self._footnote_stats_cache.get(source_key, FootnoteStats())

            if self._preview_work_dir is None:
                self._preview_work_dir = Path(tempfile.mkdtemp(prefix="xtc_preview_"))
            safe_tag = source_key.replace(":", "_").replace("|", "_")
            out_name = f"{safe_tag}_{footnote_mode}_{int(clean_css)}_{int(strip_cover_spine)}.epub"
            out_path = self._preview_work_dir / out_name
            _, stats = postprocess_epub_zip_with_stats(
                raw_epub,
                out_path,
                clean_css_enabled=clean_css,
                strip_cover_spine=strip_cover_spine,
                footnote_mode=footnote_mode,
                mark_footnote_refs=True,
            )
            self._processed_preview_cache[cache_key] = out_path
            self._footnote_stats_cache[source_key] = stats
            return out_path, stats

        def _update_footnote_warning(
            self,
            recs: dict[str, Any] | None = None,
            active_stats: FootnoteStats | None = None,
        ) -> None:
            try:
                if recs is None:
                    recs = self.create_recommendations()
                book_stats = self._get_book_footnote_stats()
                stats = active_stats
                if book_stats is not None and book_stats.count > 0:
                    stats = book_stats
                if stats is None:
                    stats = self._active_preview_stats
                if stats is None or stats.count <= 0:
                    self.lbl_footnote_warning.clear()
                    self.lbl_footnote_warning.setVisible(False)
                    return

                device = str(recs["xtc_device"])
                width, height = resolve_device_dimensions(
                    device, int(recs["xtc_width"]), int(recs["xtc_height"])
                )
                orient = OrientationConfig.from_dimensions(
                    width, height, str(recs["xtc_orientation"])
                )
                m_left = int(recs["xtc_margin_left"])
                m_top = int(recs["xtc_margin_top"])
                m_right = int(recs["xtc_margin_right"])
                m_bottom = int(recs["xtc_margin_bottom"])
                status_opts = PipelineOptions(
                    show_page_number=bool(recs["xtc_show_page_number"]),
                    show_chapter_progress=bool(recs["xtc_show_chapter_progress"]),
                    show_chapter_number=bool(recs["xtc_show_chapter_number"]),
                    show_chapter_title=bool(recs["xtc_show_chapter_title"]),
                    show_progress_bar=bool(recs["xtc_show_progress_bar"]),
                    progress_bar_ticks=bool(recs["xtc_progress_bar_ticks"]),
                    progress_position=str(recs["xtc_progress_position"]),
                    progress_height=int(recs["xtc_progress_height"]),
                    progress_font_size=int(recs["xtc_progress_font_size"]),
                )
                m_left, m_top, m_right, m_bottom = effective_page_margins(
                    m_left, m_top, m_right, m_bottom, status_opts
                )

                msg = build_footnote_warning(
                    stats,
                    mode=str(recs["xtc_footnote_mode"]),
                    render_width=orient.render_width,
                    render_height=orient.render_height,
                    font_size=int(recs["xtc_font_size"]),
                    line_height=int(recs["xtc_line_height"]),
                    margin_left=m_left,
                    margin_right=m_right,
                    margin_top=m_top,
                    margin_bottom=m_bottom,
                )
                if msg:
                    self.lbl_footnote_warning.setText(msg)
                    self.lbl_footnote_warning.setVisible(True)
                else:
                    self.lbl_footnote_warning.clear()
                    self.lbl_footnote_warning.setVisible(False)
            except Exception:
                self.lbl_footnote_warning.setVisible(False)

        def _sync_custom_dims_enabled(self) -> None:
            is_custom = self.opt_xtc_device.currentText() == "custom"
            self.opt_xtc_width.setEnabled(is_custom)
            self.opt_xtc_height.setEnabled(is_custom)

        def _browse_font_file(self) -> None:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Select Font File",
                "",
                "Fonts (*.ttf *.otf *.ttc);;All Files (*)",
            )
            if path:
                self.opt_xtc_custom_font_path.setText(path)

        def _on_toggle_prefer_global(self, checked: bool) -> None:
            try:
                set_prefer_global_settings(checked)
            except Exception as exc:
                QMessageBox.warning(self, "Error", f"Failed to save preference: {exc}")

        def _save_as_global_defaults(self) -> None:
            recs = self.create_recommendations()
            saved = save_global_xtc_defaults(recs)
            QMessageBox.information(
                self,
                "Global Defaults Saved",
                f"Saved {len(saved)} XTC setting(s) as global defaults for all books.\n"
                "(Debug options were excluded automatically.)",
            )

        def _reset_current_book_overrides(self) -> None:
            if self.db is None or self.book_id is None:
                QMessageBox.information(self, "Reset", "No individual book is open.")
                return
            removed = clear_book_xtc_overrides(self.db, self.book_id)
            QMessageBox.information(
                self,
                "Reset Complete",
                f"Cleared {removed} saved per-book XTC override(s) for this book.",
            )

        def _reset_all_books_overrides(self) -> None:
            if self.db is None:
                QMessageBox.information(self, "Reset", "No library database available.")
                return
            books, removed = clear_all_books_xtc_overrides(self.db)
            QMessageBox.information(
                self,
                "Reset Complete",
                f"Cleared {removed} XTC override(s) across {books} book(s).",
            )

        def _on_source_changed(self) -> None:
            self._loaded_source_key = None
            self._cached_gray_key = None
            self._cached_fn_pages_key = None
            self._cached_fn_pages = []
            self._active_preview_stats = None
            self._current_page = 0
            self._update_jump_footnote_button()
            self._refresh_preview()

        def _update_jump_footnote_button(self) -> None:
            stats = self._active_preview_stats
            has_notes = bool(stats is not None and stats.count > 0 and self._doc_pages > 0)
            self.btn_jump_footnote.setEnabled(has_notes)
            if has_notes and stats is not None:
                self.btn_jump_footnote.setToolTip(
                    f"Jump to next page with a footnote ({stats.count} detected; "
                    "click repeatedly to cycle)"
                )
            else:
                self.btn_jump_footnote.setToolTip(
                    "No footnotes detected in the current preview source"
                )

        def _jump_to_footnote_example(self) -> None:
            if self._preview_closed:
                return
            if self.preview_view_mode.currentText() == "Cover":
                self.preview_view_mode.blockSignals(True)
                self.preview_view_mode.setCurrentText("Text")
                self.preview_view_mode.blockSignals(False)
                self._refresh_preview()
            if self._session is None or self._last_layout_key is None or self._doc_pages <= 0:
                self._refresh_preview()
            if self._session is None or self._last_layout_key is None or self._doc_pages <= 0:
                return

            if self._cached_fn_pages_key != self._last_layout_key:
                try:
                    pages = self._session.find_pages_by_class(
                        ("xtc-fn-ref", "xtc-fn-inline", "xtc-fn-mark", "xtc-fn-block")
                    )
                except Exception:
                    pages = []
                self._cached_fn_pages = sorted(
                    {int(p) for p in pages if 0 <= int(p) < self._doc_pages}
                )
                self._cached_fn_pages_key = self._last_layout_key

            if not self._cached_fn_pages:
                self.btn_jump_footnote.setToolTip("No footnote markers located on rendered pages")
                return

            next_pages = [p for p in self._cached_fn_pages if p > self._current_page]
            target = next_pages[0] if next_pages else self._cached_fn_pages[0]
            self._current_page = target
            self._cached_gray_key = None
            self._refresh_preview()

        def _on_scale_changed(self) -> None:
            self.preview_canvas.set_fit_mode(self.preview_scale.currentText() == "Fit")

        def _step_page(self, delta: int) -> None:
            if self._doc_pages <= 0:
                return
            target = max(0, min(self._doc_pages - 1, self._current_page + delta))
            if target != self._current_page:
                self._current_page = target
                self._cached_gray_key = None
                self._refresh_preview()

        def _on_chapter_selected(self, idx: int) -> None:
            if 0 <= idx < len(self._toc_entries):
                page = int(self._toc_entries[idx].get("page", 0))
                if page != self._current_page and 0 <= page < self._doc_pages:
                    self._current_page = page
                    self._cached_gray_key = None
                    self._refresh_preview()

        def _has_book_epub(self) -> bool:
            if self.db is None or self.book_id is None:
                return False
            try:
                fmt_path = self.db.new_api.format_abspath(self.book_id, "EPUB")
                return bool(fmt_path and Path(fmt_path).is_file())
            except Exception:
                return False

        def _resolve_preview_source(self) -> tuple[str, Path | None, Image.Image | None]:
            source = self.preview_source.currentData()
            if source == "book" and self.db is not None and self.book_id is not None:
                try:
                    cover_path = self.db.new_api.cover(self.book_id, as_path=True)
                    cover_img = Image.open(cover_path) if cover_path else None
                    if cover_img is not None:
                        cover_img.load()
                except Exception:
                    cover_img = None

                # Prefer EPUB directly when available for instant preview.
                try:
                    fmt_path = self.db.new_api.format_abspath(self.book_id, "EPUB")
                    if fmt_path and Path(fmt_path).is_file():
                        return f"book:{self.book_id}:epub", Path(fmt_path), cover_img
                except Exception:
                    pass
                return f"book:{self.book_id}:none", None, cover_img

            try:
                sample_path = materialize_resource("sample/sample.epub")
            except FileNotFoundError:
                return "none", None, None

            sample_cover: Image.Image | None = None
            try:
                with zipfile.ZipFile(sample_path, "r") as zf:
                    if "OEBPS/cover.png" in zf.namelist():
                        img = Image.open(BytesIO(zf.read("OEBPS/cover.png")))
                        img.load()
                        sample_cover = img
            except Exception:
                sample_cover = None
            return "sample", sample_path, sample_cover

        def _refresh_preview(self) -> None:
            if self._preview_closed:
                return
            try:
                recs = self.create_recommendations()
                device = str(recs["xtc_device"])
                width, height = resolve_device_dimensions(
                    device, int(recs["xtc_width"]), int(recs["xtc_height"])
                )
                orient = OrientationConfig.from_dimensions(
                    width, height, str(recs["xtc_orientation"])
                )
                pipe_opts = PipelineOptions(
                    mode=str(recs["xtc_output_mode"]),
                    dither_mode=str(recs["xtc_dither_mode"]),
                    dither_strength=float(recs["xtc_dither_strength"]),
                    dark_mode=bool(recs["xtc_dark_mode"]),
                    dark_mode_invert_cover=bool(recs["xtc_dark_mode_invert_cover"]),
                    cover_fit=str(recs["xtc_cover_fit"]),
                    keep_cover_portrait=bool(recs["xtc_keep_cover_portrait"]),
                    show_page_number=bool(recs["xtc_show_page_number"]),
                    show_chapter_progress=bool(recs["xtc_show_chapter_progress"]),
                    show_chapter_number=bool(recs["xtc_show_chapter_number"]),
                    show_chapter_title=bool(recs["xtc_show_chapter_title"]),
                    progress_percentage=bool(recs["xtc_progress_percentage"]),
                    show_progress_bar=bool(recs["xtc_show_progress_bar"]),
                    progress_bar_ticks=bool(recs["xtc_progress_bar_ticks"]),
                    progress_position=str(recs["xtc_progress_position"]),
                    progress_height=int(recs["xtc_progress_height"]),
                    progress_font_size=int(recs["xtc_progress_font_size"]),
                    margin_left=int(recs["xtc_margin_left"]),
                    margin_right=int(recs["xtc_margin_right"]),
                )

                source_key, epub_path, cover_img = self._resolve_preview_source()
                self._cover_image = cover_img

                if self.preview_view_mode.currentText() == "Cover":
                    if cover_img is None:
                        self.preview_canvas.set_pixmap(None)
                        self.preview_canvas.set_status("No cover image for selected source")
                        return
                    img = prepare_cover_image(cover_img, orient, pipe_opts)
                    self.preview_canvas.set_pixmap(_pil_to_qpixmap(img, QImage, QPixmap))
                    self.lbl_page.setText("Cover")
                    return

                if epub_path is None:
                    self.preview_canvas.set_pixmap(None)
                    self.preview_canvas.set_status(
                        "Preview uses EPUB directly. Switch to Sample or add an EPUB format."
                    )
                    return

                if self._session is None:
                    self._session = CrengineWasmSession(timeout=30.0)
                    self._session.start()

                font_face, font_entries = resolve_font_selection(
                    recs.get("xtc_font_family"), recs.get("xtc_custom_font_path")
                )
                font_key = f"{font_face}:{','.join(e.filename for e in font_entries)}"
                if font_key != self._loaded_font_key:
                    for entry in font_entries:
                        if entry.preloaded:
                            continue
                        self._session.register_font(entry.path, filename=entry.filename)
                    self._loaded_font_key = font_key

                m_left = int(recs["xtc_margin_left"])
                m_top = int(recs["xtc_margin_top"])
                m_right = int(recs["xtc_margin_right"])
                m_bottom = int(recs["xtc_margin_bottom"])
                m_left, m_top, m_right, m_bottom = effective_page_margins(
                    m_left, m_top, m_right, m_bottom, pipe_opts
                )

                footnote_mode = normalize_footnote_mode(recs.get("xtc_footnote_mode"))
                clean_css = bool(recs["xtc_clean_epub_css"])
                include_cover = bool(recs["xtc_include_cover"])
                has_cover_page = include_cover and (cover_img is not None)
                cover_offset = 1 if has_cover_page else 0
                self._cover_offset = cover_offset
                effective_epub, fn_stats = self._prepare_preview_epub(
                    source_key,
                    epub_path,
                    footnote_mode,
                    clean_css,
                    strip_cover_spine=has_cover_page,
                )
                self._active_preview_stats = fn_stats
                self._update_footnote_warning(recs=recs, active_stats=fn_stats)
                effective_source_key = (
                    f"{source_key}|fn={footnote_mode}|css={int(clean_css)}|cov={int(has_cover_page)}"
                )

                cre_settings = {
                    "width": orient.render_width,
                    "height": orient.render_height,
                    "margins": {
                        "left": m_left,
                        "top": m_top,
                        "right": m_right,
                        "bottom": m_bottom,
                    },
                    "fontFace": font_face,
                    "fallbackFonts": FALLBACK_FONT_FAMILY,
                    "fontSize": int(recs["xtc_font_size"]),
                    "fontWeight": int(recs["xtc_font_weight"]),
                    "fontGamma": float(recs["xtc_font_gamma"]),
                    "fontHinting": 1,
                    "lineHeight": int(recs["xtc_line_height"]),
                    "textAlign": str(recs["xtc_text_align"]),
                    "hyphenation": str(recs["xtc_hyphenation"]),
                    "footnotes": footnote_mode == "bottom",
                    "embeddedStyles": bool(recs["xtc_embedded_styles"]),
                    "ignorePublisherFontSize": bool(recs["xtc_ignore_publisher_font_size"]),
                    "embeddedFonts": bool(recs["xtc_embedded_fonts"]),
                }

                layout_key = (
                    effective_source_key,
                    font_key,
                    orient.render_width,
                    orient.render_height,
                    m_left,
                    m_top,
                    m_right,
                    m_bottom,
                    cre_settings["fontSize"],
                    cre_settings["fontWeight"],
                    cre_settings["fontGamma"],
                    cre_settings["lineHeight"],
                    cre_settings["textAlign"],
                    cre_settings["hyphenation"],
                    cre_settings["footnotes"],
                    cre_settings["embeddedStyles"],
                    cre_settings["ignorePublisherFontSize"],
                    cre_settings["embeddedFonts"],
                )

                if effective_source_key != self._loaded_source_key:
                    res = self._session.load_epub(effective_epub, settings=cre_settings)
                    self._loaded_source_key = effective_source_key
                    self._last_layout_key = layout_key
                    self._cached_gray_key = None
                    self._cached_fn_pages_key = None
                    self._cached_fn_pages = []
                    self._doc_pages = int(res.get("pageCount", 0))
                    self._toc_entries = list(res.get("toc") or [])
                    self._update_chapter_combo()
                elif layout_key != self._last_layout_key:
                    res = self._session.apply_settings(cre_settings)
                    self._last_layout_key = layout_key
                    self._cached_gray_key = None
                    self._cached_fn_pages_key = None
                    self._cached_fn_pages = []
                    self._doc_pages = int(res.get("pageCount", 0))
                    self._toc_entries = list(res.get("toc") or [])
                    self._update_chapter_combo()

                self._update_jump_footnote_button()

                if self._doc_pages <= 0:
                    self.preview_canvas.set_pixmap(None)
                    self.preview_canvas.set_status("Document has 0 pages")
                    return

                self._current_page = max(0, min(self._doc_pages - 1, self._current_page))
                total_output_pages = self._doc_pages + cover_offset
                self._chapters = build_chapter_spans(
                    self._toc_entries, total_output_pages, page_offset=cover_offset
                )

                bits = 2 if pipe_opts.mode == "xtch" else 1
                gray_key = (
                    layout_key,
                    self._current_page,
                    bits,
                    pipe_opts.dither_mode,
                    round(pipe_opts.dither_strength, 4),
                    pipe_opts.dark_mode,
                )
                if gray_key != self._cached_gray_key or self._cached_gray_img is None:
                    self._cached_gray_img = self._session.render_page_processed(
                        self._current_page,
                        bits=bits,
                        dither_mode=pipe_opts.dither_mode,
                        dither_strength=pipe_opts.dither_strength,
                        dark_mode=pipe_opts.dark_mode,
                    )
                    self._cached_gray_key = gray_key

                final_img = process_page_image(
                    self._cached_gray_img,
                    page_index=self._current_page + cover_offset,
                    total_pages=total_output_pages,
                    chapters=self._chapters,
                    orient=orient,
                    opts=pipe_opts,
                    pre_dithered=True,
                )
                self.preview_canvas.set_pixmap(_pil_to_qpixmap(final_img, QImage, QPixmap))
                self.lbl_page.setText(
                    f"Page {self._current_page + cover_offset + 1} / {total_output_pages}"
                )
                self.btn_prev.setEnabled(self._current_page > 0)
                self.btn_next.setEnabled(self._current_page < self._doc_pages - 1)
                self._sync_chapter_combo_to_page()
            except Exception as exc:
                self._update_jump_footnote_button()
                self.preview_canvas.set_pixmap(None)
                self.preview_canvas.set_status(f"Preview error:\n{exc}")

        def _sync_chapter_combo_to_page(self) -> None:
            best_idx = -1
            best_page = -1
            for idx, ch in enumerate(self._toc_entries):
                ch_page = int(ch.get("page", 0))
                if ch_page <= self._current_page and ch_page >= best_page:
                    best_page = ch_page
                    best_idx = idx
            if self.chapter_combo.currentIndex() != best_idx:
                self.chapter_combo.blockSignals(True)
                self.chapter_combo.setCurrentIndex(best_idx)
                self.chapter_combo.blockSignals(False)

        def _update_chapter_combo(self) -> None:
            self.chapter_combo.blockSignals(True)
            self.chapter_combo.clear()
            for ch in self._toc_entries:
                title = str(ch.get("title") or "").strip()
                page = int(ch.get("page", 0)) + self._cover_offset + 1
                self.chapter_combo.addItem(f"{title} (p.{page})")
            self.chapter_combo.blockSignals(False)
            self._sync_chapter_combo_to_page()

        def break_cycles(self) -> None:
            self._preview_closed = True
            if hasattr(self, "_debounce_timer"):
                self._debounce_timer.stop()
            if self._session is not None:
                self._session.close()
                self._session = None
            if self._preview_work_dir is not None:
                shutil.rmtree(self._preview_work_dir, ignore_errors=True)
                self._preview_work_dir = None
            super().break_cycles()

        def closeEvent(self, event: Any) -> None:  # noqa: N802
            self.break_cycles()
            super().closeEvent(event)

    return XTCPluginWidget


def __getattr__(name: str) -> Any:
    if name == "PluginWidget":
        cls = build_plugin_widget_class()
        globals()["PluginWidget"] = cls
        return cls
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
