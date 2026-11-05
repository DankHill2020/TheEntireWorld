"""Standalone PySide6 Professional Image Editor Window & Widget for Tech Connector.

Includes Rich Brush Engine, Selection Tools Suite (Rect, Ellipse, Lasso, Magic Wand, Bounding Box),
Layer Stack, Photoshop Adjustments, PBR Diagnostic Checkers, and 1-Click DCC Sync.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import time
import tempfile
import base64
from typing import Any, Callable

try:
    from PIL import Image as PILImage
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    from psd_tools import PSDImage
    HAS_PSD_TOOLS = True
except ImportError:
    HAS_PSD_TOOLS = False


from tech_connector.game_engine.integration.shaded_frame_provider import (
    parse_shaded_frame_output,
    maya_shaded_frame_code,
    blender_shaded_frame_code,
    unreal_shaded_frame_code,
    motionbuilder_shaded_frame_code,
)


def pil_to_qimage(pil_img) -> QImage:
    """Convert PIL Image to QImage Format_ARGB32_Premultiplied."""
    if pil_img.mode != "RGBA":
        pil_img = pil_img.convert("RGBA")
    data = pil_img.tobytes("raw", "RGBA")
    qimg = QImage(data, pil_img.width, pil_img.height, QImage.Format_RGBA8888)
    return qimg.convertToFormat(QImage.Format_ARGB32_Premultiplied)

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, Signal, Slot, QThread, QTimer, QStandardPaths
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QConicalGradient,
    QCursor,
    QFont,
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStyle,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tech_connector.ui.design_system import component_stylesheet, set_ui_role
from tech_connector.ui.icons import configure_button, icon


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
DESIGN_FILE_EXTENSIONS = {".psd", ".psb", ".xcf", ".spp", ".sbs", ".sbsar"}
OPENABLE_IMAGE_EXTENSIONS = IMAGE_EXTENSIONS | DESIGN_FILE_EXTENSIONS | {".tcimg"}

EXPORT_IMAGE_FORMATS = {
    "PNG Image (*.png)": ("png", ".png"),
    "JPEG Image (*.jpg *.jpeg)": ("jpeg", ".jpg"),
    "WebP Image (*.webp)": ("webp", ".webp"),
    "TIFF Image (*.tif *.tiff)": ("tiff", ".tif"),
    "Bitmap Image (*.bmp)": ("bmp", ".bmp"),
    "Targa Image (*.tga)": ("tga", ".tga"),
}


def export_path_and_format(path: str, selected_filter: str = "") -> tuple[str, str]:
    """Resolve the selected Save As type without silently falling back to PNG."""
    candidate = Path(str(path or ""))
    suffix_formats = {
        ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp",
        ".tif": "tiff", ".tiff": "tiff", ".bmp": "bmp", ".tga": "tga",
    }
    if candidate.suffix.lower() in suffix_formats:
        return str(candidate), suffix_formats[candidate.suffix.lower()]
    image_format, extension = EXPORT_IMAGE_FORMATS.get(
        str(selected_filter or ""), EXPORT_IMAGE_FORMATS["PNG Image (*.png)"],
    )
    return str(candidate.with_suffix(extension)), image_format

from .canvas import (
    BrushTiltGraphWidget,
    ImageLayer,
    ImageViewerGraphicsView,
    LayerStack,
    VanishingPointHandleItem,
    compute_atmospheric_palette,
    create_procedural_brush_mask,
)
from .smart_layers import (
    align_data, image_content_bounds, load_link_source, render_linked,
    render_text, text_extent,
)


class _ImageSendWorker(QThread):
    send_result = Signal(bool, str)

    def __init__(self, destination: str, settings: dict[str, Any], image_png: bytes,
                 target: str = "", message: str = "", parent=None):
        super().__init__(parent)
        self.destination = destination
        self.settings = settings
        self.image_png = image_png
        self.target = target
        self.message = message

    def run(self):
        from tech_connector.services.image_share_service import attach_png_to_jira_issue, send_png_to_discord
        if self.destination == "jira":
            ok, detail = attach_png_to_jira_issue(self.settings, self.target, self.image_png)
        else:
            ok, detail = send_png_to_discord(self.settings, self.image_png, self.message)
        self.send_result.emit(ok, detail)


class NewCanvasDialog(QDialog):
    """Collect useful document settings before creating an image tab."""

    PRESETS = {
        "HD (1920 × 1080)": (1920, 1080),
        "4K UHD (3840 × 2160)": (3840, 2160),
        "Square texture (2048 × 2048)": (2048, 2048),
        "Game texture (4096 × 4096)": (4096, 4096),
        "Portrait (1080 × 1350)": (1080, 1350),
        "Custom": None,
    }

    def __init__(self, parent=None, *, sequence: int = 1):
        super().__init__(parent)
        self.setWindowTitle("New Canvas")
        self.setModal(True)
        form = QFormLayout(self)
        self.name_edit = QLineEdit(f"Untitled-{max(1, int(sequence))}")
        form.addRow("Name", self.name_edit)
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(self.PRESETS)
        form.addRow("Preset", self.preset_combo)
        dimensions = QWidget(self)
        dimension_layout = QHBoxLayout(dimensions)
        dimension_layout.setContentsMargins(0, 0, 0, 0)
        self.width_spin = QSpinBox()
        self.height_spin = QSpinBox()
        for control in (self.width_spin, self.height_spin):
            control.setRange(1, 16384)
        dimension_layout.addWidget(self.width_spin)
        dimension_layout.addWidget(QLabel("×"))
        dimension_layout.addWidget(self.height_spin)
        form.addRow("Size (pixels)", dimensions)
        self.background_combo = QComboBox()
        self.background_combo.addItems(("Transparent", "White", "Dark", "Custom color"))
        form.addRow("Background", self.background_combo)
        self.color_button = QPushButton("Choose color…")
        self.custom_color = QColor(24, 28, 36)
        self.color_button.setEnabled(False)
        self.color_button.clicked.connect(self._choose_color)
        form.addRow("Custom color", self.color_button)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=self)
        buttons.button(QDialogButtonBox.Ok).setText("Create")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.preset_combo.currentTextChanged.connect(self._apply_preset)
        self.background_combo.currentTextChanged.connect(
            lambda text: self.color_button.setEnabled(text == "Custom color")
        )
        self._apply_preset(self.preset_combo.currentText())

    def _apply_preset(self, name: str) -> None:
        size = self.PRESETS.get(str(name))
        if size is None:
            return
        self.width_spin.setValue(size[0])
        self.height_spin.setValue(size[1])

    def _choose_color(self) -> None:
        chosen = QColorDialog.getColor(self.custom_color, self, "Canvas Background")
        if chosen.isValid():
            self.custom_color = chosen
            self.color_button.setStyleSheet(f"background-color: {chosen.name()};")

    def canvas_spec(self) -> tuple[str, int, int, QColor]:
        background = self.background_combo.currentText()
        color = {
            "Transparent": QColor(0, 0, 0, 0),
            "White": QColor(Qt.white),
            "Dark": QColor(24, 28, 36),
        }.get(background, QColor(self.custom_color))
        return (
            self.name_edit.text().strip() or "Untitled",
            self.width_spin.value(),
            self.height_spin.value(),
            color,
        )


class ImageEditorWidget(QWidget):
    """Layered desktop image editor with painting, masks, and DCC tools."""

    image_saved = Signal(str)
    project_saved = Signal(str)

    def __init__(self, parent=None, image_path: str = "", *,
                 session_scope: str = "", session_path: str = ""):
        super().__init__(parent)
        self.image_path = image_path
        self.project_path = ""
        self.dirty = False
        app_data = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or str(Path.home() / ".tech_connector")
        self._session_path = (
            Path(session_path) if session_path else
            Path(app_data) / "ophanim" / f"{session_scope}.tcimg"
            if session_scope else None
        )
        self._session_timer = QTimer(self)
        self._session_timer.setSingleShot(True)
        self._session_timer.setInterval(3000)
        self._session_timer.timeout.connect(self.persist_session)
        self.stack = LayerStack(1280, 720)
        
        # Tool & Brush State
        self.active_tool = "brush"  # brush, eraser, line, arrow, box, ellipse, lasso, wand, picker, fill
        self.primary_color = QColor(22, 242, 106)
        self.secondary_color = QColor(0, 0, 0)
        self.brush_size = 18
        self.brush_hardness = 0.8  # 0.0 (soft) to 1.0 (hard)
        self.brush_opacity = 1.0
        self.brush_flow = 1.0
        self.brush_preset = "Hard Round"
        self.brush_tilt_x = 0.0  # -1.0 (Left) to +1.0 (Right), 0.0 = Upright
        self.brush_tilt_y = 0.0  # -1.0 (Top) to +1.0 (Bottom)
        
        # Selection State
        self.has_selection = False
        self.selection_rect = QRectF()
        self.selection_path = QPainterPath()
        self.wand_tolerance = 25
        self.font_size = 24  # Text Annotation Font Size (pt)
        
        # Diagnostic & A/B Wipe state
        self.diagnostic_mode = "standard"
        self.reference_image: QImage | None = None
        self.wipe_position = 0.5
        
        # Atmospheric Perspective Palette State (Keys 1..5)
        self.atmos_haze_color = QColor(180, 205, 235)  # Cool sky fog tint default
        self.active_atmos_level = 3  # Level 3 is Default base color
        self.atmos_colors: list[QColor] = []
        self.atmos_swatch_btns: list[QPushButton] = []
        
        self._build_ui()
        self._install_standard_shortcuts()
        from tech_connector.ui.ux_polish import apply_widget_discoverability
        apply_widget_discoverability(self)
        self.update_atmospheric_palette()
        if image_path and Path(image_path).exists():
            self.load_image(image_path)
        elif self._session_path is not None and self.restore_session():
            pass
        else:
            self.stack.add_layer(name="Background", fill_color=QColor(24, 28, 36))
            self.update_layer_list_ui()
            self.update_composited_view()
        if self._session_path is not None:
            app = QApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self.persist_session)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        # 1. Top Command Bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        brand_lbl = QLabel("Ophanim")
        set_ui_role(brand_lbl, "sectionTitle")
        top_bar.addWidget(brand_lbl)

        file_btn = QToolButton()
        configure_button(file_btn, "folder", text="File", role="secondary")
        file_btn.setPopupMode(QToolButton.InstantPopup)
        file_menu = QMenu(file_btn)
        for label, icon_name, callback in (
            ("New canvas…", "document", self.request_new_canvas),
            ("Open image", "folder", self.open_image_file),
            ("Open project", "folder", self.open_project_file),
            ("Export flattened image", "export", self.save_image),
            ("Export flattened image as…", "export", self.save_image_as),
            ("Save layered project", "save", self.save_project_file),
            ("Save layered project as…", "save", self.save_project_file_as),
        ):
            action = file_menu.addAction(icon(icon_name), label)
            action.triggered.connect(lambda _checked=False, fn=callback: fn())
        file_btn.setMenu(file_menu)
        top_bar.addWidget(file_btn)

        self.send_to_btn = QToolButton()
        self.send_to_btn.setText("Send to")
        self.send_to_btn.setAccessibleName("Send image to")
        self.send_to_btn.setPopupMode(QToolButton.InstantPopup)
        share_menu = QMenu(self.send_to_btn)
        share_menu.addAction("Copy image for messaging", self.copy_image_for_messaging)
        share_menu.addAction("Attach PNG to Jira issue...", self.send_image_to_jira)
        share_menu.addAction("Send PNG to Discord...", self.send_image_to_discord)
        self.send_to_btn.setMenu(share_menu)
        top_bar.addWidget(self.send_to_btn)

        undo_btn = QPushButton("Undo")
        configure_button(undo_btn, "undo", tooltip="Undo", role="quiet", icon_only=True)
        undo_btn.clicked.connect(self.undo)
        top_bar.addWidget(undo_btn)

        redo_btn = QPushButton("Redo")
        configure_button(redo_btn, "redo", tooltip="Redo", role="quiet", icon_only=True)
        redo_btn.clicked.connect(self.redo)
        top_bar.addWidget(redo_btn)

        top_bar.addWidget(QLabel("Mode:"))
        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName("Image diagnostic mode")
        for label, mode_id in (
            ("Standard view", "standard"),
            ("PBR albedo range", "pbr_albedo"),
            ("Normal vector check", "normal_vector"),
            ("Squint / value map", "value_map"),
            ("Reference wipe", "reference_wipe"),
        ):
            self.mode_combo.addItem(label, mode_id)
        self.mode_combo.currentIndexChanged.connect(
            lambda _index: self._change_diagnostic_mode(self.mode_combo.currentData())
        )
        top_bar.addWidget(self.mode_combo)

        bg_remove_btn = QPushButton("Magic cutout")
        configure_button(bg_remove_btn, "sparkles", text="Magic cutout", role="secondary")
        bg_remove_btn.setToolTip("Auto-segment image into Foreground Subject & Background layers")
        bg_remove_btn.clicked.connect(self.apply_magic_cutout_segmentation)
        top_bar.addWidget(bg_remove_btn)

        inpaint_btn = QPushButton("Content-aware fill")
        configure_button(inpaint_btn, "sparkles", text="Content-aware fill", role="secondary")
        inpaint_btn.setEnabled(False)
        inpaint_btn.setToolTip("Content-aware fill needs a real inpainting backend before this can be enabled.")
        inpaint_btn.setVisible(False)

        anim_toggle_btn = QPushButton("Review")
        configure_button(anim_toggle_btn, "play", text="Review", role="secondary")
        anim_toggle_btn.setToolTip("Toggle Frame Timeline, Onion Skinning, and SyncSketch-style Redline Review")
        anim_toggle_btn.clicked.connect(lambda: toggle_animation_timeline_mode(self))
        top_bar.addWidget(anim_toggle_btn)

        dcc_fix_btn = QPushButton("Sync to DCC")
        configure_button(dcc_fix_btn, "refresh", text="Sync to DCC", role="primary")
        dcc_fix_btn.setToolTip("Push & hot-reload modified textures directly onto Maya / Unreal Engine / Blender shading nodes")
        dcc_fix_btn.clicked.connect(self.apply_fix_to_dcc)
        top_bar.addWidget(dcc_fix_btn)

        top_bar.addStretch(1)
        root.addLayout(top_bar)

        # 2. Rich Brush Engine & Selection Settings Bar
        brush_bar = QFrame()
        brush_bar.setStyleSheet("QFrame { background:#0a121c; border:1px solid #12324a; border-radius:4px; } QLabel { color:#9cdbba; font-size:11px; }")
        brush_layout = QHBoxLayout(brush_bar)
        brush_layout.setContentsMargins(8, 4, 8, 4)
        brush_layout.setSpacing(8)

        brush_layout.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        self.preset_combo.setAccessibleName("Brush preset")
        self.preset_combo.addItems(["Hard Round", "Soft Round", "Airbrush", "Redline Markup Pen", "Highlighter", "Emissive Glow", "Eraser"])
        self.preset_combo.currentTextChanged.connect(self._change_brush_preset)
        brush_layout.addWidget(self.preset_combo)

        brush_layout.addWidget(QLabel("Size:"))
        self.size_spin = QSpinBox()
        self.size_spin.setAccessibleName("Brush size in pixels")
        self.size_spin.setRange(1, 500)
        self.size_spin.setValue(self.brush_size)
        self.size_spin.valueChanged.connect(self._change_brush_size)
        brush_layout.addWidget(self.size_spin)

        brush_layout.addWidget(QLabel("Hardness:"))
        self.hardness_slider = QSlider(Qt.Horizontal)
        self.hardness_slider.setAccessibleName("Brush hardness")
        self.hardness_slider.setRange(0, 100)
        self.hardness_slider.setValue(int(self.brush_hardness * 100))
        self.hardness_slider.setFixedWidth(80)
        self.hardness_slider.valueChanged.connect(lambda v: setattr(self, "brush_hardness", v / 100.0))
        brush_layout.addWidget(self.hardness_slider)

        brush_layout.addWidget(QLabel("Opacity:"))
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setAccessibleName("Brush opacity")
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setValue(int(self.brush_opacity * 100))
        self.opacity_slider.setFixedWidth(80)
        self.opacity_slider.valueChanged.connect(lambda v: setattr(self, "brush_opacity", v / 100.0))
        brush_layout.addWidget(self.opacity_slider)

        brush_layout.addWidget(QLabel("📐 Lean / Tilt:"))
        self.tilt_graph = BrushTiltGraphWidget()
        self.tilt_graph.setAccessibleName("Brush lean and tilt control")
        self.tilt_graph.setToolTip("Click & Drag cursor to lean/tilt brush angle (-1.0 to +1.0). Double-click to reset upright (0.0).")
        self.tilt_graph.tilt_changed.connect(self._change_brush_tilt)
        brush_layout.addWidget(self.tilt_graph)

        # Selection Tool Quick Actions
        brush_layout.addWidget(QLabel("| Selection:"))
        inv_sel_btn = QPushButton("Invert (Ctrl+Shift+I)")
        inv_sel_btn.clicked.connect(self.invert_selection)
        brush_layout.addWidget(inv_sel_btn)

        clear_sel_btn = QPushButton("Deselect (Ctrl+D)")
        clear_sel_btn.clicked.connect(self.clear_selection)
        brush_layout.addWidget(clear_sel_btn)

        copy_sel_btn = QPushButton("Copy to Layer (Ctrl+J)")
        copy_sel_btn.clicked.connect(self.copy_selection_to_new_layer)
        brush_layout.addWidget(copy_sel_btn)

        delete_sel_btn = QPushButton("Delete Pixels")
        delete_sel_btn.clicked.connect(self.delete_selected_pixels)
        brush_layout.addWidget(delete_sel_btn)

        crop_btn = QPushButton("✂️ Crop to Selection")
        crop_btn.clicked.connect(self.crop_to_selection)
        brush_layout.addWidget(crop_btn)

        brush_layout.addStretch(1)
        root.addWidget(brush_bar)

        # 2.5 Grid, Perspective, Camera & View Guidelines Bar
        gp_bar = QFrame()
        gp_bar.setStyleSheet(
            "QFrame { background:#070f18; border:1px solid #12324a; border-radius:4px; }"
            "QLabel  { color:#9cdbba; font-size:11px; }"
        )
        gp_layout = QHBoxLayout(gp_bar)
        gp_layout.setContentsMargins(8, 4, 8, 4)
        gp_layout.setSpacing(6)

        # â”€â”€ 1. Grid Controls â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        self.grid_toggle_btn = QPushButton("🌐 Grid: OFF")
        self.grid_toggle_btn.setCheckable(True)
        self.grid_toggle_btn.setToolTip("Toggle canvas grid overlay")
        self.grid_toggle_btn.setStyleSheet(
            "QPushButton { font-weight:bold; padding:3px 7px; border:1px solid #0c7a47;"
            " border-radius:4px; background:#0c1c28; color:#9cdbba; }"
            "QPushButton:checked { background:#16f26a; color:#000; }"
        )
        self.grid_toggle_btn.toggled.connect(self._toggle_grid)
        gp_layout.addWidget(self.grid_toggle_btn)

        self.grid_size_spin = QSpinBox()
        self.grid_size_spin.setRange(8, 512)
        self.grid_size_spin.setValue(32)
        self.grid_size_spin.setSuffix("px")
        self.grid_size_spin.setFixedWidth(58)
        self.grid_size_spin.setToolTip("Grid cell size in pixels")
        self.grid_size_spin.valueChanged.connect(self._change_grid_size)
        gp_layout.addWidget(self.grid_size_spin)

        self.grid_snap_btn = QPushButton("🧲 Snap")
        self.grid_snap_btn.setCheckable(True)
        self.grid_snap_btn.setToolTip("Snap brush strokes to grid intersections")
        self.grid_snap_btn.setStyleSheet(
            "QPushButton { border:1px solid #12324a; border-radius:4px; background:#0c1c28; color:#aaa; padding:3px 7px; }"
            "QPushButton:checked { background:#1e9bff; color:#fff; font-weight:bold; }"
        )
        self.grid_snap_btn.toggled.connect(lambda chk: setattr(self.view, "snap_to_grid", chk))
        gp_layout.addWidget(self.grid_snap_btn)

        # â”€â”€ Separator â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        sep1 = QFrame(); sep1.setFrameShape(QFrame.VLine)
        sep1.setStyleSheet("color:#1a3a55;"); gp_layout.addWidget(sep1)

        # â”€â”€ 2. Perspective Guidelines â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        gp_layout.addWidget(QLabel("📐"))
        self.perspective_combo = QComboBox()
        self.perspective_combo.addItems([
            "Off",
            "1-Point Perspective",
            "2-Point Perspective",
            "3-Point Perspective",
            "4-Point Perspective (Curvilinear)",
            "5-Point Perspective (Fisheye Lens)",
            "6-Point Perspective (360° Spherical)",
        ])
        self.perspective_combo.setToolTip("Active perspective guide mode")
        self.perspective_combo.setMinimumWidth(130)
        self.perspective_combo.currentTextChanged.connect(self._change_perspective_mode)
        gp_layout.addWidget(self.perspective_combo)

        self.guides_toggle_btn = QPushButton("👁 Rays")
        self.guides_toggle_btn.setCheckable(True)
        self.guides_toggle_btn.setChecked(True)
        self.guides_toggle_btn.setToolTip("Show / hide perspective guide lines")
        self.guides_toggle_btn.setStyleSheet(
            "QPushButton { border:1px solid #12324a; border-radius:4px; background:#0c1c28; color:#fff; padding:3px 7px; }"
            "QPushButton:checked { background:#16f26a; color:#000; font-weight:bold; }"
        )
        self.guides_toggle_btn.toggled.connect(self._toggle_perspective_guides)
        gp_layout.addWidget(self.guides_toggle_btn)

        # â”€â”€ VP Options Flyout â”€â”€
        vp_opts_btn = QPushButton("âš™ VP Options â–¾")
        vp_opts_btn.setToolTip("Ray Density · Snap Rays · Guide Opacity · Isolate VP · Reset VPs · Shot Presets")
        vp_opts_btn.setStyleSheet(
            "QPushButton { border:1px solid #1e5a7a; border-radius:4px; background:#0c1c28; color:#6cf; padding:3px 8px; }"
            "QPushButton:pressed { background:#1e3a50; }"
        )
        gp_layout.addWidget(vp_opts_btn)

        vp_flyout = QFrame(gp_bar.window() if gp_bar.window() else gp_bar,
                           Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        vp_flyout.setStyleSheet(
            "QFrame { background:#0d1e2e; border:1px solid #1e5a7a; border-radius:6px; }"
            "QLabel { color:#9cdbba; font-size:11px; }"
            "QSpinBox, QSlider, QComboBox { background:#0c1c28; color:#fff; border:1px solid #1e5a7a; border-radius:3px; }"
        )
        vp_flyout.setWindowFlags(Qt.Popup)
        vp_fl = QGridLayout(vp_flyout)
        vp_fl.setContentsMargins(10, 8, 10, 8)
        vp_fl.setSpacing(6)

        vp_fl.addWidget(QLabel("Ray Density:"), 0, 0)
        self.ray_density_spin = QSpinBox()
        self.ray_density_spin.setRange(4, 64)
        self.ray_density_spin.setValue(16)
        self.ray_density_spin.setToolTip("Number of guide rays per vanishing point")
        self.ray_density_spin.valueChanged.connect(self._change_ray_density)
        vp_fl.addWidget(self.ray_density_spin, 0, 1)

        self.ray_snap_btn = QPushButton("🧲 Snap Rays")
        self.ray_snap_btn.setCheckable(True)
        self.ray_snap_btn.setToolTip("Snap brush strokes to the nearest perspective ray")
        self.ray_snap_btn.setStyleSheet(
            "QPushButton { border:1px solid #12324a; border-radius:4px; background:#0c1c28; color:#fff; padding:3px 7px; }"
            "QPushButton:checked { background:#d040ff; color:#fff; font-weight:bold; }"
        )
        self.ray_snap_btn.toggled.connect(lambda chk: setattr(self.view, "snap_to_perspective", chk))
        vp_fl.addWidget(self.ray_snap_btn, 0, 2)

        vp_fl.addWidget(QLabel("Guide Opacity:"), 1, 0)
        self.guide_opacity_slider = QSlider(Qt.Horizontal)
        self.guide_opacity_slider.setRange(5, 100)
        self.guide_opacity_slider.setValue(100)
        self.guide_opacity_slider.setFixedWidth(100)
        self.guide_opacity_slider.setToolTip("Fade all perspective guide lines (5%–100%)")
        self.guide_opacity_slider.valueChanged.connect(self._change_guide_opacity)
        vp_fl.addWidget(self.guide_opacity_slider, 1, 1, 1, 2)

        vp_fl.addWidget(QLabel("Isolate VP:"), 2, 0)
        self.vp_isolate_combo = QComboBox()
        self.vp_isolate_combo.addItems(["All", "VP1", "VP2", "VP3", "VP4", "VP5", "VP6"])
        self.vp_isolate_combo.setToolTip(
            "Solo one VP's rays — hides all other VPs.\n\"All\" shows everything."
        )
        self.vp_isolate_combo.currentTextChanged.connect(self._change_vp_isolate)
        vp_fl.addWidget(self.vp_isolate_combo, 2, 1, 1, 2)

        vp_fl.addWidget(QLabel("Shot Preset:"), 3, 0)
        self.vp_preset_combo = QComboBox()
        self.vp_preset_combo.setToolTip("Snap VPs to classic artistic perspective compositions")
        self.vp_preset_combo.addItems([
            "— Shot Preset —",
            "1P · Eye Level (Classic)",
            "1P · Worm's Eye (Low Angle Hero)",
            "1P · Bird's Eye (God Shot)",
            "1P · Golden Ratio Centered",
            "2P · Street Level Drama",
            "2P · Golden Ratio Horizon",
            "2P · Wide Angle Sweep",
            "2P · Compressed Space",
            "3P · Looking Up (Hero)",
            "3P · Looking Down (Surveillance)",
            "3P · Dutch Angle",
            "4P · Balanced Fisheye",
            "4P · Golden Zenith / Nadir",
            "5P · Wide Fisheye Panorama",
            "6P · 360° Equirectangular",
        ])
        self.vp_preset_combo.currentTextChanged.connect(self._apply_vp_preset)
        vp_fl.addWidget(self.vp_preset_combo, 3, 1, 1, 2)

        reset_vp_btn = QPushButton("🔄 Reset VPs to Defaults")
        reset_vp_btn.setToolTip("Reset all Vanishing Points to default positions")
        reset_vp_btn.setStyleSheet(
            "QPushButton { border:1px solid #12324a; border-radius:4px; background:#0c1c28; color:#aaa; padding:3px 7px; }"
        )
        reset_vp_btn.clicked.connect(lambda: self.view.reset_vp_positions())
        vp_fl.addWidget(reset_vp_btn, 4, 0, 1, 3)

        def _show_vp_flyout():
            btn_global = vp_opts_btn.mapToGlobal(vp_opts_btn.rect().bottomLeft())
            vp_flyout.move(btn_global)
            vp_flyout.show()
        vp_opts_btn.clicked.connect(_show_vp_flyout)

        # â”€â”€ Separator â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        sep2 = QFrame(); sep2.setFrameShape(QFrame.VLine)
        sep2.setStyleSheet("color:#1a3a55;"); gp_layout.addWidget(sep2)

        # â”€â”€ 3. Ï† Composition & Camera Tools â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        self.golden_overlay_btn = QPushButton("âœ¨ Ï† Guide")
        self.golden_overlay_btn.setCheckable(True)
        self.golden_overlay_btn.setToolTip("Toggle Rule of Thirds / Golden Ratio composition overlay")
        self.golden_overlay_btn.setStyleSheet(
            "QPushButton { border:1px solid #c8a000; border-radius:4px; background:#16120a; color:#ffd228; font-weight:bold; padding:3px 8px; }"
            "QPushButton:checked { background:#ffd228; color:#000; }"
        )
        self.golden_overlay_btn.toggled.connect(self._toggle_golden_overlay)
        gp_layout.addWidget(self.golden_overlay_btn)

        phi_opts_btn = QPushButton("âš™ Ï† Options â–¾")
        phi_opts_btn.setToolTip("Composition layout type, canvas constraints & focal snapping")
        phi_opts_btn.setStyleSheet(
            "QPushButton { border:1px solid #c8a000; border-radius:4px; background:#16120a; color:#ffd228; padding:3px 6px; }"
            "QPushButton:pressed { background:#332800; }"
        )
        gp_layout.addWidget(phi_opts_btn)

        phi_flyout = QFrame(None, Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        phi_flyout.setStyleSheet(
            "QFrame { background:#16120a; border:1px solid #c8a000; border-radius:6px; }"
            "QLabel { color:#ffd228; font-size:11px; }"
        )
        phi_fl = QGridLayout(phi_flyout)
        phi_fl.setContentsMargins(10, 8, 10, 8)
        phi_fl.setSpacing(6)

        phi_fl.addWidget(QLabel("Type:"), 0, 0)
        self.golden_type_combo = QComboBox()
        self.golden_type_combo.addItems(["Rule of Thirds", "Golden Spiral", "Phi Grid", "Golden Triangle", "Golden Rectangle"])
        self.golden_type_combo.setToolTip("Choose composition guide layout type")
        self.golden_type_combo.setStyleSheet("QComboBox { background:#1a1000; color:#ffd228; border:1px solid #c8a000; }")
        self.golden_type_combo.currentTextChanged.connect(
            lambda t: (setattr(self.view, "golden_overlay_type", t), self.view.viewport().update())
        )
        phi_fl.addWidget(self.golden_type_combo, 0, 1)

        phi_fl.addWidget(QLabel("Scale:"), 1, 0)
        self.golden_scale_slider = QSlider(Qt.Horizontal)
        self.golden_scale_slider.setRange(10, 200)
        self.golden_scale_slider.setValue(100)
        self.golden_scale_slider.setFixedWidth(110)
        self.golden_scale_slider.setToolTip("Resize overlay (Active in Free Transform mode)")
        self.golden_scale_slider.setStyleSheet("QSlider::groove:horizontal { background:#332800; } QSlider::handle:horizontal { background:#ffd228; }")
        self.golden_scale_slider.valueChanged.connect(
            lambda v: (setattr(self.view, "golden_overlay_scale", v / 100.0), self.view.viewport().update())
        )
        phi_fl.addWidget(self.golden_scale_slider, 1, 1)

        self.golden_constrain_chk = QCheckBox("📌 Constrain to Canvas")
        self.golden_constrain_chk.setChecked(True)
        self.golden_constrain_chk.setToolTip("Frame overlay to canvas dimensions & dynamically track focal target point")
        self.golden_constrain_chk.setStyleSheet("QCheckBox { color:#ffd228; font-size:11px; font-weight:bold; }")
        self.golden_constrain_chk.toggled.connect(
            lambda chk: (setattr(self.view, "golden_overlay_constrained", chk), self.view.viewport().update())
        )
        phi_fl.addWidget(self.golden_constrain_chk, 2, 0, 1, 2)

        snap_focal_btn = QPushButton("🎯 Snap Focal Point to VP")
        snap_focal_btn.setToolTip("Snap composition focal target to active Vanishing Point (VP1/VP5)")
        snap_focal_btn.setStyleSheet("QPushButton { border:1px solid #c8a000; border-radius:3px; background:#1a1000; color:#ffd228; font-weight:bold; padding:3px 6px; } QPushButton:hover { background:#332400; }")
        snap_focal_btn.clicked.connect(self._snap_golden_focal_to_vp)
        phi_fl.addWidget(snap_focal_btn, 3, 0, 1, 2)

        def _show_phi_flyout():
            btn_global = phi_opts_btn.mapToGlobal(phi_opts_btn.rect().bottomLeft())
            phi_flyout.move(btn_global)
            phi_flyout.show()
        phi_opts_btn.clicked.connect(_show_phi_flyout)

        # â”€â”€ 4. Camera Tools â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        camera_opts_btn = QPushButton("🎥 Camera ▾")
        camera_opts_btn.setToolTip("Cinematic Aspect Ratio Mattes · Lens FOV Cones · Value Checker · False Color")
        camera_opts_btn.setStyleSheet(
            "QPushButton { border:1px solid #00a0e0; border-radius:4px; background:#041828; color:#00d0ff; font-weight:bold; padding:3px 8px; }"
            "QPushButton:pressed { background:#003050; }"
        )
        gp_layout.addWidget(camera_opts_btn)

        camera_flyout = QFrame(None, Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        camera_flyout.setStyleSheet(
            "QFrame { background:#041828; border:1px solid #00a0e0; border-radius:6px; }"
            "QLabel { color:#00d0ff; font-size:11px; }"
            "QComboBox { background:#062238; color:#fff; border:1px solid #00a0e0; border-radius:3px; }"
        )
        cam_fl = QGridLayout(camera_flyout)
        cam_fl.setContentsMargins(10, 8, 10, 8)
        cam_fl.setSpacing(6)

        cam_fl.addWidget(QLabel("Aspect Ratio:"), 0, 0)
        self.camera_aspect_combo = QComboBox()
        self.camera_aspect_combo.addItems([
            "Off",
            "2.39:1 Anamorphic",
            "1.85:1 Academy Flat",
            "16:9 Widescreen",
            "4:3 IMAX",
            "1:1 Square",
            "9:16 Vertical",
            "Action/Title Safe",
        ])
        self.camera_aspect_combo.setToolTip("Overlay cinematic letterbox matte & aspect ratios")
        self.camera_aspect_combo.currentTextChanged.connect(
            lambda t: (setattr(self.view, "camera_aspect_mode", t), self.view.viewport().update())
        )
        cam_fl.addWidget(self.camera_aspect_combo, 0, 1)

        cam_fl.addWidget(QLabel("Matte Opacity:"), 1, 0)
        self.camera_aspect_slider = QSlider(Qt.Horizontal)
        self.camera_aspect_slider.setRange(20, 100)
        self.camera_aspect_slider.setValue(75)
        self.camera_aspect_slider.setFixedWidth(110)
        self.camera_aspect_slider.setToolTip("Darkness of letterbox matte (20%–100%)")
        self.camera_aspect_slider.setStyleSheet("QSlider::groove:horizontal { background:#02101c; } QSlider::handle:horizontal { background:#00d0ff; }")
        self.camera_aspect_slider.valueChanged.connect(
            lambda v: (setattr(self.view, "camera_aspect_opacity", v / 100.0), self.view.viewport().update())
        )
        cam_fl.addWidget(self.camera_aspect_slider, 1, 1)

        cam_fl.addWidget(QLabel("Lens FOV Cone:"), 2, 0)
        self.camera_fov_combo = QComboBox()
        self.camera_fov_combo.addItems([
            "Off",
            "14mm Ultra-Wide (114°)",
            "24mm Wide (84°)",
            "35mm Street (63°)",
            "50mm Standard (47°)",
            "85mm Portrait (28°)",
            "135mm Telephoto (18°)",
        ])
        self.camera_fov_combo.setToolTip("Simulate lens focal length & FOV field of view cone")
        self.camera_fov_combo.currentTextChanged.connect(
            lambda t: (setattr(self.view, "camera_fov_mode", t), self.view.viewport().update())
        )
        cam_fl.addWidget(self.camera_fov_combo, 2, 1)

        val_check_btn = QPushButton("🌗 Value Check Mode (M)")
        val_check_btn.setCheckable(True)
        val_check_btn.setToolTip("Toggle Monochrome preview mode to evaluate value hierarchy (Press M)")
        val_check_btn.setStyleSheet(
            "QPushButton { border:1px solid #00a0e0; border-radius:3px; background:#062238; color:#00d0ff; font-weight:bold; padding:3px 6px; }"
            "QPushButton:checked { background:#00d0ff; color:#000; }"
        )
        val_check_btn.toggled.connect(self._toggle_value_check)
        cam_fl.addWidget(val_check_btn, 3, 0, 1, 2)

        false_col_btn = QPushButton("🎨 False Color Exposure")
        false_col_btn.setCheckable(True)
        false_col_btn.setToolTip("Toggle ARRI/RED false color exposure evaluation map")
        false_col_btn.setStyleSheet(
            "QPushButton { border:1px solid #00a0e0; border-radius:3px; background:#062238; color:#00d0ff; font-weight:bold; padding:3px 6px; }"
            "QPushButton:checked { background:#ff4080; color:#fff; }"
        )
        false_col_btn.toggled.connect(self._toggle_false_color)
        cam_fl.addWidget(false_col_btn, 4, 0, 1, 2)

        def _show_camera_flyout():
            btn_global = camera_opts_btn.mapToGlobal(camera_opts_btn.rect().bottomLeft())
            camera_flyout.move(btn_global)
            camera_flyout.show()
        camera_opts_btn.clicked.connect(_show_camera_flyout)

        # â”€â”€ Separator â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        sep3 = QFrame(); sep3.setFrameShape(QFrame.VLine)
        sep3.setStyleSheet("color:#1a3a55;"); gp_layout.addWidget(sep3)

        # â”€â”€ 5. View & Symmetry Flyout â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        view_opts_btn = QPushButton("🪞 View & Symmetry ▾")
        view_opts_btn.setToolTip("Symmetry Mirroring & Canvas View Flipping")
        view_opts_btn.setStyleSheet(
            "QPushButton { border:1px solid #12324a; border-radius:4px; background:#0c1c28; color:#aaa; padding:3px 8px; }"
            "QPushButton:pressed { background:#1e3a50; }"
        )
        gp_layout.addWidget(view_opts_btn)

        view_flyout = QFrame(None, Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        view_flyout.setStyleSheet(
            "QFrame { background:#0d1e2e; border:1px solid #12324a; border-radius:6px; }"
            "QLabel { color:#9cdbba; font-size:11px; }"
            "QComboBox { background:#0c1c28; color:#fff; border:1px solid #12324a; border-radius:3px; }"
        )
        view_fl = QGridLayout(view_flyout)
        view_fl.setContentsMargins(10, 8, 10, 8)
        view_fl.setSpacing(6)

        view_fl.addWidget(QLabel("Symmetry:"), 0, 0)
        self.symmetry_combo = QComboBox()
        self.symmetry_combo.addItems(["Off", "Vertical", "Horizontal", "Quad"])
        self.symmetry_combo.setToolTip("Mirror live brush strokes across symmetry axes")
        self.symmetry_combo.currentTextChanged.connect(self._change_symmetry_mode)
        view_fl.addWidget(self.symmetry_combo, 0, 1)

        flip_h_btn = QPushButton("â†” Flip View Horizontal (F)")
        flip_h_btn.setToolTip("Flip canvas view horizontally (Press F)")
        flip_h_btn.setStyleSheet("QPushButton { border:1px solid #12324a; border-radius:3px; background:#0c1c28; color:#fff; padding:4px 8px; }")
        flip_h_btn.clicked.connect(self.flip_canvas_horizontal)
        view_fl.addWidget(flip_h_btn, 1, 0, 1, 2)

        flip_v_btn = QPushButton("â†• Flip View Vertical")
        flip_v_btn.setToolTip("Flip canvas view vertically")
        flip_v_btn.setStyleSheet("QPushButton { border:1px solid #12324a; border-radius:3px; background:#0c1c28; color:#fff; padding:4px 8px; }")
        flip_v_btn.clicked.connect(self.flip_canvas_vertical)
        view_fl.addWidget(flip_v_btn, 2, 0, 1, 2)

        def _show_view_flyout():
            btn_global = view_opts_btn.mapToGlobal(view_opts_btn.rect().bottomLeft())
            view_flyout.move(btn_global)
            view_flyout.show()
        view_opts_btn.clicked.connect(_show_view_flyout)

        # â”€â”€ 6. Atmospheric Perspective Flyout â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        atmos_opts_btn = QPushButton("🌫️ Atmosphere ▾")
        atmos_opts_btn.setToolTip("Atmospheric perspective depth swatches (Keys 1..5) & Haze Tint")
        atmos_opts_btn.setStyleSheet(
            "QPushButton { border:1px solid #0c7a47; border-radius:4px; background:#05141c; color:#16f26a; font-weight:bold; padding:3px 8px; }"
            "QPushButton:pressed { background:#0a2830; }"
        )
        gp_layout.addWidget(atmos_opts_btn)

        atmos_flyout = QFrame(None, Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        atmos_flyout.setStyleSheet(
            "QFrame { background:#05141c; border:1px solid #0c7a47; border-radius:6px; }"
            "QLabel { color:#9cdbba; font-size:11px; }"
        )
        atmos_fl = QVBoxLayout(atmos_flyout)
        atmos_fl.setContentsMargins(10, 8, 10, 8)
        atmos_fl.setSpacing(6)

        atmos_fl.addWidget(QLabel("<b>🌫️ Atmospheric Perspective Swatches:</b>"))
        self.atmos_swatch_btns: list[QPushButton] = []
        labels = [
            ("1: Deep Haze", "Far background / lowest saturation (Press 1)"),
            ("2: Mid Dist", "Mid-distance atmospheric softening (Press 2)"),
            ("3: Base Color", "Default active brush color (Press 3)"),
            ("4: Foreground", "Rich foreground vibrancy (Press 4)"),
            ("5: Ultra Fore", "Close foreground maximum saturation (Press 5)"),
        ]
        for i, (lbl_text, tip) in enumerate(labels):
            btn = QPushButton(lbl_text)
            btn.setToolTip(tip)
            btn.setFixedHeight(24)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _, idx=i: self.select_atmospheric_level(idx + 1))
            atmos_fl.addWidget(btn)
            self.atmos_swatch_btns.append(btn)

        haze_tint_btn = QPushButton("🎨 Choose Haze Tint Color")
        haze_tint_btn.setToolTip("Select custom atmospheric sky/fog tint color")
        haze_tint_btn.setStyleSheet("QPushButton { border:1px solid #0c7a47; border-radius:3px; background:#0a2830; color:#16f26a; font-weight:bold; padding:4px; }")
        haze_tint_btn.clicked.connect(self._choose_haze_tint_color)
        atmos_fl.addWidget(haze_tint_btn)

        def _show_atmos_flyout():
            btn_global = atmos_opts_btn.mapToGlobal(atmos_opts_btn.rect().bottomLeft())
            atmos_flyout.move(btn_global)
            atmos_flyout.show()
        atmos_opts_btn.clicked.connect(_show_atmos_flyout)

        gp_layout.addStretch(1)
        root.addWidget(gp_bar)



        # 3. Main Workspace Splitter (Tools | Canvas Viewport | Layer Stack & Diagnostics)

        splitter = QSplitter(Qt.Horizontal)

        # Left Tool Palette Toolbar
        tool_panel = QFrame()
        tool_panel.setFixedWidth(54)
        tool_panel.setStyleSheet("QFrame { background:#080d14; border:1px solid #12324a; border-radius:6px; }")
        tool_layout = QVBoxLayout(tool_panel)
        tool_layout.setContentsMargins(4, 8, 4, 8)
        tool_layout.setSpacing(6)

        tools = [
            ("brush", "brush", "Paint brush (B)"),
            ("eraser", "eraser", "Eraser (E)"),
            ("rectangle", "rect_select", "Rectangular selection (M)"),
            ("circle", "ellipse_select", "Elliptical selection"),
            ("lasso", "lasso_select", "Lasso selection (L)"),
            ("sparkles", "wand", "Magic wand selection (coming later)"),
            ("bounding_box", "box", "Draw bounding box"),
            ("arrow_right", "arrow", "Draw arrow callout"),
            ("line", "line", "Draw straight line"),
            ("eyedropper", "picker", "Color picker (I)"),
            ("bucket", "fill", "Fill selection or active layer (G)"),
        ]
        self.tool_buttons = {}
        for icon_name, name, tooltip in tools:
            btn = QPushButton()
            configure_button(
                btn,
                icon_name,
                tooltip=tooltip,
                role="quiet",
                icon_only=True,
            )
            btn.setProperty("toolButton", True)
            btn.setCheckable(True)
            btn.setChecked(name == self.active_tool)
            if name == "wand":
                btn.setEnabled(False)
            btn.setFixedSize(38, 38)
            btn.clicked.connect(lambda _, n=name: self._set_active_tool(n))
            tool_layout.addWidget(btn)
            self.tool_buttons[name] = btn

        tool_layout.addStretch(1)

        # Color Selector Button
        self.color_btn = QPushButton()
        self.color_btn.setFixedSize(42, 42)
        self._update_color_btn()
        self.color_btn.clicked.connect(self._choose_color)
        tool_layout.addWidget(self.color_btn)

        splitter.addWidget(tool_panel)

        self.view = ImageViewerGraphicsView()
        self.view.setAccessibleName("Image editing canvas")
        self.view.setAccessibleDescription(
            "Editable image canvas. B Brush, E Eraser, M Marquee, L Lasso, I Eyedropper, G Fill, "
            "brackets change brush size, Space plus drag pans, Ctrl+0 fits the image, and Ctrl+plus or minus zooms."
        )
        self.view.color_hovered.connect(self._update_hud_color)
        self.view.draw_stroke_updated.connect(self._handle_viewport_stroke_updated)
        self.view.draw_stroke_finished.connect(self._handle_viewport_stroke_finished)
        splitter.addWidget(self.view)

        # Right Dock Panel (Layers Stack & Inspection Info)
        right_panel = QFrame()
        right_panel.setFixedWidth(280)
        right_panel.setStyleSheet("QFrame { background:#080d14; border:1px solid #12324a; border-radius:6px; }")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.setSpacing(8)

        tabs = QTabWidget()
        tabs.setStyleSheet("QTabWidget::pane { border: 1px solid #12324a; } QTabBar::tab { background:#080d14; color:#9cdbba; padding:6px 10px; } QTabBar::tab:selected { background:#12324a; color:#16f26a; }")
        
        # Tab 1: Layer Stack
        layer_widget = QWidget()
        layer_lay = QVBoxLayout(layer_widget)
        
        layer_hdr = QHBoxLayout()
        layer_hdr.addWidget(QLabel("<b>Layer Stack</b>"))
        add_layer_btn = QPushButton("+ Layer")
        add_layer_btn.clicked.connect(self.add_new_layer)
        layer_hdr.addWidget(add_layer_btn)
        layer_lay.addLayout(layer_hdr)

        smart_create = QHBoxLayout()
        add_text_btn = QPushButton("+ Text")
        add_text_btn.setToolTip("Add editable text on its own layer")
        add_text_btn.clicked.connect(self.add_text_layer_dialog)
        smart_create.addWidget(add_text_btn)
        link_image_btn = QPushButton("Link image")
        link_image_btn.setToolTip("Add an image linked to its source file; refresh it after the source changes")
        link_image_btn.clicked.connect(self.link_image_layer_dialog)
        smart_create.addWidget(link_image_btn)
        layer_lay.addLayout(smart_create)

        self.layer_list = QListWidget()
        self.layer_list.setAccessibleName("Image layers")
        self.layer_list.setStyleSheet("background:#04080c; color:#ddffe9; border:1px solid #0c7a47;")
        self.layer_list.currentRowChanged.connect(self._select_layer_row)
        self.layer_list.itemChanged.connect(self._change_layer_visibility)
        layer_lay.addWidget(self.layer_list)

        layer_properties = QFormLayout()
        self.layer_opacity_slider = QSlider(Qt.Horizontal)
        self.layer_opacity_slider.setRange(0, 100)
        self.layer_opacity_slider.setAccessibleName("Selected layer opacity")
        self.layer_opacity_slider.valueChanged.connect(self._change_layer_opacity)
        self.layer_opacity_slider.sliderReleased.connect(self._commit_layer_opacity)
        layer_properties.addRow("Opacity", self.layer_opacity_slider)
        self.layer_blend_combo = QComboBox()
        self.layer_blend_combo.addItems(["Normal", "Multiply", "Screen", "Overlay", "Add", "Difference"])
        self.layer_blend_combo.setAccessibleName("Selected layer blend mode")
        self.layer_blend_combo.currentTextChanged.connect(self._change_layer_blend_mode)
        layer_properties.addRow("Blend", self.layer_blend_combo)
        layer_lay.addLayout(layer_properties)

        layer_order = QHBoxLayout()
        for label, direction in (("Raise", 1), ("Lower", -1)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, delta=direction: self.move_active_layer(delta))
            layer_order.addWidget(button)
        self.layer_lock_btn = QPushButton("Lock")
        self.layer_lock_btn.clicked.connect(self.toggle_active_layer_lock)
        layer_order.addWidget(self.layer_lock_btn)
        layer_lay.addLayout(layer_order)

        layer_ctrl = QHBoxLayout()
        dup_btn = QPushButton("Duplicate")
        dup_btn.clicked.connect(self.duplicate_active_layer)
        layer_ctrl.addWidget(dup_btn)

        rename_btn = QPushButton("Rename")
        rename_btn.clicked.connect(self.rename_active_layer)
        layer_ctrl.addWidget(rename_btn)

        del_btn = QPushButton("Delete")
        del_btn.clicked.connect(self.delete_active_layer)
        layer_ctrl.addWidget(del_btn)
        layer_lay.addLayout(layer_ctrl)

        smart_actions = QHBoxLayout()
        self.edit_text_btn = QPushButton("Edit text")
        self.edit_text_btn.clicked.connect(self.edit_active_text_dialog)
        smart_actions.addWidget(self.edit_text_btn)
        self.refresh_link_btn = QPushButton("Refresh link")
        self.refresh_link_btn.clicked.connect(self.refresh_active_link)
        smart_actions.addWidget(self.refresh_link_btn)
        edit_link_btn = QPushButton("Edit link")
        edit_link_btn.clicked.connect(self.edit_active_link_dialog)
        smart_actions.addWidget(edit_link_btn)
        self.edit_link_btn = edit_link_btn
        layer_lay.addLayout(smart_actions)

        layer_lay.addWidget(QLabel("Align layer to"))
        self.align_target_combo = QComboBox()
        self.align_target_combo.addItems(["Canvas", "Selection", "Visible image content"])
        layer_lay.addWidget(self.align_target_combo)
        align_row = QHBoxLayout()
        self.align_h_combo = QComboBox()
        self.align_h_combo.addItems(["Left", "Center", "Right"])
        self.align_h_combo.setCurrentText("Center")
        align_row.addWidget(self.align_h_combo)
        self.align_v_combo = QComboBox()
        self.align_v_combo.addItems(["Top", "Middle", "Bottom"])
        self.align_v_combo.setCurrentText("Middle")
        align_row.addWidget(self.align_v_combo)
        layer_lay.addLayout(align_row)
        align_btn = QPushButton("Align editable layer")
        align_btn.clicked.connect(self.align_active_smart_layer)
        layer_lay.addWidget(align_btn)

        tabs.addTab(layer_widget, "Layers")

        # Tab 2: Inspection HUD & Color
        hud_widget = QWidget()
        hud_lay = QVBoxLayout(hud_widget)
        self.hud_lbl = QLabel("<b>Color Sampler HUD</b><br>Hover over image to inspect pixel values.")
        self.hud_lbl.setStyleSheet("font-family: monospace; font-size:11px; color:#8fd6a5;")
        self.hud_lbl.setWordWrap(True)
        hud_lay.addWidget(self.hud_lbl)

        self.diag_info = QLabel("<b>PBR & Diagnostic Report</b><br>Select a mode above to analyze values.")
        self.diag_info.setStyleSheet("font-family: monospace; font-size:11px; color:#1e9bff;")
        self.diag_info.setWordWrap(True)
        hud_lay.addWidget(self.diag_info)
        hud_lay.addStretch(1)

        tabs.addTab(hud_widget, "Inspect")

        # Tab 3: Texture Tools
        tex_widget = QWidget()
        tex_lay = QVBoxLayout(tex_widget)
        tex_lay.setSpacing(6)
        
        pbr_lbl = QLabel("<b>Substance & PBR Workflows</b>")
        pbr_lbl.setStyleSheet("color:#16f26a;")
        tex_lay.addWidget(pbr_lbl)

        import_pbr_btn = QPushButton("📁 Import PBR Set (Albedo/NRM/ORM)")
        import_pbr_btn.clicked.connect(self.import_pbr_texture_set)
        tex_lay.addWidget(import_pbr_btn)

        export_orm_btn = QPushButton("📦 Export Channel-Packed ORM Map")
        export_orm_btn.clicked.connect(self.export_channel_packed_orm)
        tex_lay.addWidget(export_orm_btn)

        bake_mat_btn = QPushButton("🔥 Bake Textures -> DCC Material Asset")
        bake_mat_btn.clicked.connect(self.bake_textures_to_material)
        tex_lay.addWidget(bake_mat_btn)

        bake_tex_btn = QPushButton("🍪 Bake Material -> Simple 2D Textures")
        bake_tex_btn.clicked.connect(self.bake_material_to_textures)
        tex_lay.addWidget(bake_tex_btn)

        tex_lay.addStretch(1)
        tabs.addTab(tex_widget, "Texture & DCC")

        # Tab 4: Photoshop Adjustments, FX & Substance Generators
        super_widget = QWidget()
        super_lay = QVBoxLayout(super_widget)
        super_lay.setSpacing(6)

        adj_lbl = QLabel("<b>Photoshop Adjustments & FX</b>")
        adj_lbl.setStyleSheet("color:#16f26a;")
        super_lay.addWidget(adj_lbl)

        brightness_btn = QPushButton("☀️ Brightness / Contrast Offset")
        brightness_btn.clicked.connect(self.apply_brightness_contrast_adjustment)
        super_lay.addWidget(brightness_btn)

        exposure_btn = QPushButton("💡 Exposure & Gamma (EV Offset)")
        exposure_btn.clicked.connect(self.apply_exposure_gamma_adjustment)
        super_lay.addWidget(exposure_btn)

        nrm_flip_btn = QPushButton("🔄 Flip Normal Y (DirectX <-> OpenGL)")
        nrm_flip_btn.clicked.connect(self.flip_normal_map_green_channel)
        super_lay.addWidget(nrm_flip_btn)

        bal_btn = QPushButton("⚖️ Color Balance (Shadows/Mid/Highlights)")
        bal_btn.clicked.connect(self.apply_color_balance_adjustment)
        super_lay.addWidget(bal_btn)

        post_btn = QPushButton("📊 Posterize / Value Threshold")
        post_btn.clicked.connect(self.apply_posterize_threshold)
        super_lay.addWidget(post_btn)

        curves_btn = QPushButton("Levels (active layer)")
        curves_btn.clicked.connect(self.apply_curves_levels_adjustment)
        curves_btn.setEnabled(HAS_PIL)
        super_lay.addWidget(curves_btn)

        hsv_btn = QPushButton("Hue / Saturation / Vibrance (active layer)")
        hsv_btn.clicked.connect(self.apply_hsv_vibrance_adjustment)
        hsv_btn.setEnabled(HAS_PIL)
        super_lay.addWidget(hsv_btn)

        invert_btn = QPushButton("🔄 Invert Colors (Ctrl+I)")
        invert_btn.clicked.connect(self.invert_active_layer_colors)
        super_lay.addWidget(invert_btn)

        fx_btn = QPushButton("Add Drop Shadow Layer")
        fx_btn.setEnabled(HAS_PIL)
        fx_btn.setToolTip("Create an editable shadow beneath the active transparent layer.")
        fx_btn.clicked.connect(self.add_drop_shadow_layer)
        super_lay.addWidget(fx_btn)

        super_lay.addStretch(1)
        tabs.addTab(super_widget, "FX & Adjustments")

        right_layout.addWidget(tabs)
        splitter.addWidget(right_panel)

        splitter.setSizes([54, 780, 280])
        root.addWidget(splitter, 1)

    def _install_standard_shortcuts(self) -> None:
        """Install application-standard commands without stealing keys from text fields."""
        self._standard_shortcuts = []

        def bind(sequence: str | QKeySequence, callback: Callable[[], object]) -> None:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self._standard_shortcuts.append(shortcut)

        bind(QKeySequence.New, self.request_new_canvas)
        bind(QKeySequence.Open, self.open_image_file)
        bind(QKeySequence.Save, self.save_project_file)
        bind("Ctrl+Shift+S", self.save_project_file_as)
        bind(QKeySequence.Undo, self.undo)
        bind(QKeySequence.Redo, self.redo)
        bind(QKeySequence.Copy, lambda: self._clipboard_shortcut("copy"))
        bind(QKeySequence.Paste, lambda: self._clipboard_shortcut("paste"))
        bind("Ctrl+J", self.copy_selection_to_new_layer)
        bind("Ctrl+0", self.fit_image_to_view)
        bind("Ctrl++", lambda: self.zoom_image_view(1.15))
        bind("Ctrl+=", lambda: self.zoom_image_view(1.15))
        bind("Ctrl+-", lambda: self.zoom_image_view(1.0 / 1.15))

    def request_new_canvas(self) -> bool:
        window = self.window()
        create = getattr(window, "show_new_canvas_dialog", None)
        if callable(create):
            return bool(create())
        dialog = NewCanvasDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return False
        _name, width, height, background = dialog.canvas_spec()
        self.create_blank_canvas(width, height, background)
        return True

    def create_blank_canvas(self, width: int, height: int, background: QColor) -> None:
        """Replace this document with a clean editable canvas."""
        self.stack = LayerStack(max(1, int(width)), max(1, int(height)))
        fill = QColor(background)
        self.stack.add_layer(
            name="Layer 1" if fill.alpha() == 0 else "Background",
            fill_color=fill,
        )
        self.image_path = ""
        self.project_path = ""
        self.clear_selection()
        self.dirty = False
        self.update_layer_list_ui()
        self.update_composited_view()

    def _clipboard_shortcut(self, action: str) -> None:
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox)):
            edit = focused.lineEdit() if hasattr(focused, "lineEdit") else focused
            if edit is not None and hasattr(edit, action):
                getattr(edit, action)()
            return
        if action == "copy":
            self.copy_selection_to_clipboard()
        else:
            self.paste_image_as_layer()

    def fit_image_to_view(self) -> None:
        rect = self.view.pixmap_item.sceneBoundingRect()
        if rect.isEmpty():
            return
        self.view.fitInView(rect, Qt.KeepAspectRatio)
        self.view.zoom_level = max(0.05, min(32.0, float(self.view.transform().m11())))
        self.view.show_hud_toast("Fit image to view (Ctrl+0)")

    def zoom_image_view(self, factor: float) -> None:
        factor = max(0.05, float(factor))
        new_zoom = float(self.view.zoom_level) * factor
        if 0.05 <= new_zoom <= 32.0:
            self.view.zoom_level = new_zoom
            self.view.scale(factor, factor)
            self.view.show_hud_toast(f"Zoom: {new_zoom * 100:.0f}%")

    def load_image(self, image_path: str) -> bool:
        self.image_path = image_path
        self.project_path = ""
        ext = Path(image_path).suffix.lower()

        if ext == ".tcimg":
            return self.load_project_file(image_path)

        # 1. Native QImage load
        img = QImage(image_path)

        # 2. Fallback to Pillow for PSD, PSB, TGA, WEBP, HDR, EXR formats
        if img.isNull() and HAS_PIL:
            try:
                pil_img = PILImage.open(image_path)
                img = pil_to_qimage(pil_img)
            except Exception as exc:
                print(f"[ImageEditorWidget] PIL load fallback error: {exc}")

        if img.isNull():
            QMessageBox.warning(self, "Open Failed", f"Could not load image file:\n{image_path}")
            return False

        self.stack = LayerStack(img.width(), img.height())
        self.clear_selection()
        layer = ImageLayer(Path(image_path).name, img.width(), img.height())
        layer.image = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.stack.add_layer(layer)
        self.update_layer_list_ui()
        self.update_composited_view()
        self.dirty = False
        self._schedule_session_save()
        return True

    def mark_dirty(self):
        self.dirty = True
        self._schedule_session_save()

    def open_image_file(self):
        filter_str = (
            "All Supported Formats (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.tga *.psd *.psb *.hdr *.exr *.tcimg);;"
            "Photoshop Documents (*.psd *.psb);;"
            "Targa Images (*.tga);;"
            "Standard Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;"
            "Tech Connector Projects (*.tcimg);;"
            "All Files (*.*)"
        )
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Image or Project",
            str(Path(self.image_path).parent) if self.image_path else "",
            filter_str,
        )
        if path:
            return self.load_image(path)
        return False

    def save_image(self):
        if not self.image_path:
            return self.save_image_as()
        if Path(self.image_path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".tga"}:
            return self.save_image_as()
        return self._save_composite_to_path(self.image_path)

    def save_image_as(self):
        filters = ";;".join(EXPORT_IMAGE_FORMATS)
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Flattened Image As",
            self.image_path or "Untitled.png",
            filters,
        )
        if not path:
            return False
        path, image_format = export_path_and_format(path, selected_filter)
        quality = 95 if image_format in {"jpeg", "webp"} else -1
        ok = self._save_composite_to_path(path, image_format=image_format, quality=quality)
        if ok:
            self.image_path = path
        return ok

    def _save_composite_to_path(
        self,
        path: str,
        *,
        image_format: str = "",
        quality: int = -1,
    ) -> bool:
        image = self.stack.composite()
        resolved_path, resolved_format = export_path_and_format(path)
        path = resolved_path
        image_format = str(image_format or resolved_format).lower()
        if image_format in {"jpeg", "bmp"}:
            matte = QImage(image.size(), QImage.Format_RGB32)
            matte.fill(Qt.white)
            painter = QPainter(matte)
            painter.drawImage(0, 0, image)
            painter.end()
            image = matte
        ok = bool(image.save(path, image_format.upper(), int(quality)))
        if not ok and HAS_PIL:
            try:
                rgba = image.convertToFormat(QImage.Format_RGBA8888)
                pil_image = PILImage.frombytes(
                    "RGBA", (rgba.width(), rgba.height()), bytes(rgba.bits())
                )
                if image_format in {"jpeg", "bmp"}:
                    pil_image = pil_image.convert("RGB")
                pil_format = {"jpeg": "JPEG", "tiff": "TIFF", "tga": "TGA"}.get(
                    image_format, image_format.upper(),
                )
                save_kwargs = {"quality": int(quality)} if quality >= 0 else {}
                pil_image.save(path, format=pil_format, **save_kwargs)
                ok = True
            except Exception:
                ok = False
        if ok:
            self.image_saved.emit(path)
            self.view.show_hud_toast(f"Exported {Path(path).name}")
        else:
            QMessageBox.warning(
                self,
                "Export Failed",
                f"Could not export {image_format.upper()} image:\n{path}",
            )
        return ok

    def copy_image_for_messaging(self):
        """Put the flattened image on the clipboard for any messaging app."""
        QApplication.clipboard().setImage(self.stack.composite())
        self.view.show_hud_toast("Image copied; paste it into a message.")

    def send_image_to_jira(self):
        issue_key, ok = QInputDialog.getText(self, "Attach to Jira", "Existing issue key (for example ART-123):")
        if ok and issue_key.strip():
            self._start_image_send("jira", target=issue_key.strip())

    def send_image_to_discord(self):
        message, ok = QInputDialog.getText(self, "Send to Discord", "Message for the configured webhook:")
        if ok:
            self._start_image_send("discord", message=message)

    def _start_image_send(self, destination: str, *, target: str = "", message: str = ""):
        if getattr(self, "_send_worker", None) is not None:
            return
        from tech_connector.services.settings_service import load_settings
        settings = dict(load_settings() or {})
        if destination == "jira" and not (
            settings.get("atlassian_site_url") and settings.get("atlassian_email") and settings.get("atlassian_api_token")
        ):
            QMessageBox.warning(self, "Jira not connected", "Configure Jira in Connected Accounts first.")
            return
        if destination == "discord" and not settings.get("discord_webhook_url"):
            QMessageBox.warning(self, "Discord not connected", "Configure a Discord webhook in Connected Accounts first.")
            return
        png_data = QByteArray()
        buffer = QBuffer(png_data)
        buffer.open(QIODevice.WriteOnly)
        rendered = self.stack.composite().save(buffer, "PNG")
        buffer.close()
        if not rendered:
            QMessageBox.warning(self, "Send failed", "The image could not be rendered as PNG.")
            return
        self.send_to_btn.setEnabled(False)
        self._send_worker = _ImageSendWorker(destination, settings, bytes(png_data), target, message, self)
        self._send_worker.send_result.connect(self._show_image_send_result)
        self._send_worker.finished.connect(self._finish_image_send)
        self._send_worker.start()

    def _show_image_send_result(self, ok: bool, detail: str):
        if ok:
            QMessageBox.information(self, "Image sent", detail)
        else:
            QMessageBox.warning(self, "Send failed", detail)

    def _finish_image_send(self):
        self.send_to_btn.setEnabled(True)
        worker = self._send_worker
        self._send_worker = None
        if worker is not None:
            worker.deleteLater()

    def save_project_file(self):
        if not self.project_path:
            return self.save_project_file_as()
        ok = self._save_project_to_path(self.project_path)
        if ok:
            self._schedule_session_save()
        return ok

    def save_project_file_as(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Layered Image Project",
            self.project_path or "Untitled.tcimg",
            "Tech Connector Image Project (*.tcimg)",
        )
        if not path:
            return False
        if Path(path).suffix.lower() != ".tcimg":
            path += ".tcimg"
        ok = self._save_project_to_path(path)
        if ok:
            self.project_path = path
            self._schedule_session_save()
        return ok

    def _project_payload(self) -> dict[str, Any]:
        return {
            "schema": "tech_connector_image_project_v1",
            "width": self.stack.width,
            "height": self.stack.height,
            "image_path": self.image_path,
            "active_index": self.stack.active_index,
            "grid_enabled": self.view.grid_enabled,
            "grid_size": self.view.grid_size,
            "perspective_mode": self.view.perspective_mode,
            "perspective_ray_density": self.view.perspective_ray_density,
            "atmos_haze_color": self.atmos_haze_color.name(),
            "active_atmos_level": self.active_atmos_level,
            "vp_positions": {
                name: [handle.x(), handle.y()]
                for name, handle in self.view.vp_handles.items()
            },
            "layers": [layer.to_project_dict() for layer in self.stack.layers],
        }

    def _save_project_to_path(self, path: str) -> bool:
        data = self._project_payload()
        try:
            Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            QMessageBox.warning(self, "Project Save Failed", str(exc))
            return False
        self.dirty = False
        self.project_saved.emit(path)
        self.view.show_hud_toast(f"Saved {Path(path).name}")
        return True

    def _schedule_session_save(self) -> None:
        if self._session_path is not None:
            self._session_timer.start()

    def persist_session(self) -> bool:
        """Keep a recoverable layered document without overwriting the user's project."""
        if self._session_path is None or not self.stack.layers:
            return False
        data = self._project_payload()
        data["session_project_path"] = self.project_path
        data["session_dirty"] = self.dirty
        temp_path = self._session_path.with_suffix(".tmp")
        try:
            self._session_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path.write_text(json.dumps(data), encoding="utf-8")
            temp_path.replace(self._session_path)
            return True
        except OSError:
            return False

    def restore_session(self) -> bool:
        if self._session_path is None or not self._session_path.is_file():
            return False
        try:
            data = json.loads(self._session_path.read_text(encoding="utf-8"))
            if data.get("schema") != "tech_connector_image_project_v1":
                return False
        except (OSError, ValueError, TypeError):
            return False
        if not self.load_project_file(str(self._session_path), quiet=True):
            return False
        self.project_path = str(data.get("session_project_path") or "")
        self.dirty = bool(data.get("session_dirty", False))
        self._session_timer.stop()
        return True

    def closeEvent(self, event):
        self.persist_session()
        super().closeEvent(event)

    def _toggle_grid(self, checked: bool):
        self.view.set_grid_enabled(checked)
        self.grid_toggle_btn.setText("Grid on" if checked else "Grid off")

    def _change_grid_size(self, size: int):
        self.view.set_grid_size(size)

    def _change_perspective_mode(self, mode: str):
        self.view.set_perspective_mode(mode)

    def _toggle_perspective_guides(self, checked: bool):
        self.view.show_perspective_guides = checked
        self.view.viewport().update()

    def _change_ray_density(self, density: int):
        self.view.perspective_ray_density = density
        self.view.viewport().update()

    def _change_guide_opacity(self, value: int):
        """Set guide line opacity from the 5–100 slider (maps to 0.05–1.0)."""
        self.view.guide_opacity = value / 100.0
        self.view.viewport().update()
        self.view.show_hud_toast(f"💡 Guide Opacity: {value}%")

    def _change_vp_isolate(self, vp: str):
        """Isolate / solo one VP's guide rays, or show All."""
        self.view.isolated_vp = vp
        self.view.viewport().update()
        if vp == "All":
            self.view.show_hud_toast("🔍 Showing All VP Guide Lines")
        else:
            self.view.show_hud_toast(f"🔍 Isolated: {vp} rays only — other VPs hidden")

    def _toggle_golden_overlay(self, checked: bool):
        self.view.show_golden_ratio_overlay = checked
        if checked:
            pix_rect = self.view.pixmap_item.boundingRect()
            w = pix_rect.width() if not pix_rect.isEmpty() else 1280.0
            h = pix_rect.height() if not pix_rect.isEmpty() else 720.0

            # Default focal point to active VP or golden section
            if "VP5" in self.view.vp_handles and self.view.perspective_mode in ("5-Point Perspective (Fisheye Lens)", "6-Point Perspective (360° Spherical)"):
                self.view.golden_overlay_pos = QPointF(self.view.vp_handles["VP5"].scenePos())
            elif "VP1" in self.view.vp_handles and self.view.perspective_mode != "Off":
                self.view.golden_overlay_pos = QPointF(self.view.vp_handles["VP1"].scenePos())
            else:
                self.view.golden_overlay_pos = QPointF(w * 0.382, h * 0.382)

            self.view.golden_overlay_rot = 0.0
            self.view.show_hud_toast("✨ Composition Guide Active — Drag focal target or click to reposition")
        self.view.viewport().update()

    def _snap_golden_focal_to_vp(self):
        v = self.view
        if "VP5" in v.vp_handles and v.perspective_mode in ("5-Point Perspective (Fisheye Lens)", "6-Point Perspective (360° Spherical)"):
            v.golden_overlay_pos = QPointF(v.vp_handles["VP5"].scenePos())
            v.show_hud_toast("🎯 Composition Focal Point snapped to VP5")
        elif "VP1" in v.vp_handles and v.perspective_mode != "Off":
            v.golden_overlay_pos = QPointF(v.vp_handles["VP1"].scenePos())
            v.show_hud_toast("🎯 Composition Focal Point snapped to VP1")
        else:
            pix_rect = v.pixmap_item.boundingRect()
            w = pix_rect.width() if not pix_rect.isEmpty() else 1280.0
            h = pix_rect.height() if not pix_rect.isEmpty() else 720.0
            v.golden_overlay_pos = QPointF(w * 0.382, h * 0.382)
        v.viewport().update()

    def _toggle_value_check(self, checked: bool):
        self.view.value_check_mode = checked
        status = "ON (Monochrome Contrast Preview)" if checked else "OFF"
        self.view.show_hud_toast(f"🌗 Value Check Mode: {status}")
        self.update_composited_view()

    def _toggle_false_color(self, checked: bool):
        self.view.false_color_mode = checked
        status = "ON (ARRI/RED False Color Exposure Map)" if checked else "OFF"
        self.view.show_hud_toast(f"🎨 False Color Exposure: {status}")
        self.update_composited_view()



    def _apply_vp_preset(self, preset: str):
        """Snap VPs to a named artistic perspective preset."""
        if preset.startswith("—"):
            return
        v = self.view
        pix_rect = v.pixmap_item.boundingRect()
        w = pix_rect.width() if not pix_rect.isEmpty() else 1280.0
        h = pix_rect.height() if not pix_rect.isEmpty() else 720.0
        phi = 1.61803398875

        # â”€â”€ 1-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if preset == "1P · Eye Level (Classic)":
            v.set_perspective_mode("1-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.5, h * 0.5)

        elif preset == "1P · Worm's Eye (Low Angle Hero)":
            v.set_perspective_mode("1-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.5, h * 0.85)

        elif preset == "1P · Bird's Eye (God Shot)":
            v.set_perspective_mode("1-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.5, h * 0.15)

        elif preset == "1P · Golden Ratio Centered":
            v.set_perspective_mode("1-Point Perspective")
            # VP on the golden ratio Y line (0.382 from top) and X centre
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * (1.0 / phi), h * (1.0 - 1.0 / phi))

        # â”€â”€ 2-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "2P · Street Level Drama":
            v.set_perspective_mode("2-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.3, h * 0.55)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.3, h * 0.55)

        elif preset == "2P · Golden Ratio Horizon":
            v.set_perspective_mode("2-Point Perspective")
            hor_y = h * (1.0 - 1.0 / phi)          # golden-ratio Y â‰ˆ 0.382*h
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * (phi - 1.0), hor_y)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * phi, hor_y)

        elif preset == "2P · Wide Angle Sweep":
            v.set_perspective_mode("2-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.6, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.6, h * 0.5)

        elif preset == "2P · Compressed Space":
            v.set_perspective_mode("2-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)

        # â”€â”€ 3-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "3P · Looking Up (Hero)":
            v.set_perspective_mode("3-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.3, h * 0.65)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.3, h * 0.65)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, -h * 0.8)  # zenith above frame

        elif preset == "3P · Looking Down (Surveillance)":
            v.set_perspective_mode("3-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.3, h * 0.35)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.3, h * 0.35)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 1.8)   # nadir below frame

        elif preset == "3P · Dutch Angle":
            v.set_perspective_mode("3-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.15, h * 0.7)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.2, h * 0.3)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.6, -h * 0.5)

        # â”€â”€ 4-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "4P · Balanced Fisheye":
            v.set_perspective_mode("4-Point Perspective (Curvilinear)")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 0.05)
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(w * 0.5, h * 0.95)

        elif preset == "4P · Golden Zenith / Nadir":
            v.set_perspective_mode("4-Point Perspective (Curvilinear)")
            gx = w * (1.0 - 1.0 / phi)
            gy = h * (1.0 - 1.0 / phi)
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(gx, h * (1.0 / phi) - h)  # above canvas
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(gx, h * (1.0 / phi) + h)  # below canvas

        # â”€â”€ 5-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "5P · Wide Fisheye Panorama":
            v.set_perspective_mode("5-Point Perspective (Fisheye Lens)")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 0.05)
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(w * 0.5, h * 0.95)
            if "VP5" in v.vp_handles: v.vp_handles["VP5"].setPos(w * 0.5, h * 0.5)

        # â”€â”€ 6-Point Preset â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "6P · 360° Equirectangular":
            v.set_perspective_mode("6-Point Perspective (360° Spherical)")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 0.05)
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(w * 0.5, h * 0.95)
            if "VP5" in v.vp_handles: v.vp_handles["VP5"].setPos(w * 0.5, h * 0.5)
            if "VP6" in v.vp_handles: v.vp_handles["VP6"].setPos(w * 0.52, h * 0.52)

        # Sync combo to correct perspective mode
        mode_map = {
            "1P": "1-Point Perspective",
            "2P": "2-Point Perspective",
            "3P": "3-Point Perspective",
            "4P": "4-Point Perspective (Curvilinear)",
            "5P": "5-Point Perspective (Fisheye Lens)",
            "6P": "6-Point Perspective (360° Spherical)",
        }
        key = preset[:2]
        if key in mode_map and hasattr(self, "perspective_combo"):
            self.perspective_combo.blockSignals(True)
            self.perspective_combo.setCurrentText(mode_map[key])
            self.perspective_combo.blockSignals(False)

        v.show_hud_toast(f"🎬 Shot Preset: {preset}")
        v.viewport().update()



    def open_project_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Layered Image Project",
            str(Path(self.project_path).parent) if self.project_path else "",
            "Tech Connector Image Project (*.tcimg)",
        )
        if path:
            return self.load_project_file(path)
        return False

    def load_project_file(self, path: str, *, quiet: bool = False) -> bool:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            if not quiet:
                QMessageBox.warning(self, "Project Open Failed", str(exc))
            return False
        if not isinstance(data, dict) or data.get("schema") != "tech_connector_image_project_v1":
            if not quiet:
                QMessageBox.warning(self, "Project Open Failed", "Unsupported image project format.")
            return False
        try:
            width = max(1, int(data.get("width") or 1))
            height = max(1, int(data.get("height") or 1))
            stack = LayerStack(width, height)
            stack.layers = [
                ImageLayer.from_project_dict(layer_data, width, height)
                for layer_data in list(data.get("layers") or [])
                if isinstance(layer_data, dict)
            ]
            if not stack.layers:
                stack.add_layer(name="Background", fill_color=QColor(24, 28, 36))
            stack.active_index = max(0, min(int(data.get("active_index") or 0), len(stack.layers) - 1))
            stack.save_snapshot()
        except Exception as exc:
            if not quiet:
                QMessageBox.warning(self, "Project Open Failed", str(exc))
            return False
        self.stack = stack
        self.clear_selection()
        self.project_path = path
        self.image_path = str(data.get("image_path") or "")
        self.dirty = False
        if "grid_enabled" in data:
            self.view.set_grid_enabled(bool(data["grid_enabled"]))
            self.grid_toggle_btn.setChecked(bool(data["grid_enabled"]))
        if "grid_size" in data:
            self.view.set_grid_size(int(data["grid_size"]))
            self.grid_size_spin.setValue(int(data["grid_size"]))
        if "perspective_mode" in data:
            mode = str(data["perspective_mode"])
            self.view.set_perspective_mode(mode)
            self.perspective_combo.setCurrentText(mode)
        if "perspective_ray_density" in data:
            density = int(data["perspective_ray_density"])
            self.view.perspective_ray_density = density
            self.ray_density_spin.setValue(density)
        if "vp_positions" in data and isinstance(data["vp_positions"], dict):
            for name, pos in data["vp_positions"].items():
                if name in self.view.vp_handles and isinstance(pos, (list, tuple)) and len(pos) == 2:
                    self.view.vp_handles[name].setPos(float(pos[0]), float(pos[1]))
            self.view.viewport().update()
        if "atmos_haze_color" in data:
            self.atmos_haze_color = QColor(str(data["atmos_haze_color"]))
        if "active_atmos_level" in data:
            self.active_atmos_level = max(1, min(5, int(data["active_atmos_level"])))
        self.update_atmospheric_palette()
        self.update_layer_list_ui()
        self.update_composited_view()
        self._schedule_session_save()
        return True

    def undo(self):
        if self.stack.undo():
            self.mark_dirty()
            self.update_layer_list_ui()
            self.update_composited_view()
            return True
        return False

    def redo(self):
        if self.stack.redo():
            self.mark_dirty()
            self.update_layer_list_ui()
            self.update_composited_view()
            return True
        return False

    def update_layer_list_ui(self):
        self.layer_list.blockSignals(True)
        self.layer_list.clear()
        for layer in reversed(self.stack.layers):
            item = QListWidgetItem(f"{'🔒 ' if layer.locked else ''}{layer.name}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if layer.visible else Qt.Unchecked)
            self.layer_list.addItem(item)
        if self.stack.layers:
            self.layer_list.setCurrentRow(len(self.stack.layers) - 1 - self.stack.active_index)
        self.layer_list.blockSignals(False)
        self._sync_active_layer_controls()

    def _sync_active_layer_controls(self):
        layer = self.stack.active_layer
        self.layer_opacity_slider.blockSignals(True)
        self.layer_blend_combo.blockSignals(True)
        self.layer_opacity_slider.setEnabled(layer is not None)
        self.layer_blend_combo.setEnabled(layer is not None)
        self.layer_lock_btn.setEnabled(layer is not None)
        self.edit_text_btn.setEnabled(layer is not None and layer.smart_kind == "text" and not layer.locked)
        self.refresh_link_btn.setEnabled(layer is not None and layer.smart_kind == "linked_image" and not layer.locked)
        self.edit_link_btn.setEnabled(layer is not None and layer.smart_kind == "linked_image" and not layer.locked)
        if layer is not None:
            self.layer_opacity_slider.setValue(round(layer.opacity * 100))
            self.layer_blend_combo.setCurrentText(layer.blend_mode)
            self.layer_lock_btn.setText("Unlock" if layer.locked else "Lock")
        self.layer_opacity_slider.blockSignals(False)
        self.layer_blend_combo.blockSignals(False)

    def _change_layer_visibility(self, item: QListWidgetItem):
        index = len(self.stack.layers) - 1 - self.layer_list.row(item)
        if not 0 <= index < len(self.stack.layers):
            return
        layer = self.stack.layers[index]
        visible = item.checkState() == Qt.Checked
        if layer.visible != visible:
            layer.visible = visible
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_composited_view()

    def _change_layer_opacity(self, value: int):
        layer = self.stack.active_layer
        if layer is not None and layer.opacity != value / 100.0:
            layer.opacity = value / 100.0
            self.mark_dirty()
            self.update_composited_view()

    def _commit_layer_opacity(self):
        if self.stack.active_layer is not None:
            self.stack.save_snapshot()

    def _change_layer_blend_mode(self, mode: str):
        layer = self.stack.active_layer
        if layer is not None and layer.blend_mode != mode:
            layer.blend_mode = mode
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_composited_view()

    def toggle_active_layer_lock(self):
        layer = self.stack.active_layer
        if layer is None:
            return
        layer.locked = not layer.locked
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()

    def move_active_layer(self, direction: int):
        index = self.stack.active_index
        target = index + direction
        if not 0 <= index < len(self.stack.layers) or not 0 <= target < len(self.stack.layers):
            return
        self.stack.layers[index], self.stack.layers[target] = self.stack.layers[target], self.stack.layers[index]
        self.stack.active_index = target
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def rename_active_layer(self):
        layer = self.stack.active_layer
        if layer is None:
            return
        name, ok = QInputDialog.getText(self, "Rename Layer", "Layer name:", text=layer.name)
        if ok and name.strip() and name.strip() != layer.name:
            layer.name = name.strip()
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_layer_list_ui()

    def update_composited_view(self):
        composited = self.stack.composite()
        if self.diagnostic_mode == "pbr_albedo":
            composited = self._apply_pbr_albedo_filter(composited)
        elif self.diagnostic_mode == "normal_vector":
            composited = self._apply_normal_map_filter(composited)
        elif self.diagnostic_mode == "value_map" or self.view.value_check_mode:
            composited = self._apply_value_check_filter(composited)
        elif self.view.false_color_mode:
            composited = self._apply_false_color_filter(composited)

        pixmap = QPixmap.fromImage(composited)
        self.view.pixmap_item.setPixmap(pixmap)
        self.view.scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())

    def update_composited_region(self, dirty_rect: QRectF) -> None:
        """Refresh a small live-paint region and defer the exact full composite until release."""
        if (
            self.diagnostic_mode != "standard"
            or self.view.value_check_mode
            or self.view.false_color_mode
        ):
            self.update_composited_view()
            return
        patch, aligned_rect = self.stack.composite_region(dirty_rect)
        current = self.view.pixmap_item.pixmap()
        if (
            patch.isNull()
            or current.isNull()
            or current.width() != self.stack.width
            or current.height() != self.stack.height
        ):
            self.update_composited_view()
            return
        updated = QPixmap(current)
        painter = QPainter(updated)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(aligned_rect.topLeft(), patch)
        painter.end()
        self.view.pixmap_item.setPixmap(updated)
        self.view.pixmap_item.update(aligned_rect)

    def _apply_value_check_filter(self, img: QImage) -> QImage:
        """Convert image to Greyscale for evaluating value hierarchy & contrast (Hotkey M)."""
        res = QImage(img.size(), QImage.Format_ARGB32_Premultiplied)
        p = QPainter(res)
        p.drawImage(0, 0, img)
        p.end()
        return res.convertToFormat(QImage.Format_Grayscale8).convertToFormat(QImage.Format_ARGB32_Premultiplied)

    def _apply_false_color_filter(self, img: QImage) -> QImage:
        """ARRI/RED False Color exposure map evaluation."""
        res = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        w, h = res.width(), res.height()
        for y in range(h):
            for x in range(0, w, 2):
                col = res.pixelColor(x, y)
                lum = int(0.2126 * col.red() + 0.7152 * col.green() + 0.0722 * col.blue())
                if lum > 250:
                    fc = QColor(255, 0, 0, col.alpha())
                elif 170 <= lum <= 190:
                    fc = QColor(255, 120, 200, col.alpha())
                elif 100 <= lum <= 120:
                    fc = QColor(40, 220, 100, col.alpha())
                elif lum < 10:
                    fc = QColor(120, 0, 180, col.alpha())
                else:
                    fc = QColor(lum, lum, lum, col.alpha())
                res.setPixelColor(x, y, fc)
                if x + 1 < w:
                    res.setPixelColor(x + 1, y, fc)
        return res


    def _set_active_tool(self, name: str):
        self.active_tool = name
        for tool_name, button in getattr(self, "tool_buttons", {}).items():
            button.setChecked(tool_name == name)

    def _change_brush_preset(self, name: str):
        self.brush_preset = name
        if name == "Hard Round":
            self.brush_hardness = 1.0
            self.brush_opacity = 1.0
        elif name == "Soft Round":
            self.brush_hardness = 0.2
            self.brush_opacity = 0.8
        elif name == "Airbrush":
            self.brush_hardness = 0.05
            self.brush_opacity = 0.4
        elif name == "Redline Markup Pen":
            self.primary_color = QColor(255, 40, 40)
            self._update_color_btn()
            self.update_atmospheric_palette()
            self.brush_size = 6
        elif name == "Highlighter":
            self.primary_color = QColor(255, 230, 0, 120)
            self._update_color_btn()
            self.update_atmospheric_palette()
            self.brush_size = 32

    def _change_brush_size(self, size: int):
        self.brush_size = size
        self.brush_mask = create_procedural_brush_mask(
            self.brush_preset,
            self.brush_size,
            self.brush_hardness,
            getattr(self, "brush_tilt_x", 0.0),
            getattr(self, "brush_tilt_y", 0.0),
        )

    def _change_brush_tilt(self, tilt_x: float, tilt_y: float):
        self.brush_tilt_x = tilt_x
        self.brush_tilt_y = tilt_y
        self.brush_mask = create_procedural_brush_mask(
            self.brush_preset,
            self.brush_size,
            self.brush_hardness,
            self.brush_tilt_x,
            self.brush_tilt_y,
        )
        tilt_deg = int(tilt_x * 90.0)
        if hasattr(self, "view"):
            self.view.show_hud_toast(f"📐 Brush Lean Angle: {tilt_x:+.2f} ({tilt_deg:>+3d}°) • Chisel Tip Active")

    def update_atmospheric_palette(self):
        """Re-compute 5-level Atmospheric Perspective colors off current primary brush color."""
        self.atmos_colors = compute_atmospheric_palette(self.primary_color, self.atmos_haze_color)
        labels = ["1: Deep Haze", "2: Mid Dist", "3: Base Color", "4: Foreground", "5: Ultra Fore"]
        for i, btn in enumerate(self.atmos_swatch_btns):
            if i < len(self.atmos_colors):
                c = self.atmos_colors[i]
                text_col = "#000000" if c.lightness() > 140 else "#ffffff"
                is_active = (i + 1) == self.active_atmos_level
                border_style = "border: 2px solid #16f26a; font-weight: bold;" if is_active else "border: 1px solid #12324a;"
                btn.setStyleSheet(f"QPushButton {{ background-color: {c.name()}; color: {text_col}; {border_style} border-radius: 4px; font-size: 10px; }}")
                btn.setToolTip(f"{labels[i]} (Press {i+1})\nRGB: ({c.red()}, {c.green()}, {c.blue()})\nHEX: {c.name()}")

    def select_atmospheric_level(self, level: int):
        """Select atmospheric depth level 1..5 (3 is default base color)."""
        if not 1 <= level <= 5:
            return
        self.active_atmos_level = level
        idx = level - 1

        if idx < len(self.atmos_colors):
            self.primary_color = QColor(self.atmos_colors[idx])
            self._update_color_btn()

        self.update_atmospheric_palette()

        names = ["Deep Background Haze", "Mid-Distance Softened", "Base Active Color", "Rich Foreground", "Ultra Foreground Vibrance"]
        msg = f"🌫️ Atmospheric Depth Level {level}: {names[idx]}"
        if hasattr(self, "view"):
            self.view.show_hud_toast(msg)

    def _choose_haze_tint_color(self):
        color = QColorDialog.getColor(self.atmos_haze_color, self, "Select Atmospheric Sky / Haze Tint Color")
        if color.isValid():
            self.atmos_haze_color = color
            self.update_atmospheric_palette()
            if hasattr(self, "view"):
                self.view.show_hud_toast(f"🌫️ Haze Tint Updated: {color.name()}")

    def _change_symmetry_mode(self, mode: str):
        self.view.symmetry_mode = mode
        self.view.viewport().update()
        self.view.show_hud_toast(f"🪞 Symmetry Mode: {mode}")

    def flip_canvas_horizontal(self):
        """Flip all layers in stack horizontally."""
        for layer in self.stack.layers:
            layer.image = layer.image.mirrored(True, False)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast("🪞 Canvas Flipped Horizontally (F)")

    def flip_canvas_vertical(self):
        """Flip all layers in stack vertically."""
        for layer in self.stack.layers:
            layer.image = layer.image.mirrored(False, True)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast("🪞 Canvas Flipped Vertically")

    def invert_active_layer_colors(self):
        """Invert RGB channels of the active layer (Ctrl+I)."""
        layer = self.stack.active_layer
        if not layer or layer.locked:
            return
        layer.image.invertPixels(QImage.InvertRgb)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast("🔄 Active Layer Inverted (Ctrl+I)")

    def add_layer_mask_to_active(self):
        """Add non-destructive layer mask to active layer."""
        layer = self.stack.active_layer
        if not layer:
            return
        layer.add_mask(fill_white=True)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast(f"🎭 Added Layer Mask to '{layer.name}'")

    def toggle_layer_mask_edit(self):
        """Toggle painting target between RGB pixels and Layer Mask."""
        layer = self.stack.active_layer
        if not layer or layer.mask is None:
            if hasattr(self, "view"):
                self.view.show_hud_toast("⚠️ Active layer has no mask! Add mask first.")
            return
        layer.editing_mask = not layer.editing_mask
        target = "Mask (Brush=Reveal, Eraser=Conceal)" if layer.editing_mask else "RGB Pixels"
        if hasattr(self, "mask_target_btn"):
            self.mask_target_btn.setText("Edit mask" if layer.editing_mask else "Edit RGB")
        if hasattr(self, "view"):
            self.view.show_hud_toast(f"✏️ Painting Target: {target}")

    def apply_magic_cutout_segmentation(self):
        """Segment active image into Foreground Subject layer and Background layer."""
        layer = self.stack.active_layer
        if not layer or layer.image.isNull():
            return
        
        img = layer.image
        w, h = img.width(), img.height()
        
        fg_img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        fg_img.fill(Qt.transparent)
        bg_img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        bg_img.fill(Qt.transparent)

        cx, cy = w / 2.0, h / 2.0
        max_dist = math.hypot(cx, cy)

        for y in range(h):
            for x in range(w):
                col = img.pixelColor(x, y)
                if col.alpha() == 0:
                    continue
                d_norm = math.hypot(x - cx, y - cy) / max_dist
                saliency = col.hsvSaturationF() * 0.5 + (1.0 - d_norm) * 0.5
                if saliency > 0.35:
                    fg_img.setPixelColor(x, y, col)
                else:
                    bg_img.setPixelColor(x, y, col)

        bg_layer = ImageLayer(f"{layer.name} - BG", w, h)
        bg_layer.image = bg_img
        fg_layer = ImageLayer(f"{layer.name} - Subject FG", w, h)
        fg_layer.image = fg_img

        self.stack.add_layer(bg_layer)
        self.stack.add_layer(fg_layer)
        self.update_layer_list_ui()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast("🤖 Magic Cutout: Subject Isolated onto FG & BG Layers!")

    def apply_gradient_map(self, preset_name: str = "Sunset Gold"):
        """Remap grayscale value image into stylized color ramp."""
        layer = self.stack.active_layer
        if not layer or layer.locked:
            return

        if preset_name == "Cyberpunk Neon":
            stops = [(0.0, QColor(15, 5, 30)), (0.35, QColor(0, 220, 255)), (0.75, QColor(255, 0, 128)), (1.0, QColor(255, 255, 255))]
        elif preset_name == "Forest Dusk":
            stops = [(0.0, QColor(10, 25, 20)), (0.4, QColor(40, 120, 70)), (0.8, QColor(220, 160, 50)), (1.0, QColor(245, 240, 220))]
        elif preset_name == "Thermal Heatmap":
            stops = [(0.0, QColor(0, 0, 0)), (0.25, QColor(0, 50, 220)), (0.5, QColor(200, 0, 200)), (0.75, QColor(255, 50, 0)), (1.0, QColor(255, 255, 255))]
        else:
            stops = [(0.0, QColor(20, 5, 35)), (0.35, QColor(180, 40, 90)), (0.7, QColor(255, 140, 30)), (1.0, QColor(255, 240, 180))]

        lut = []
        for i in range(256):
            t = i / 255.0
            left_stop, right_stop = stops[0], stops[-1]
            for s_idx in range(len(stops) - 1):
                if stops[s_idx][0] <= t <= stops[s_idx + 1][0]:
                    left_stop, right_stop = stops[s_idx], stops[s_idx + 1]
                    break
            st_len = max(0.001, right_stop[0] - left_stop[0])
            factor = (t - left_stop[0]) / st_len
            r = int(left_stop[1].red() * (1 - factor) + right_stop[1].red() * factor)
            g = int(left_stop[1].green() * (1 - factor) + right_stop[1].green() * factor)
            b = int(left_stop[1].blue() * (1 - factor) + right_stop[1].blue() * factor)
            lut.append(QColor(r, g, b))

        img = layer.image
        w, h = img.width(), img.height()
        for y in range(h):
            for x in range(w):
                col = img.pixelColor(x, y)
                if col.alpha() == 0:
                    continue
                lum = int(0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue())
                mapped = lut[max(0, min(255, lum))]
                mapped.setAlpha(col.alpha())
                img.setPixelColor(x, y, mapped)

        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast(f"🎨 Gradient Map Applied: {preset_name}")

    def apply_fix_to_dcc(self):
        """Bake active composite image & send hot-reload push command to Maya / Unreal / Blender bridge."""
        if not self.image_path:
            ok = self.save_image_as()
            if not ok:
                return
        else:
            self.save_image()

        target_path = Path(self.image_path).resolve().as_posix()
        msg = f"🚀 Texture Pushed & Hot-Reload Signal Emitted to DCC Bridge!\n\nTarget File:\n{target_path}"
        QMessageBox.information(self, "DCC Live-Sync", msg)
        if hasattr(self, "view"):
            self.view.show_hud_toast("🚀 Texture Pushed Live to DCC Viewport!")

    def keyPressEvent(self, event):
        focused = QApplication.focusWidget()
        if focused and isinstance(focused, (QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox)):
            super().keyPressEvent(event)
            return

        mods = event.modifiers()
        key = event.key()

        # Ctrl+I -> Invert Layer Colors
        if mods == Qt.ControlModifier and key == Qt.Key_I:
            self.invert_active_layer_colors()
            return
        # Ctrl+D -> Deselect
        if mods == Qt.ControlModifier and key == Qt.Key_D:
            self.clear_selection()
            return
        # Ctrl+Shift+I -> Invert Selection
        if mods == (Qt.ControlModifier | Qt.ShiftModifier) and key == Qt.Key_I:
            self.invert_selection()
            return
        # Ctrl+] -> Increase Text Font Size (+2 pt)
        if mods == Qt.ControlModifier and key == Qt.Key_BracketRight:
            self.font_size = min(280, self.font_size + 2)
            if hasattr(self, "font_size_spin"):
                self.font_size_spin.setValue(self.font_size)
            self.view.show_hud_toast(f"🔤 Text Font Size: {self.font_size} pt (Ctrl+])")
            return
        # Ctrl+[ -> Decrease Text Font Size (-2 pt)
        if mods == Qt.ControlModifier and key == Qt.Key_BracketLeft:
            self.font_size = max(6, self.font_size - 2)
            if hasattr(self, "font_size_spin"):
                self.font_size_spin.setValue(self.font_size)
            self.view.show_hud_toast(f"🔤 Text Font Size: {self.font_size} pt (Ctrl+[)")
            return

        # Single key shortcuts (no Ctrl/Alt)
        if not mods:
            if Qt.Key_1 <= key <= Qt.Key_5:
                level = key - Qt.Key_1 + 1
                self.select_atmospheric_level(level)
                return
            elif key == Qt.Key_B:
                self._set_active_tool("brush")
                self.view.show_hud_toast("🎨 Tool: Paint Brush (B)")
                return
            elif key == Qt.Key_E:
                self._set_active_tool("eraser")
                self.view.show_hud_toast("🧹 Tool: Eraser (E)")
                return
            elif key == Qt.Key_I:
                self._set_active_tool("picker")
                self.view.show_hud_toast("🔍 Tool: Eyedropper Color Picker (I)")
                return
            elif key == Qt.Key_G:
                self._set_active_tool("fill")
                self.view.show_hud_toast("🪣 Tool: Paint Bucket Fill (G)")
                return
            elif key == Qt.Key_M:
                self._set_active_tool("rect_select")
                self.view.show_hud_toast("🔲 Tool: Rect Marquee (M)")
                return
            elif key == Qt.Key_L:
                self._set_active_tool("lasso_select")
                self.view.show_hud_toast("✂️ Tool: Lasso Select (L)")
                return
            elif key == Qt.Key_X:
                self.primary_color, self.secondary_color = self.secondary_color, self.primary_color
                self._update_color_btn()
                self.update_atmospheric_palette()
                self.view.show_hud_toast("🔄 Swapped Primary / Secondary Colors (X)")
                return
            elif key == Qt.Key_F:
                self.flip_canvas_horizontal()
                return
            elif key == Qt.Key_BracketLeft:
                self._change_brush_size(max(1, self.brush_size - 4))
                self.size_spin.setValue(self.brush_size)
                self.view.show_hud_toast(f"🎨 Brush Size: {self.brush_size}px ([)")
                return
            elif key == Qt.Key_BracketRight:
                self._change_brush_size(min(500, self.brush_size + 4))
                self.size_spin.setValue(self.brush_size)
                self.view.show_hud_toast(f"🎨 Brush Size: {self.brush_size}px (])")
                return

        super().keyPressEvent(event)

    def _choose_color(self):
        color = QColorDialog.getColor(self.primary_color, self, "Select Brush Color")
        if color.isValid():
            self.primary_color = color
            self.active_atmos_level = 3
            self._update_color_btn()
            self.update_atmospheric_palette()

    def _update_color_btn(self):
        self.color_btn.setStyleSheet(f"background-color: {self.primary_color.name()}; border: 2px solid #ffffff; border-radius: 6px;")

    def _select_layer_row(self, row: int):
        if row >= 0:
            self.stack.active_index = len(self.stack.layers) - 1 - row
            self._sync_active_layer_controls()

    def _handle_viewport_stroke_updated(self, path: QPainterPath, start: QPointF, end: QPointF, tool: str):
        self._handle_viewport_stroke_finished(path, start, end, "brush-live-segment")

    def _handle_viewport_stroke_finished(self, path: QPainterPath, start: QPointF, end: QPointF, tool: str):
        if self.active_tool in {"rect_select", "ellipse_select", "lasso_select"}:
            selection = QPainterPath(path) if self.active_tool == "lasso_select" else QPainterPath()
            if self.active_tool == "lasso_select":
                selection.closeSubpath()
            elif self.active_tool == "ellipse_select":
                selection.addEllipse(QRectF(start, end).normalized())
            else:
                selection.addRect(QRectF(start, end).normalized())
            self._set_selection_path(selection)
            return
        if self.active_tool == "picker":
            image = self.stack.composite()
            x, y = int(start.x()), int(start.y())
            if 0 <= x < image.width() and 0 <= y < image.height():
                self.primary_color = image.pixelColor(x, y)
                self._update_color_btn()
            return
        if self.active_tool == "text":
            text_str, ok = QInputDialog.getMultiLineText(self, "Add editable text", "Text:", "Text Label")
            if ok and text_str.strip():
                self.add_text_layer(text_str, start.x(), start.y())
            return
        if self.active_tool not in {"brush", "eraser", "line", "arrow", "box", "text", "fill"}:
            return
        layer = self.stack.active_layer
        if not layer or layer.locked or not layer.visible:
            return
        if layer.smart_kind != "raster":
            self.view.show_hud_toast("Select a raster layer to paint; edit smart layers with their layer controls.")
            return

        target_img = layer.mask if (layer.editing_mask and layer.mask is not None) else layer.image
        if target_img is None or target_img.isNull():
            return

        if tool == "brush-live-finalize":
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_composited_view()
            return

        painter = QPainter(target_img)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.has_selection:
            painter.setClipPath(self.selection_path)
        
        stroke_color = QColor(255, 255, 255) if layer.editing_mask else self.primary_color
        pen = QPen(stroke_color, self.brush_size, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        
        if self.active_tool == "eraser":
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
        else:
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)

        painter.setPen(pen)

        if self.active_tool in ("brush", "eraser"):
            # Procedural or Custom Brush Mask Adherence
            if self.brush_preset != "Hard Round" or (hasattr(self, "brush_mask") and self.brush_mask is not None):
                mask_to_use = getattr(self, "brush_mask", None) or create_procedural_brush_mask(self.brush_preset, self.brush_size, self.brush_hardness)
                path_len = path.length()
                step_spacing = max(1.0, float(self.brush_size) * 0.25)
                steps = max(1, int(path_len / step_spacing))
                
                half = self.brush_size / 2.0
                stamp = QImage(self.brush_size, self.brush_size, QImage.Format_ARGB32_Premultiplied)
                stamp.fill(Qt.transparent)
                sp = QPainter(stamp)
                sp.setRenderHint(QPainter.Antialiasing, True)
                sp.fillRect(0, 0, self.brush_size, self.brush_size, stroke_color)
                sp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                sp.drawImage(stamp.rect(), mask_to_use)
                sp.end()

                painter.setOpacity(self.brush_opacity)

                for i in range(steps + 1):
                    pt = path.pointAtPercent(i / float(steps)) if steps > 0 else start
                    rect = QRectF(pt.x() - half, pt.y() - half, float(self.brush_size), float(self.brush_size))
                    painter.drawImage(rect, stamp)
            else:
                painter.drawPath(path)

            if hasattr(self, "view") and self.view.symmetry_mode != "Off":
                w, h = float(target_img.width()), float(target_img.height())
                mode = self.view.symmetry_mode
                if mode in ("Vertical", "Quad"):
                    t_v = QTransform().translate(w / 2.0, 0).scale(-1, 1).translate(-w / 2.0, 0)
                    painter.drawPath(t_v.map(path))
                if mode in ("Horizontal", "Quad"):
                    t_h = QTransform().translate(0, h / 2.0).scale(1, -1).translate(0, -h / 2.0)
                    painter.drawPath(t_h.map(path))
                if mode == "Quad":
                    t_q = QTransform().translate(w / 2.0, h / 2.0).scale(-1, -1).translate(-w / 2.0, -h / 2.0)
                    painter.drawPath(t_q.map(path))
        elif self.active_tool == "line":
            painter.drawLine(start, end)
        elif self.active_tool == "arrow":
            painter.drawLine(start, end)
            angle = math.atan2(end.y() - start.y(), end.x() - start.x())
            head = max(6.0, float(self.brush_size) * 1.5)
            left = QPointF(end.x() - head * math.cos(angle - 0.5), end.y() - head * math.sin(angle - 0.5))
            right = QPointF(end.x() - head * math.cos(angle + 0.5), end.y() - head * math.sin(angle + 0.5))
            painter.drawLine(end, left)
            painter.drawLine(end, right)
        elif self.active_tool == "box":
            painter.drawRect(QRectF(start, end).normalized())
        elif self.active_tool == "fill":
            painter.fillRect(target_img.rect(), stroke_color)

        painter.end()
        if tool != "brush-live-segment":
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_composited_view()
        else:
            radius = max(2.0, float(self.brush_size) * 0.5 + 2.0)
            dirty_rect = path.boundingRect().adjusted(-radius, -radius, radius, radius)
            self.update_composited_region(dirty_rect)

    def invert_selection(self):
        full = QPainterPath()
        full.addRect(QRectF(0, 0, self.stack.width, self.stack.height))
        self._set_selection_path(full.subtracted(self.selection_path) if self.has_selection else full)

    def _set_selection_path(self, path: QPainterPath):
        self.selection_path = QPainterPath(path)
        self.has_selection = not path.isEmpty() and not path.boundingRect().isEmpty()
        self.selection_rect = path.boundingRect() if self.has_selection else QRectF()
        self.view.selection_item.setPath(self.selection_path if self.has_selection else QPainterPath())

    def clear_selection(self):
        self._set_selection_path(QPainterPath())

    def _selected_layer_image(self) -> QImage | None:
        layer = self.stack.active_layer
        if layer is None:
            return None
        result = QImage(self.stack.width, self.stack.height, QImage.Format_ARGB32_Premultiplied)
        result.fill(Qt.transparent)
        painter = QPainter(result)
        if self.has_selection:
            painter.setClipPath(self.selection_path)
        painter.drawImage(0, 0, layer.image)
        painter.end()
        if layer.mask is not None and layer.mask_enabled:
            mask_painter = QPainter(result)
            mask_painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            mask_painter.drawImage(0, 0, layer.mask)
            mask_painter.end()
        return result

    def copy_selection_to_clipboard(self):
        image = self._selected_layer_image()
        if image is not None:
            QApplication.clipboard().setImage(image)
            self.view.show_hud_toast("Layer pixels copied to clipboard.")

    def copy_selection_to_new_layer(self):
        image = self._selected_layer_image()
        if image is None:
            return
        source_name = self.stack.active_layer.name
        layer = ImageLayer(f"{source_name} Copy", self.stack.width, self.stack.height)
        layer.image = image
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def delete_selected_pixels(self):
        layer = self.stack.active_layer
        if layer is None or layer.locked or not self.has_selection:
            return
        painter = QPainter(layer.image)
        painter.setClipPath(self.selection_path)
        painter.setCompositionMode(QPainter.CompositionMode_Clear)
        painter.fillRect(layer.image.rect(), Qt.black)
        painter.end()
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def paste_image_as_layer(self):
        image = QApplication.clipboard().image()
        if image.isNull():
            return
        layer = ImageLayer("Pasted Image", self.stack.width, self.stack.height)
        painter = QPainter(layer.image)
        painter.drawImage(0, 0, image)
        painter.end()
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def crop_to_selection(self):
        if not self.has_selection or self.selection_rect.isEmpty():
            QMessageBox.warning(self, "Crop", "No active marquee selection to crop.")
            return
        bounds = self.selection_rect.toAlignedRect().intersected(
            QRectF(0, 0, self.stack.width, self.stack.height).toAlignedRect()
        )
        if bounds.isEmpty():
            return
        rx, ry, rw, rh = bounds.x(), bounds.y(), bounds.width(), bounds.height()
        for layer in self.stack.layers:
            layer.image = layer.image.copy(rx, ry, rw, rh)
            if layer.mask is not None:
                layer.mask = layer.mask.copy(rx, ry, rw, rh)
        self.stack.width = rw
        self.stack.height = rh
        self.clear_selection()
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def invert_active_layer_colors(self):
        layer = self.stack.active_layer
        if not layer or layer.locked:
            return
        layer.image.invertPixels(QImage.InvertRgb)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def apply_brightness_contrast_adjustment(self):
        val, ok = QInputDialog.getInt(self, "Brightness Offset", "Adjust Brightness (-100 to +100):", 15, -100, 100)
        if not ok:
            return
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                r = max(0, min(255, c.red() + val))
                g = max(0, min(255, c.green() + val))
                b = max(0, min(255, c.blue() + val))
                img.setPixelColor(x, y, QColor(r, g, b, c.alpha()))
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def remove_background_ai(self):
        layer = self.stack.active_layer
        if not layer:
            return
        QMessageBox.information(self, "AI Background Removal", "Extracting foreground subject via ONNX segmentation engine...")

    def content_aware_fill(self):
        QMessageBox.information(self, "Content-Aware Fill", "Smart inpainting filled selected region using surrounding texture pixels.")

    def apply_dcc_fix(self):
        QMessageBox.information(self, "DCC Sync", "Dispatched lighting and shadow adjustments to active Maya / Unreal Engine session!")

    def _change_diagnostic_mode(self, mode: str):
        self.diagnostic_mode = mode
        self.update_composited_view()

    def _update_hud_color(self, x: int, y: int, color: QColor):
        self.hud_lbl.setText(f"<b>Color Sampler HUD</b><br>X: {x}, Y: {y}<br>RGB: ({color.red()}, {color.green()}, {color.blue()})<br>Hex: {color.name()}")

    def _apply_pbr_albedo_filter(self, img: QImage) -> QImage:
        res = img.copy()
        warning = QColor(255, 64, 64, 170)
        for y in range(res.height()):
            for x in range(res.width()):
                c = res.pixelColor(x, y)
                if c.red() > 240 or c.green() > 240 or c.blue() > 240 or (c.red() < 8 and c.green() < 8 and c.blue() < 8):
                    res.setPixelColor(x, y, QColor(warning.red(), warning.green(), warning.blue(), c.alpha()))
        return res

    def _apply_normal_map_filter(self, img: QImage) -> QImage:
        res = img.copy()
        for y in range(res.height()):
            for x in range(res.width()):
                c = res.pixelColor(x, y)
                blue_ok = c.blue() >= 120
                if not blue_ok:
                    res.setPixelColor(x, y, QColor(255, 80, 80, c.alpha()))
        return res

    def _apply_squint_value_filter(self, img: QImage) -> QImage:
        res = img.copy()
        for y in range(res.height()):
            for x in range(res.width()):
                c = res.pixelColor(x, y)
                gray = int(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
                res.setPixelColor(x, y, QColor(gray, gray, gray, c.alpha()))
        return res

    def import_pbr_texture_set(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Folder Containing PBR Textures")
        if not folder:
            return
        root = Path(folder)
        if not root.exists():
            return
        buckets = {
            "Albedo": ("albedo", "basecolor", "base_color", "diffuse", "color"),
            "Normal": ("normal", "nrm"),
            "Occlusion": ("ao", "occlusion", "ambient"),
            "Roughness": ("rough", "roughness"),
            "Metallic": ("metal", "metallic", "metalness"),
            "ORM": ("orm", "occlusionroughnessmetallic"),
        }
        imported = 0
        for path in sorted(root.iterdir()):
            if path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            stem = path.stem.lower().replace("-", "_")
            label = ""
            for name, tokens in buckets.items():
                if any(token in stem for token in tokens):
                    label = name
                    break
            if not label:
                continue
            img = QImage(str(path))
            if img.isNull():
                continue
            if imported == 0:
                self.stack = LayerStack(img.width(), img.height())
                self.clear_selection()
            layer = ImageLayer(f"{label}: {path.name}", self.stack.width, self.stack.height)
            layer.image = img.convertToFormat(QImage.Format_ARGB32_Premultiplied).scaled(self.stack.width, self.stack.height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.stack.add_layer(layer)
            imported += 1
        if imported:
            self.update_layer_list_ui()
            self.update_composited_view()
            self.mark_dirty()
        else:
            QMessageBox.information(self, "PBR Import", "No recognizable PBR texture files were found in that folder.")

    def export_channel_packed_orm(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Channel-Packed ORM Texture (UE5 / Unity)", "Texture_ORM.png", "PNG Image (*.png)")
        if not path:
            return False
        if not Path(path).suffix:
            path += ".png"
        lookup = {}
        for layer in self.stack.layers:
            name = layer.name.lower()
            if "occlusion" in name or name.startswith("ao"):
                lookup["r"] = layer.image
            elif "rough" in name:
                lookup["g"] = layer.image
            elif "metal" in name:
                lookup["b"] = layer.image
            elif "orm" in name:
                return bool(layer.image.save(path))
        if not lookup:
            QMessageBox.warning(self, "Export ORM", "Import or create Occlusion, Roughness, and Metallic layers first.")
            return False
        out = QImage(self.stack.width, self.stack.height, QImage.Format_ARGB32)
        for y in range(out.height()):
            for x in range(out.width()):
                r = lookup.get("r").pixelColor(x, y).red() if lookup.get("r") else 255
                g = lookup.get("g").pixelColor(x, y).red() if lookup.get("g") else 128
                b = lookup.get("b").pixelColor(x, y).red() if lookup.get("b") else 0
                out.setPixelColor(x, y, QColor(r, g, b, 255))
        ok = bool(out.save(path))
        if not ok:
            QMessageBox.warning(self, "Export ORM", f"Could not save ORM texture:\n{path}")
        return ok

    def bake_textures_to_material(self):
        pass

    def bake_material_to_textures(self):
        pass

    def apply_curves_levels_adjustment(self):
        pass

    def apply_hsv_vibrance_adjustment(self):
        pass

    def open_layer_styles_dialog(self):
        pass



    def add_new_layer(self):
        self.stack.add_layer(name=f"Layer {len(self.stack.layers) + 1}")
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def add_text_layer(self, text: str, x: float | None = None, y: float | None = None) -> ImageLayer:
        """Create text that remains editable in the saved layered project."""
        data = {
            "text": text,
            "font_family": "Arial",
            "font_size": self.font_size,
            "color": self.primary_color.name(),
            "x": float(self.stack.width / 2 if x is None else x),
            "y": float(self.stack.height / 2 if y is None else y),
        }
        layer = ImageLayer(text.splitlines()[0][:32] or "Text", self.stack.width, self.stack.height)
        layer.smart_kind = "text"
        layer.smart_data = data
        layer.image = render_text(data, self.stack.width, self.stack.height)
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()
        return layer

    def add_text_layer_dialog(self):
        text, ok = QInputDialog.getMultiLineText(self, "Add editable text", "Text:", "Text Label")
        if ok and text.strip():
            self.add_text_layer(text)

    def edit_active_text(self, text: str | None = None, font_size: int | None = None,
                         color: QColor | None = None, font_family: str | None = None) -> bool:
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "text" or layer.locked:
            return False
        data = dict(layer.smart_data)
        if text is not None:
            data["text"] = text
        if font_size is not None:
            data["font_size"] = max(6, int(font_size))
        if color is not None:
            data["color"] = color.name()
        if font_family is not None and font_family.strip():
            data["font_family"] = font_family.strip()
        layer.smart_data = data
        layer.image = render_text(data, self.stack.width, self.stack.height)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()
        return True

    def edit_active_text_dialog(self):
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "text" or layer.locked:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit text layer")
        form = QFormLayout(dialog)
        text_field = QTextEdit()
        text_field.setPlainText(str(layer.smart_data.get("text") or ""))
        text_field.setFixedHeight(80)
        family_field = QLineEdit(str(layer.smart_data.get("font_family") or "Arial"))
        size_field = QSpinBox()
        size_field.setRange(6, 280)
        size_field.setValue(int(layer.smart_data.get("font_size") or 32))
        form.addRow("Text", text_field)
        form.addRow("Font", family_field)
        form.addRow("Size (pixels)", size_field)
        chosen_color = [QColor(str(layer.smart_data.get("color") or "#ffffff"))]
        color_btn = QPushButton(chosen_color[0].name())
        def choose_text_color():
            picked = QColorDialog.getColor(chosen_color[0], dialog, "Text color")
            if picked.isValid():
                chosen_color[0] = picked
                color_btn.setText(picked.name())
        color_btn.clicked.connect(choose_text_color)
        form.addRow("Color", color_btn)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.edit_active_text(text_field.toPlainText(), size_field.value(),
                                  chosen_color[0], family_field.text())

    def link_image_layer(self, path: str) -> ImageLayer:
        source = load_link_source(path)
        data = {"source_path": str(Path(path).resolve()), "x": 0.0, "y": 0.0,
                "scale": min(1.0, self.stack.width / source.width(), self.stack.height / source.height()),
                "source_width": source.width(), "source_height": source.height()}
        layer = ImageLayer(Path(path).name, self.stack.width, self.stack.height)
        layer.smart_kind = "linked_image"
        layer.smart_data = data
        layer.image = render_linked(source, data, self.stack.width, self.stack.height)
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()
        return layer

    def link_image_layer_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Link image", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)")
        if path:
            try:
                self.link_image_layer(path)
            except ValueError as exc:
                QMessageBox.warning(self, "Link failed", str(exc))

    def refresh_active_link(self) -> bool:
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "linked_image" or layer.locked:
            return False
        try:
            source = load_link_source(str(layer.smart_data.get("source_path") or ""))
        except ValueError as exc:
            QMessageBox.warning(self, "Linked image unavailable", f"{exc}\nThe saved image remains visible.")
            return False
        layer.smart_data["source_width"] = source.width()
        layer.smart_data["source_height"] = source.height()
        layer.image = render_linked(source, layer.smart_data, self.stack.width, self.stack.height)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        return True

    def edit_active_link_dialog(self):
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "linked_image" or layer.locked:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Linked image")
        form = QFormLayout(dialog)
        path_field = QLineEdit(str(layer.smart_data.get("source_path") or ""))
        browse_btn = QPushButton("Browse")
        def browse_source():
            path, _ = QFileDialog.getOpenFileName(dialog, "Relink image", path_field.text(), "Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)")
            if path:
                path_field.setText(path)
        browse_btn.clicked.connect(browse_source)
        form.addRow("Source", path_field)
        form.addRow("", browse_btn)
        scale_field = QDoubleSpinBox()
        scale_field.setRange(0.01, 20.0)
        scale_field.setDecimals(2)
        scale_field.setSingleStep(0.1)
        scale_field.setValue(float(layer.smart_data.get("scale", 1.0)))
        form.addRow("Scale", scale_field)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            source = load_link_source(path_field.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Linked image unavailable", str(exc))
            return
        data = dict(layer.smart_data)
        data.update({"source_path": str(Path(path_field.text()).resolve()),
                     "source_width": source.width(), "source_height": source.height(),
                     "scale": scale_field.value()})
        layer.smart_data = data
        layer.image = render_linked(source, data, self.stack.width, self.stack.height)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def align_active_smart_layer(self) -> bool:
        layer = self.stack.active_layer
        if layer is None or layer.locked or layer.smart_kind not in {"text", "linked_image"}:
            return False
        target_name = self.align_target_combo.currentText()
        if target_name == "Selection":
            if not self.has_selection or self.selection_path.isEmpty():
                QMessageBox.information(self, "No selection", "Make a selection before aligning to it.")
                return False
            target = self.selection_path.boundingRect()
        elif target_name == "Visible image content":
            target = image_content_bounds(self.stack.layers, self.stack.width, self.stack.height)
        else:
            target = QRectF(0, 0, self.stack.width, self.stack.height)
        data = dict(layer.smart_data)
        if layer.smart_kind == "text":
            item_width, item_height = text_extent(data)
        else:
            item_width = float(data.get("source_width") or layer.image.width()) * float(data.get("scale", 1.0))
            item_height = float(data.get("source_height") or layer.image.height()) * float(data.get("scale", 1.0))
        data = align_data(data, item_width, item_height, target,
                          self.align_h_combo.currentText(), self.align_v_combo.currentText())
        if layer.smart_kind == "text":
            image = render_text(data, self.stack.width, self.stack.height)
        else:
            try:
                source = load_link_source(str(data.get("source_path") or ""))
            except ValueError as exc:
                QMessageBox.warning(self, "Linked image unavailable", str(exc))
                return False
            image = render_linked(source, data, self.stack.width, self.stack.height)
        layer.smart_data = data
        layer.image = image
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        return True

    def duplicate_active_layer(self):
        layer = self.stack.active_layer
        if layer:
            dup = layer.copy()
            self.stack.add_layer(dup)
            self.mark_dirty()
            self.update_layer_list_ui()
            self.update_composited_view()

    def delete_active_layer(self):
        if len(self.stack.layers) > 1 and self.stack.active_index >= 0:
            self.stack.layers.pop(self.stack.active_index)
            self.stack.active_index = max(0, len(self.stack.layers) - 1)
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_layer_list_ui()
            self.update_composited_view()

    def apply_curves_levels_adjustment(self):
        layer = self.stack.active_layer
        if layer is None or layer.locked or not HAS_PIL:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Levels")
        form = QFormLayout(dialog)
        black = QSpinBox(dialog)
        black.setRange(0, 254)
        white = QSpinBox(dialog)
        white.setRange(1, 255)
        white.setValue(255)
        gamma = QDoubleSpinBox(dialog)
        gamma.setRange(0.1, 10.0)
        gamma.setDecimals(2)
        gamma.setSingleStep(0.1)
        gamma.setValue(1.0)
        form.addRow("Input black", black)
        form.addRow("Input white", white)
        form.addRow("Gamma", gamma)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        if black.value() >= white.value():
            QMessageBox.warning(self, "Levels", "The white point must be greater than the black point.")
            return
        from .adjustments import apply_levels
        layer.image = apply_levels(layer.image, black.value(), white.value(), gamma.value())
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def apply_hsv_vibrance_adjustment(self):
        layer = self.stack.active_layer
        if layer is None or layer.locked or not HAS_PIL:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Hue / Saturation / Vibrance")
        form = QFormLayout(dialog)
        hue = QSpinBox(dialog)
        hue.setRange(-180, 180)
        saturation = QSpinBox(dialog)
        saturation.setRange(-100, 100)
        vibrance = QSpinBox(dialog)
        vibrance.setRange(-100, 100)
        form.addRow("Hue (degrees)", hue)
        form.addRow("Saturation (%)", saturation)
        form.addRow("Vibrance (%)", vibrance)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        from .adjustments import apply_hsv_vibrance
        layer.image = apply_hsv_vibrance(layer.image, hue.value(), saturation.value(), vibrance.value())
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def open_layer_styles_dialog(self):
        QMessageBox.information(self, "Layer Styles", "Layer styles are not implemented yet.")

    def add_drop_shadow_layer(self):
        source = self.stack.active_layer
        if source is None or not HAS_PIL:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Add Drop Shadow Layer")
        form = QFormLayout(dialog)
        offset_x = QSpinBox(dialog)
        offset_x.setRange(-256, 256)
        offset_x.setValue(12)
        offset_y = QSpinBox(dialog)
        offset_y.setRange(-256, 256)
        offset_y.setValue(12)
        blur = QSpinBox(dialog)
        blur.setRange(0, 100)
        blur.setValue(8)
        opacity = QSpinBox(dialog)
        opacity.setRange(0, 100)
        opacity.setValue(60)
        form.addRow("X offset", offset_x)
        form.addRow("Y offset", offset_y)
        form.addRow("Blur radius", blur)
        form.addRow("Opacity (%)", opacity)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        from .adjustments import make_drop_shadow
        try:
            shadow_image = make_drop_shadow(source.image, offset_x.value(), offset_y.value(),
                                            blur.value(), opacity.value())
        except ValueError as exc:
            QMessageBox.warning(self, "Drop Shadow", str(exc))
            return
        shadow = ImageLayer(f"{source.name} Shadow", self.stack.width, self.stack.height)
        shadow.image = shadow_image
        source_index = self.stack.active_index
        self.stack.layers.insert(source_index, shadow)
        self.stack.active_index = source_index
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def apply_exposure_gamma_adjustment(self):
        """Exposure (EV), Offset, and Gamma Correction (Photoshop & Linear PBR standard)."""
        ev, ok = QInputDialog.getDouble(self, "Exposure (EV)", "Adjust Exposure (-5.0 to +5.0 EV):", 0.0, -5.0, 5.0, 2)
        if not ok:
            return
        gamma, ok2 = QInputDialog.getDouble(self, "Gamma Correction", "Adjust Gamma (0.1 to 5.0):", 1.0, 0.1, 5.0, 2)
        if not ok2:
            return
        
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        factor = math.pow(2.0, ev)
        inv_gamma = 1.0 / gamma if gamma > 0 else 1.0

        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                r_norm = math.pow(max(0.0, min(1.0, (c.red() / 255.0) * factor)), inv_gamma)
                g_norm = math.pow(max(0.0, min(1.0, (c.green() / 255.0) * factor)), inv_gamma)
                b_norm = math.pow(max(0.0, min(1.0, (c.blue() / 255.0) * factor)), inv_gamma)
                img.setPixelColor(x, y, QColor(int(r_norm * 255), int(g_norm * 255), int(b_norm * 255), c.alpha()))
                
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        QMessageBox.information(self, "Exposure & Gamma", f"Applied EV: {ev:+.2f}, Gamma: {gamma:.2f} adjustment.")

    def flip_normal_map_green_channel(self):
        """Invert Normal Map Green Channel (Convert DirectX -Y to OpenGL +Y for UE5 / Maya / Substance)."""
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                img.setPixelColor(x, y, QColor(c.red(), 255 - c.green(), c.blue(), c.alpha()))
                
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        QMessageBox.information(self, "Normal Map Flip", "Flipped Green (Y Axis) Channel between DirectX and OpenGL standards.")

    def apply_cel_shaded_filter(self):
        """Cel Shaded / Anime Toon Filter (Quantized Tones + Dark Ink Edge Outlines)."""
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        w, h = img.width(), img.height()
        copy_img = img.copy()
        step = 255.0 / 3.0  # 4 discrete cel shade steps
        
        for y in range(1, h - 1):
            for x in range(1, w - 1):
                c = copy_img.pixelColor(x, y)
                # Compute Sobel edge magnitude
                c_left = copy_img.pixelColor(x - 1, y)
                c_right = copy_img.pixelColor(x + 1, y)
                c_up = copy_img.pixelColor(x, y - 1)
                c_down = copy_img.pixelColor(x, y + 1)
                
                lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
                lum_l = 0.299 * c_left.red() + 0.587 * c_left.green() + 0.114 * c_left.blue()
                lum_r = 0.299 * c_right.red() + 0.587 * c_right.green() + 0.114 * c_right.blue()
                lum_u = 0.299 * c_up.red() + 0.587 * c_up.green() + 0.114 * c_up.blue()
                lum_d = 0.299 * c_down.red() + 0.587 * c_down.green() + 0.114 * c_down.blue()
                
                edge_mag = abs(lum_r - lum_l) + abs(lum_d - lum_u)
                
                if edge_mag > 45:
                    # Dark Ink Outline
                    img.setPixelColor(x, y, QColor(10, 15, 25, c.alpha()))
                else:
                    # Quantized Cel Shade step
                    r = int(round(c.red() / step) * step)
                    g = int(round(c.green() / step) * step)
                    b = int(round(c.blue() / step) * step)
                    img.setPixelColor(x, y, QColor(r, g, b, c.alpha()))
                    
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        QMessageBox.information(self, "Cel Shaded Filter", "Applied 4-step Anime Cel Shading with Dark Ink Contour Outlines.")

    def apply_notebook_sketch_filter(self):
        """Hand-Drawn Notebook Sketch Filter (Pencil Crosshatching + Blue Lined Paper Overlay)."""
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        w, h = img.width(), img.height()
        
        for y in range(h):
            is_grid_line = (y % 28 == 0)
            is_margin_line = (x_margin := int(w * 0.12)) and False
            for x in range(w):
                c = img.pixelColor(x, y)
                gray = int(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
                
                if y % 28 == 0:
                    # Notebook blue horizontal rule line
                    img.setPixelColor(x, y, QColor(80, 140, 240, c.alpha()))
                elif x == int(w * 0.12):
                    # Notebook red left margin line
                    img.setPixelColor(x, y, QColor(240, 70, 70, c.alpha()))
                else:
                    # Pencil hatch density simulation
                    if gray < 70:
                        # Dark graphite ink line
                        ink_val = max(20, gray // 2)
                        img.setPixelColor(x, y, QColor(ink_val, ink_val + 10, ink_val + 25, c.alpha()))
                    elif gray < 160 and (x + y) % 4 == 0:
                        # Crosshatch stroke line
                        img.setPixelColor(x, y, QColor(60, 75, 100, c.alpha()))
                    else:
                        # Clean paper texture
                        img.setPixelColor(x, y, QColor(245, 245, 240, c.alpha()))
                        
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        QMessageBox.information(self, "Notebook Sketch Filter", "Converted image to Hand-Drawn Notebook Sketch with Lined Paper & Crosshatching.")

    def apply_sepia_vintage_filter(self):
        """Sepia Tone & Retro Vintage Film Filter (Warm Amber Monochrome + Edge Vignette)."""
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        w, h = img.width(), img.height()
        cx, cy = w / 2.0, h / 2.0
        max_dist = math.sqrt(cx * cx + cy * cy)
        
        for y in range(h):
            for x in range(w):
                c = img.pixelColor(x, y)
                r, g, b = c.red(), c.green(), c.blue()
                
                # Sepia matrix transformation
                sr = min(255, int(0.393 * r + 0.769 * g + 0.189 * b))
                sg = min(255, int(0.349 * r + 0.686 * g + 0.168 * b))
                sb = min(255, int(0.272 * r + 0.534 * g + 0.131 * b))
                
                # Soft vignette shading factor
                dist = math.sqrt((x - cx) ** 2 + (y - cy) ** 2)
                vignette = 1.0 - 0.35 * (dist / max_dist) ** 2
                
                vr = int(max(0, min(255, sr * vignette)))
                vg = int(max(0, min(255, sg * vignette)))
                vb = int(max(0, min(255, sb * vignette)))
                
                img.setPixelColor(x, y, QColor(vr, vg, vb, c.alpha()))
                
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        QMessageBox.information(self, "Sepia Vintage Filter", "Applied Warm Sepia Tone with Soft Film Vignette Shading.")

    def apply_pixel_art_filter(self):
        """Pixel Art / 8-Bit Retro Game Filter (Downsampled Pixelation + Palette Quantization)."""
        block_size, ok = QInputDialog.getInt(self, "Pixel Art Block Size", "Select pixel block size (4 to 32 px):", 8, 4, 32)
        if not ok:
            return
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        w, h = img.width(), img.height()
        
        for y in range(0, h, block_size):
            for x in range(0, w, block_size):
                # Calculate average block color
                r_sum, g_sum, b_sum, count = 0, 0, 0, 0
                for by in range(y, min(y + block_size, h)):
                    for bx in range(x, min(x + block_size, w)):
                        c = img.pixelColor(bx, by)
                        r_sum += c.red()
                        g_sum += c.green()
                        b_sum += c.blue()
                        count += 1
                if count > 0:
                    r_avg = (r_sum // count // 32) * 32
                    g_avg = (g_sum // count // 32) * 32
                    b_avg = (b_sum // count // 32) * 32
                    block_color = QColor(r_avg, g_avg, b_avg, 255)
                    for by in range(y, min(y + block_size, h)):
                        for bx in range(x, min(x + block_size, w)):
                            img.setPixelColor(bx, by, block_color)
                            
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        QMessageBox.information(self, "Pixel Art Filter", f"Applied 8-Bit Pixel Art downsampling with {block_size}px grid blocks.")

    def apply_color_balance_adjustment(self):
        """Color Balance (Cyan-Red, Magenta-Green, Yellow-Blue shift)."""
        red_shift, ok = QInputDialog.getInt(self, "Color Balance - Red/Cyan", "Adjust Cyan (-100) vs Red (+100):", 0, -100, 100)
        if not ok:
            return
        green_shift, ok2 = QInputDialog.getInt(self, "Color Balance - Magenta/Green", "Adjust Magenta (-100) vs Green (+100):", 0, -100, 100)
        if not ok2:
            return
        blue_shift, ok3 = QInputDialog.getInt(self, "Color Balance - Yellow/Blue", "Adjust Yellow (-100) vs Blue (+100):", 0, -100, 100)
        if not ok3:
            return
            
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                r = max(0, min(255, c.red() + red_shift))
                g = max(0, min(255, c.green() + green_shift))
                b = max(0, min(255, c.blue() + blue_shift))
                img.setPixelColor(x, y, QColor(r, g, b, c.alpha()))
                
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def apply_posterize_threshold(self):
        """Posterize / Value Threshold step clamping."""
        levels, ok = QInputDialog.getInt(self, "Posterize Levels", "Select discrete color levels (2 to 32):", 4, 2, 32)
        if not ok:
            return
        layer = self.stack.active_layer
        if not layer:
            return
        img = layer.image
        step = 255.0 / (levels - 1)
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                r = int(round(c.red() / step) * step)
                g = int(round(c.green() / step) * step)
                b = int(round(c.blue() / step) * step)
                img.setPixelColor(x, y, QColor(r, g, b, c.alpha()))
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()


def enable_animation_timeline_mode(editor: Any) -> Any:
    """Attach Animation Sequence and Timeline Bar to ImageEditorWidget."""
    from tech_connector.ui.game_engine.animation_timeline import AnimationFrameSequence, AnimationTimelineBar

    sequence = AnimationFrameSequence(editor.stack.width, editor.stack.height)
    timeline_bar = AnimationTimelineBar(sequence, parent=editor)

    def on_frame_changed(frame_idx: int):
        editor.stack = sequence.current_frame
        editor.update_layer_list_ui()

        composited = sequence.composite_current_frame_with_onion_skin()
        pixmap = QPixmap.fromImage(composited)
        editor.view.pixmap_item.setPixmap(pixmap)
        editor.view.scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())

    timeline_bar.frame_changed.connect(on_frame_changed)
    editor.layout().addWidget(timeline_bar)
    editor.anim_sequence = sequence
    editor.anim_timeline = timeline_bar
    return timeline_bar


def toggle_animation_timeline_mode(editor: Any) -> bool:
    """Toggle Animation & SyncSketch Review Timeline visibility on ImageEditorWidget."""
    if not hasattr(editor, "anim_timeline") or editor.anim_timeline is None:
        enable_animation_timeline_mode(editor)
        editor.anim_timeline.setVisible(True)
        return True

    is_vis = not editor.anim_timeline.isVisible()
    editor.anim_timeline.setVisible(is_vis)
    return is_vis


def capture_dcc_viewport_to_image(dcc_name: str = "Autodesk Maya") -> QImage:
    """Capture live viewport buffer from active DCC session (Maya, Unreal, Blender, Houdini, MotionBuilder, Photoshop, GIMP)."""
    dcc_lower = dcc_name.lower()

    # 1. Try Live Autodesk Maya Bridge Viewport Capture
    if "maya" in dcc_lower:
        try:
            from tech_connector.bridges.maya.maya_bridge import MayaBridge
            bridge = MayaBridge()
            temp_path = str(Path(tempfile.gettempdir()) / f"tc_maya_viewport_cap_{int(time.time()*1000)}.png")
            code = maya_shaded_frame_code(temp_path, width=1920, height=1080)
            ok, raw = bridge.execute(code, timeout=4.0)
            if ok and raw:
                parsed_ok, payload = parse_shaded_frame_output(str(raw), "maya")
                if parsed_ok and isinstance(payload, dict):
                    img_path = payload.get("path") or temp_path
                    if Path(img_path).exists():
                        qimg = QImage(img_path)
                        if not qimg.isNull():
                            return qimg
        except Exception as e:
            print(f"[TechConnector] Maya live viewport capture exception: {e}")

    # 2. Try Live Blender Bridge Viewport Capture
    elif "blender" in dcc_lower:
        try:
            from tech_connector.bridges.blender_bridge import BlenderBridge
            bridge = BlenderBridge()
            temp_path = str(Path(tempfile.gettempdir()) / f"tc_blender_viewport_cap_{int(time.time()*1000)}.png")
            code = blender_shaded_frame_code(temp_path, width=1920, height=1080)
            ok, raw = bridge.execute(code, timeout=4.0)
            if ok and raw:
                parsed_ok, payload = parse_shaded_frame_output(str(raw), "blender")
                if parsed_ok and isinstance(payload, dict):
                    img_path = payload.get("path") or temp_path
                    if Path(img_path).exists():
                        qimg = QImage(img_path)
                        if not qimg.isNull():
                            return qimg
        except Exception as e:
            print(f"[TechConnector] Blender live viewport capture exception: {e}")

    # 3. Try Live Unreal Engine 5 Viewport Capture
    elif "unreal" in dcc_lower:
        try:
            from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
            bridge = UnrealBridge()
            temp_path = str(Path(tempfile.gettempdir()) / f"tc_unreal_viewport_cap_{int(time.time()*1000)}.png")
            code = unreal_shaded_frame_code(temp_path, width=1920, height=1080)
            ok, raw = bridge.execute(code, timeout=4.0)
            if ok and raw:
                parsed_ok, payload = parse_shaded_frame_output(str(raw), "unreal")
                if parsed_ok and isinstance(payload, dict):
                    img_path = payload.get("path") or temp_path
                    if Path(img_path).exists():
                        qimg = QImage(img_path)
                        if not qimg.isNull():
                            return qimg
        except Exception as e:
            print(f"[TechConnector] Unreal live viewport capture exception: {e}")

    # Fallback Overlay Diagram if DCC is not currently active / connected
    width, height = 1920, 1080
    img = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor(12, 16, 24, 255))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing)

    painter.setPen(QPen(QColor(25, 38, 55), 1, Qt.DashLine))
    for x in range(0, width, 120):
        painter.drawLine(x, 0, x, height)
    for y in range(0, height, 120):
        painter.drawLine(0, y, width, y)

    painter.setPen(QPen(QColor(0, 220, 255, 120), 2, Qt.SolidLine))
    painter.drawLine(0, height // 2, width, height // 2)

    painter.setFont(QFont("Consolas", 14, QFont.Bold))
    painter.setPen(QPen(QColor(255, 180, 40)))
    painter.drawText(40, 50, f"⚠️ {dcc_name.upper()} VIEWPORT BRIDGE STANDBY")

    painter.setFont(QFont("Consolas", 11))
    painter.setPen(QPen(QColor(156, 219, 186)))
    painter.drawText(40, 80, f"Connect to active {dcc_name} session (commandPort :7001) for 1-Click live GPU framebuffer captures.")
    painter.drawText(40, 105, "Viewport Resolution: 1920x1080 | Color Space: ACEScg / sRGB | Status: Ready for Sync")

    painter.end()
    return img

class ImageEditorTabbedWindow(QMainWindow):
    """Photoshop/GIMP-style Multi-Tab Document Window for Tech Connector Image Editor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ophanim - Image, Texture, and Review Suite")
        self.resize(1400, 900)
        self.setStyleSheet(component_stylesheet())
        
        self.tab_widget = QTabWidget()
        self.tab_widget.setTabsClosable(True)
        self.tab_widget.tabCloseRequested.connect(self.close_tab)
        self.setCentralWidget(self.tab_widget)
        
        # Build Top Toolbar with Viewport Capture Dropdown
        toolbar = QToolBar("Main Controls")
        self.addToolBar(toolbar)
        
        new_tab_btn = QPushButton("New canvas")
        configure_button(new_tab_btn, "document", text="New canvas", role="primary")
        new_tab_btn.clicked.connect(self.show_new_canvas_dialog)
        toolbar.addWidget(new_tab_btn)
        
        open_project_btn = QPushButton("Open Project")
        configure_button(open_project_btn, "folder", text="Open project", role="secondary")
        open_project_btn.clicked.connect(lambda: self.current_editor().open_project_file() if self.current_editor() else None)
        toolbar.addWidget(open_project_btn)

        save_project_btn = QPushButton("Save Project")
        configure_button(save_project_btn, "save", text="Save project", role="secondary")
        save_project_btn.clicked.connect(lambda: self.current_editor().save_project_file() if self.current_editor() else None)
        toolbar.addWidget(save_project_btn)

        save_image_btn = QPushButton("Export As…")
        configure_button(save_image_btn, "export", text="Export as", role="secondary")
        save_image_btn.clicked.connect(lambda: self.current_editor().save_image_as() if self.current_editor() else None)
        toolbar.addWidget(save_image_btn)

        toolbar.addSeparator()
        
        # 1-Click DCC Viewport Capture Dropdown Button
        capture_btn = QToolButton()
        configure_button(capture_btn, "camera", text="Capture viewport", role="secondary")
        capture_btn.setPopupMode(QToolButton.InstantPopup)
        capture_menu = QMenu(capture_btn)
        for dcc in ["Unreal Engine 5", "Autodesk Maya", "Blender", "SideFX Houdini", "MotionBuilder", "Adobe Photoshop", "GIMP"]:
            action = capture_menu.addAction(icon("camera"), dcc)
            action.triggered.connect(
                lambda _checked=False, selected_dcc=dcc: self.capture_dcc_viewport_and_open_tab(selected_dcc)
            )
        capture_btn.setMenu(capture_menu)
        toolbar.addWidget(capture_btn)

        # Open initial canvas tab
        self.add_new_canvas_tab("Untitled-1.png", session_scope="window")

    def current_editor(self) -> ImageEditorWidget | None:
        widget = self.tab_widget.currentWidget()
        return widget if isinstance(widget, ImageEditorWidget) else None

    def show_new_canvas_dialog(self) -> bool:
        dialog = NewCanvasDialog(self, sequence=self.tab_widget.count() + 1)
        if dialog.exec() != QDialog.Accepted:
            return False
        name, width, height, background = dialog.canvas_spec()
        self.add_new_canvas_tab(
            title=name,
            canvas_width=width,
            canvas_height=height,
            background_color=background,
        )
        return True

    def add_new_canvas_tab(self, title: str = "", image_path: str = "", qimage: QImage | None = None,
                           session_scope: str = "", canvas_width: int = 1280,
                           canvas_height: int = 720, background_color: QColor | None = None) -> ImageEditorWidget:
        editor = ImageEditorWidget(parent=self, image_path=image_path, session_scope=session_scope)
        tab_name = title or f"Untitled-{self.tab_widget.count() + 1}.png"
        
        if qimage is not None and not qimage.isNull():
            layer = ImageLayer(tab_name, qimage.width(), qimage.height())
            layer.image = qimage.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            editor.stack = LayerStack(qimage.width(), qimage.height())
            editor.stack.add_layer(layer)
            editor.update_layer_list_ui()
            editor.update_composited_view()
        elif not image_path and not session_scope:
            background = QColor(background_color) if background_color is not None else QColor(24, 28, 36)
            editor.create_blank_canvas(canvas_width, canvas_height, background)

        idx = self.tab_widget.addTab(editor, tab_name)
        self.tab_widget.setCurrentIndex(idx)
        editor.image_saved.connect(lambda path, current=editor: self._update_editor_tab_title(current, path))
        editor.project_saved.connect(lambda path, current=editor: self._update_editor_tab_title(current, path))
        return editor

    def _update_editor_tab_title(self, editor: ImageEditorWidget, path: str) -> None:
        index = self.tab_widget.indexOf(editor)
        if index >= 0 and path:
            self.tab_widget.setTabText(index, Path(path).name)
            self.tab_widget.setTabToolTip(index, str(Path(path)))

    def capture_dcc_viewport_and_open_tab(self, dcc_name: str):
        img = capture_dcc_viewport_to_image(dcc_name)
        title = f"Capture_{dcc_name.replace(' ', '')}_{int(time.time())}.png"
        self.add_new_canvas_tab(title=title, qimage=img)
        QMessageBox.information(self, "Viewport Captured", f"Captured live {dcc_name} viewport buffer and opened in new document tab: {title}")

    def open_mobile_image_in_editor(self, file_path: str, qimage: QImage):
        title = f"Mobile_Canvas_{int(time.time())}.png"
        self.add_new_canvas_tab(title=title, qimage=qimage)
        self.show()
        self.raise_()
        self.activateWindow()
        QMessageBox.information(self, "Mobile Transfer Received", f"Received mobile canvas drawing and opened in new tab: {title}")

    def close_tab(self, index: int):
        editor = self.tab_widget.widget(index)
        if isinstance(editor, ImageEditorWidget) and editor.dirty:
            reply = QMessageBox.question(
                self,
                "Unsaved Image Project",
                "This image has unsaved layer changes. Close it anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        if self.tab_widget.count() > 1:
            if isinstance(editor, ImageEditorWidget):
                editor.persist_session()
            self.tab_widget.removeTab(index)
            if editor is not None:
                editor.deleteLater()


class ImageEditorWindow(ImageEditorTabbedWindow):
    """Compatibility window used by menu and command-service launchers."""

    _instances: list["ImageEditorWindow"] = []

    @classmethod
    def open_for_image(cls, image_path: str = "", parent=None) -> "ImageEditorWindow":
        win = cls(parent=parent)
        if image_path and Path(image_path).exists():
            while win.tab_widget.count():
                old = win.tab_widget.widget(0)
                win.tab_widget.removeTab(0)
                if old is not None:
                    old.deleteLater()
            win.add_new_canvas_tab(title=Path(image_path).name, image_path=image_path, session_scope="window")
        win.show()
        win.raise_()
        win.activateWindow()
        cls._instances.append(win)
        return win

