"""Build the mesh viewport and manage its camera, lifecycle and active tools."""
from __future__ import annotations

import copy
import base64
import array
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import logging
import math
import mmap
import os
import random
import shutil
import socket
from pathlib import Path
import tempfile
import threading
import time
from typing import Any

try:
    import numpy as np
except ImportError:  # The painter keeps a slower compatibility path for minimal installs.
    np = None

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtCore import QTimer
from PySide6.QtGui import QActionGroup, QBrush, QColor, QCursor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QVector3D
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QCheckBox,
    QApplication,
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QLayout,
    QMenu,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedLayout,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_connector.game_engine.scene.coordinate_space_service import (
    SceneNormalization,
    convert_camera_payload_between_providers,
    provider_axis_basis,
    provider_bbox_to_shared,
    provider_native_to_shared,
    provider_scale_diagnostic,
    shared_to_provider_native,
    snapshot_scale_diagnostics,
    unit_to_centimeters,
)
from tech_connector.game_engine.scene.federated_scene_service import (
    EditableRigGraph,
    FederatedSceneDocument,
    IDENTITY_MATRIX,
    dcc_session_state_from_snapshot,
    federated_scene_lookdev_report,
    load_federated_scene,
    save_federated_scene,
    source_snapshot_blob_name,
    source_file_fingerprint,
    stable_scene_source_id,
)
from tech_connector.game_engine.deformation.deformation_contract import (
    build_top4_skinning_buffers,
    build_top8_skinning_buffers,
    deformation_parity_metrics,
    reconstruct_linear_blend_positions,
    reconstruct_top4_linear_blend_positions,
    reconstruct_top8_linear_blend_positions,
)
from tech_connector.game_engine.deformation.gpu_skinning_contract import select_exact_gpu_skinning_mode
from tech_connector.game_engine.scene.scene_delta_contract import normalize_frame_delta
from tech_connector.game_engine.integration.shaded_frame_provider import (
    blender_shaded_frame_code,
    maya_shaded_frame_code,
    motionbuilder_shaded_frame_code,
    parse_shaded_frame_output,
    unreal_shaded_frame_code,
)
from tech_connector.services.perspective_guide_solver_service import solve_perspective_guides
from tech_connector.ui.design_system import component_stylesheet, set_status_state, set_ui_role
from tech_connector.ui.icons import configure_button
from tech_connector.ui.dcc_viewer.scene_document_lifecycle import SceneDocumentLifecycle
from tech_connector.ui.dcc_viewer.scene_document_controller import finalize_adaptive_command
from tech_connector.ui.dcc_viewer.component_picker import (
    ComponentScreenIndex,
    edges_in_rectangle,
    faces_in_rectangle,
    nearest_edge,
    nearest_vertex_index,
    unique_polygon_edges,
    update_selection,
    vertices_in_rectangle,
)


LOGGER = logging.getLogger(__name__)


THE_GARDEN_DCC_VIEWER_NAME = "The Garden"
THE_GARDEN_DCC_VIEWER_WINDOW_TITLE = f"{THE_GARDEN_DCC_VIEWER_NAME} - Adaptive DCC Scene"
WHOLE_PICTURE_VIEWER_NAME = "Ophanim"
WHOLE_PICTURE_WINDOW_TITLE = f"{WHOLE_PICTURE_VIEWER_NAME} - Adaptive DCC Scene"
HEPHAESTUS_SECTION_ANVIL = "Gaia (Modeling)"
HEPHAESTUS_SECTION_HAMMER = "Hephaestus (Sculpting)"
HEPHAESTUS_SECTION_KILN = "Midas (Materials)"
HEPHAESTUS_SECTION_EMBER = "Prometheus (VFX)"
HEPHAESTUS_SECTION_BELLOWS = "Gihon (Simulation)"
HEPHAESTUS_SECTION_FORGE = "Charon (Rigging)"
HEPHAESTUS_SECTION_THREAD = "Chronos (Animation)"
HEPHAESTUS_SECTION_LOOM = "Loom (Groom/Cloth)"
HEPHAESTUS_SECTION_HELIOS = "Helios (Lighting)"
HEPHAESTUS_SECTION_ORACLE = "Oracle (Rendering)"

from tech_connector.ui.dcc_viewer.mesh_painter.workers import (
    BRUSH_PROFILES,
    DccCameraPossessionWorker,
    DccDeformationBindingWorker,
    DccResolvedFrameWorker,
    DccSceneImportDialog,
    DccSceneModelCompileWorker,
    DccSceneRestoreWorker,
    DccSceneSnapshotWorker,
    DccTimelineCacheWorker,
    DesktopColorSamplerOverlay,
    EffectBakeWorker,
    MeshBrushProfile,
    MeshDefaultPose,
    MeshLodGenerationWorker,
    MeshVertex3D,
    NativeFbxImportWorker,
    PortBoundDccBridge,
    RuntimeGeometryCompileWorker,
    SceneProxyInstance,
    SceneProxyMaterialBinding,
    SceneProxyMeshData,
    ShotTakeProfile,
    SkinWeightFileWorker,
    TCSceneConversionWorker,
    TimelineFrameArchive,
    UsdCompositionWorker,
    _ProjectedMeshRaycaster,
    _brush_alpha_array,
    _brush_alpha_from_image,
    _load_brush_alpha_image,
    _rgba_image_from_alpha,
    _shift_alpha_array,
    brush_alpha_at,
    build_brush_alpha_preview,
    build_brush_stamp_image,
    scene_snapshot_bridge_for_provider,
)

from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    FBXMeshModel,
    MayaViewportCamera,
    ThreeDMeshCanvas,
    _rotate_vec_around_axis,
    _stable_right_axis,
    _vec_add,
    _vec_cross,
    _vec_dot,
    _vec_length,
    _vec_normalize,
    _vec_scale,
    _vec_sub,
    dcc_provider_base_key,
    frameable_scene_points,
    provider_view_colors,
    provider_view_to_world,
    provider_world_to_view,
    scene_proxy_draws_filled_surface,
)

from tech_connector.ui.dcc_viewer.mesh_painter.support import (
    AnimatedFBXClipContainer,
    DCCProceduralPrimitiveFactory,
    FBXCameraObject,
    FBXMaterialContainer,
    MayaCameraMatrix,
    MayaComponentSelectionSuite,
    MayaSoftSelectionEngine,
    PerFrameSyncSketchMarkupStore,
    SyncSketchMarkupOverlay,
    SyncSketchMarkupStroke,
    ThreeDMeshPaintLayer,
    ThreeDMeshPaintLayerStack,
    TransformManipulatorGizmo,
    extract_cameras_from_fbx,
    extract_materials_from_fbx,
    push_updated_textures_to_dcc_asset_files,
)


from .shot_guides_and_takes import ShotGuidesAndTakes
from .effect_controls import EffectControls
from .mesh_selection_and_editing import MeshSelectionAndEditing
from .animation_takes_and_keys import AnimationTakesAndKeys


class ThreeDMeshPainterViewportMixin01(
    ShotGuidesAndTakes,
    EffectControls,
    MeshSelectionAndEditing,
    AnimationTakesAndKeys,
):
    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.KeyPress
            and event.key() == Qt.Key_F
            and event.modifiers() == Qt.NoModifier
            and (watched is self.scene_outliner or watched is self._outliner_viewport)
        ):
            self.focus_selected_scene_element()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(WHOLE_PICTURE_WINDOW_TITLE)
        self.setStyleSheet(component_stylesheet())
        self.mesh = FBXMeshModel("Sphere_Primitive_Demo")
        self.viewport_camera = MayaViewportCamera()
        self._paint_raycast_cache_key: tuple[Any, ...] | None = None
        self._paint_raycast_cache: tuple[list[tuple[float, ...]], _ProjectedMeshRaycaster] | None = None
        self._paint_geometry_revision = 0
        self.viewer_coord_space = "maya"
        self.drive_dcc_camera_enabled = False
        self.is_panning = False
        self.is_zooming = False
        self.is_transform_dragging = False
        self.active_transform_axis = ""
        self.hover_transform_axis = ""
        self.transform_orientation_mode = "world"
        self.transform_pivot_mode = "object"
        self.transform_pivot_custom_shared = None
        self.pivot_edit_mode = False
        self._transient_snap_target = ""
        self.is_resizing_brush = False
        self.is_b_key_held = False
        self._suppress_next_context_menu = False
        # Start in the same readable, material-lit presentation used by the
        # engine-focused Garden viewport. Textures remain an explicit "6" mode and the
        # wire overlay remains an explicit "4" mode.
        self.show_texture = False
        self.show_wireframe = False
        self.viewport_environment_texture, self.viewport_environment_exposure, self.viewport_lighting_profile = (
            self._load_viewport_render_preferences()
        )
        (
            self.show_object_vector_handles,
            self.show_vertex_normals,
            self.show_face_normals,
            self.debug_vector_length,
            self.debug_normal_length,
            self.debug_normal_stride,
            self.show_simulation_diagnostics,
        ) = self._load_viewport_debug_preferences()
        self.show_resolved_shaded_frames = False
        self.viewport_shading_mode = "Shaded"
        self._viewport_display_preset = "shaded"
        self.viewport_display_source = "compiled"
        self.active_dcc_view_provider = ""
        self.show_dcc_context_wire = True
        self.dcc_unit_scale_policy = "working_units"
        self.viewer_coord_up_axis = "y"
        self.drive_dcc_time_enabled = True
        self.viewport_mode = "Selection"
        self.live_refresh_interval_ms = 2500
        # A Maya command-port reply has a meaningful fixed cost even when no
        # geometry changes. Five polls per second preserves responsive sync
        # while leaving Maya and the Garden time for direct interaction.
        self.live_interactive_refresh_interval_ms = 200
        self._last_live_sample_ms = 0.0
        self.timeline_refresh_interval_ms = 42
        self.resolved_shaded_refresh_interval_ms = 650
        self.camera_drive_interval_ms = 33
        self.camera_drive_keepalive_ms = 1500

        self.primary_color = QColor(22, 242, 106)
        self._last_paint_color = QColor(self.primary_color)
        self.preferred_palette: list[str] = self._load_preferred_palette()
        self.palette_buttons: list[QPushButton] = []
        self._desktop_color_sampler: DesktopColorSamplerOverlay | None = None
        self.brush_size = 24
        self.brush_softness = int(round((1.0 - BRUSH_PROFILES["PaintBrush"].hardness) * 100.0))
        self.active_brush_name = "PaintBrush"
        self.custom_brush_profiles: dict[str, MeshBrushProfile] = {}
        self.is_orbiting = False
        self.is_painting = False
        self._last_paint_canvas_update_s = 0.0
        self._paint_canvas_update_pending = False
        self.last_mouse_pos = QPointF()
        self.current_mouse_pos = QPointF()
        self._last_paint_hit = None
        self._selected_scene_proxy: SceneProxyInstance | dict[str, Any] | None = None
        self._camera_pivot_source_key = ""
        self._transform_drag_start_pos = QPointF()
        self._transform_drag_last_pos = QPointF()
        self._loaded_scene_providers: list[str] = []
        self._dcc_scene_snapshots: dict[str, dict[str, Any]] = {}
        self._dcc_camera_reference_snapshots: dict[str, dict[str, Any]] = {}
        self._dcc_viewport_capture_metadata: dict[str, tuple[float, dict[str, Any]]] = {}
        self._dcc_preferred_session_keys: dict[str, str] = self._load_dcc_preferred_session_keys()
        self._resolved_shaded_frames: dict[str, QImage] = {}
        self._resolved_shaded_frame_paths: dict[str, str] = {}
        self._resolved_shaded_capture_thread: QThread | None = None
        self._resolved_shaded_capture_worker: DccResolvedFrameWorker | None = None
        self._resolved_shaded_status = "Resolved shaded frame idle"
        self._coordinate_scale_status = ""
        self._current_dcc_frame = 1
        self._compact_scene_panel_auto = False
        self._dcc_timeline_frame_start = 1
        self._dcc_timeline_frame_end = 120
        self._suppress_camera_combo_update = False
        self._last_dcc_camera_payload_keys: dict[str, str] = {}
        self._last_dcc_camera_sent_at: dict[str, float] = {}
        self._camera_drive_provider_cache: tuple[float, list[str], list[str]] = (0.0, [], [])
        self._dcc_snapshot_signatures: dict[str, str] = {}
        self._dcc_timeline_snapshot_cache: dict[tuple[str, int, str], dict[str, Any]] = {}
        self._dcc_timeline_snapshot_cache_order: list[tuple[str, int, str]] = []
        self._dcc_timeline_snapshot_cache_limit = 6000
        self._dcc_timeline_archives: dict[str, TimelineFrameArchive] = {}
        self._dcc_fast_refresh_cursor: dict[str, int] = {}
        self._dcc_timeline_cache_thread: QThread | None = None
        self._dcc_timeline_cache_worker: DccTimelineCacheWorker | None = None
        self._dcc_timeline_cache_provider = ""
        self._dcc_timeline_cache_status = ""
        self._dcc_timeline_cache_finished_result: tuple[str, bool, str] | None = None
        self._pending_timeline_cache_request: dict[str, Any] | None = None
        self._pending_deformation_binding_providers: set[str] = set()
        self._dcc_async_scene_refresh_thread: QThread | None = None
        self._dcc_async_scene_refresh_worker: DccSceneSnapshotWorker | None = None
        self._dcc_async_scene_refresh_result: tuple[dict[str, dict[str, Any]], list[str]] | None = None
        self._dcc_async_scene_refresh_pending = False
        self._dcc_async_scene_refresh_pending_frame: int | float | None = None
        self._dcc_async_scene_refresh_started_s = 0.0
        self._dcc_full_scene_refresh_thread: QThread | None = None
        self._dcc_full_scene_refresh_worker: DccSceneSnapshotWorker | None = None
        self._dcc_full_scene_refresh_result: tuple[dict[str, dict[str, Any]], list[str]] | None = None
        self._dcc_full_scene_refresh_context: dict[str, Any] | None = None
        self._dcc_scene_model_thread: QThread | None = None
        self._dcc_scene_model_worker: DccSceneModelCompileWorker | None = None
        self._dcc_scene_model_context: dict[str, Any] | None = None
        self._dcc_scene_model_result: tuple[Any, str, float] | None = None
        self._dcc_scene_restore_thread: QThread | None = None
        self._dcc_scene_restore_worker: DccSceneRestoreWorker | None = None
        self._dcc_scene_restore_report: dict[str, Any] | None = None
        self._last_dcc_scene_restore_report: dict[str, Any] = {}
        self._dcc_scene_restore_policy = self._load_dcc_scene_restore_policy()
        self._dcc_processes_launched_for_restore: dict[int, Any] = {}
        self._pending_restored_live_snapshots: dict[str, dict[str, Any]] = {}
        self._cached_restored_source_keys_by_id: dict[str, str] = {}
        self._dcc_camera_possession_thread: QThread | None = None
        self._dcc_camera_possession_worker: DccCameraPossessionWorker | None = None
        self._dcc_camera_possession_pending = False
        self._dcc_camera_possession_payload_keys: dict[str, str] = {}
        self._dcc_camera_possession_results: dict[str, dict[str, Any]] = {}
        self._dcc_camera_possession_started_s = 0.0
        self._dcc_deformation_bindings: dict[str, dict[str, Any]] = {}
        self._dcc_deformation_binding_fingerprints: dict[str, str] = {}
        self._dcc_deformation_binding_threads: dict[str, QThread] = {}
        self._dcc_deformation_binding_workers: dict[str, DccDeformationBindingWorker] = {}
        self._native_fbx_import_thread: QThread | None = None
        self._native_fbx_import_worker: NativeFbxImportWorker | None = None
        self._usd_composition_thread: QThread | None = None
        self._usd_composition_worker: UsdCompositionWorker | None = None
        self._usd_composition: Any = None
        self._usd_composition_result: Any = None
        self._skin_weight_io_thread: QThread | None = None
        self._skin_weight_io_worker: SkinWeightFileWorker | None = None
        self._skin_weight_io_context: dict[str, Any] = {}
        self._mesh_lod_thread: QThread | None = None
        self._mesh_lod_worker: MeshLodGenerationWorker | None = None
        self._mesh_lod_result: dict[str, Any] = {}
        self._runtime_geometry_thread: QThread | None = None
        self._runtime_geometry_worker: RuntimeGeometryCompileWorker | None = None
        self._runtime_geometry_results: dict[str, dict[str, Any]] = {}
        self._tc_scene_conversion_thread: QThread | None = None
        self._tc_scene_conversion_worker: TCSceneConversionWorker | None = None
        self._offline_scene_conversion_thread: QThread | None = None
        self._offline_scene_conversion_worker: Any = None
        self._federated_scene_load_thread: QThread | None = None
        self._federated_scene_load_worker: Any = None
        self._native_scene_model: FBXMeshModel | None = None
        self._native_fbx_asset: Any = None
        self._native_fbx_current_pose: dict[str, Any] | None = None
        self._camera_drive_latency_ema_ms = float(self.camera_drive_interval_ms)
        self._last_geometry_apply_ms = 0.0
        self._last_viewport_paint_ms = 0.0
        self._last_frame_total_ms = 0.0
        self.max_interactive_frame_sample_ms = 5_000.0
        self._frame_render_request_started_s = 0.0
        self._frame_render_request_visible = False
        self.auto_start_timeline_cache = False
        self._dcc_scene_refresh_busy = False
        self._last_dcc_scene_refresh_at = 0.0
        self._cross_dcc_transform_constraints: list[dict[str, Any]] = []
        self._runtime_world_state: dict[str, Any] = {"entities": [], "physics_joints": []}
        self._physics_joint_editor_dialog: QDialog | None = None
        self._physics_joint_editor_model: Any = None
        self.editable_rig_graph = EditableRigGraph()
        self._federated_scene_path = ""
        self._federated_scene_blobs: dict[str, bytes] = {}
        self._scene_lifecycle = SceneDocumentLifecycle()
        self._startup_recovery_checked = False
        self._tc_native_scene_snapshot: dict[str, Any] | None = None
        self._tc_scene_conversion_report: dict[str, Any] = {}
        self._procedural_graphs: dict[str, Any] = {}
        self._procedural_results: dict[str, Any] = {}
        self._procedural_task_graphs: dict[str, Any] = {}
        self._procedural_task_results: dict[str, Any] = {}
        self._procedural_scene_metadata: dict[str, Any] = {"metadata": {}}
        self._dcc_workflow_receipts: dict[str, dict[str, Any]] = {}
        self._active_procedural_graph_id = ""
        self._active_procedural_task_graph_id = ""
        self._procedural_graph_cooker: Any = None
        self._procedural_task_cooker: Any = None
        self._viewer_undo_stack: list[dict[str, Any]] = []
        self._viewer_redo_stack: list[dict[str, Any]] = []
        self._viewer_undo_limit = 40
        self._nonfatal_diagnostics: list[dict[str, str]] = []
        self.syncsketch_markup_enabled = False
        self.is_syncsketch_markup_drawing = False
        self.syncsketch_markup_store = PerFrameSyncSketchMarkupStore()
        self._active_syncsketch_markup_stroke: SyncSketchMarkupStroke | None = None
        self._syncsketch_markup_erase_active = False
        self.shot_guides_enabled = False
        self.shot_guide_mode = "Off"
        self._active_shot_guide_handle = ""
        self._shot_guide_points_normalized: dict[str, tuple[float, float]] = {}
        self.last_shot_guide_solution: dict[str, Any] = {}
        self.shot_camera_profiles: list[dict[str, Any]] = []
        self.active_shot_take_index = -1
        self.active_animation_take_id = ""
        self.auto_key_enabled = self._load_auto_key_enabled()
        self.selected_mesh_face_indices: set[int] = set()
        self.selected_mesh_vertex_indices: set[int] = set()
        self.selected_mesh_edges: set[tuple[int, int]] = set()
        self._component_marquee_start: QPointF | None = None
        self._component_marquee_current: QPointF | None = None
        self._component_marquee_mode = ""
        self._component_marquee_modifiers = Qt.NoModifier
        self._component_marquee_dragging = False
        self._component_marquee_start: QPointF | None = None
        self._component_marquee_current: QPointF | None = None
        self._component_marquee_mode = ""
        self._component_marquee_modifiers = Qt.NoModifier
        self._component_marquee_dragging = False
        self.simulation_world = None
        from tech_connector.game_engine.authoring.character_intelligence_service import CharacterWorldAsset
        from tech_connector.game_engine.integration.world_intelligence_command_service import WorldIntelligenceRuntimeState

        self.character_world = CharacterWorldAsset()
        self.world_intelligence_runtime = WorldIntelligenceRuntimeState()
        self.game_experience_profile = None
        self.simulation_initial_world = None
        self.simulation_cache = None
        # Live preview must remain transient. Capturing every frame is an explicit
        # authoring action because full simulation snapshots are comparatively
        # expensive in both CPU time and memory.
        self.simulation_cache_recording = False
        self.simulation_frame = 1
        self.simulation_playing = False
        self.simulation_frame_rate = 30.0
        self.simulation_time_scale = 1.0
        self.simulation_fixed_step = True
        self._effect_renderer_budget = {
            "target_upload_ms": 4.0,
            "particle_budget_per_stream": 20000,
            "mesh_instance_budget": 50000,
            "cull_distance": 250.0,
            "adaptive": True,
        }
        self._effect_bake_thread: QThread | None = None
        self._effect_bake_worker: EffectBakeWorker | None = None
        self._effect_bake_progress: tuple[int, int, int, float] = (0, 0, 0, 0.0)

        self._build_ui()
        self._apply_accessibility_metadata()
        from tech_connector.ui.ux_polish import apply_3d_viewer_ux_polish
        apply_3d_viewer_ux_polish(self)
        self.simulation_timer = QTimer(self)
        self.simulation_timer.setInterval(int(round(1000.0 / self.simulation_frame_rate)))
        self.simulation_timer.timeout.connect(self.step_active_simulation)
        self.live_refresh_timer = QTimer(self)
        self.live_refresh_timer.setInterval(self.live_refresh_interval_ms)
        self.live_refresh_timer.timeout.connect(self.refresh_loaded_dcc_scenes)
        self._dcc_idle_live_samples = 0
        self.timeline_refresh_timer = QTimer(self)
        self.timeline_refresh_timer.setSingleShot(True)
        self.timeline_refresh_timer.setInterval(self.timeline_refresh_interval_ms)
        self.timeline_refresh_timer.timeout.connect(self.refresh_loaded_dcc_scenes_for_current_frame)
        self.resolved_shaded_frame_timer = QTimer(self)
        self.resolved_shaded_frame_timer.setSingleShot(True)
        self.resolved_shaded_frame_timer.setInterval(self.resolved_shaded_refresh_interval_ms)
        self.resolved_shaded_frame_timer.timeout.connect(self.refresh_resolved_shaded_frames)
        self.camera_drive_timer = QTimer(self)
        self.camera_drive_timer.setSingleShot(True)
        self.camera_drive_timer.setInterval(self.camera_drive_interval_ms)
        self.camera_drive_timer.timeout.connect(self.drive_loaded_dcc_cameras_from_view)
        self.camera_drive_lock_timer = QTimer(self)
        self.camera_drive_lock_timer.setInterval(self.camera_drive_keepalive_ms)
        self.camera_drive_lock_timer.timeout.connect(self.drive_loaded_dcc_cameras_from_view)
        self.scene_autosave_timer = QTimer(self)
        self.scene_autosave_timer.setInterval(120_000)
        self.scene_autosave_timer.timeout.connect(self.autosave_federated_scene)
        self.scene_autosave_timer.start()
        from tech_connector.game_engine.integration.active_viewer_command_service import (
            register_active_viewer,
        )

        register_active_viewer(self)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Garden's opaque Home surface can cover this widget while Qt still
        # considers it visible. Do not start native rendering or DCC polling
        # until the user actually enters the level viewport.
        if bool(getattr(self, "_viewport_rendering_suspended", False)):
            return
        # QQuickWidget creates a native graphics surface.  Building it while
        # this viewport is still hidden and waiting to be inserted into the
        # Garden tab can make Windows briefly deactivate/minimize the main
        # window.  Let the lightweight editor shell paint under its final
        # top-level window first, then attach Quick 3D on the next frame.
        if (
            getattr(self, "gpu_viewport_enabled", False)
            and getattr(self, "gpu_viewport", None) is None
            and not getattr(self, "_initial_gpu_install_scheduled", False)
        ):
            self._initial_gpu_install_scheduled = True
            QTimer.singleShot(75, self._finish_initial_gpu_viewport_install)
        if str(getattr(self, "viewport_display_source", "") or "").lower() == "dcc":
            QTimer.singleShot(0, lambda: self.start_dcc_viewport_stream(self.active_dcc_view_provider))
        if bool(getattr(self, "live_dcc_refresh_btn", None) and self.live_dcc_refresh_btn.isChecked()):
            self.live_refresh_timer.setInterval(int(getattr(self, "live_interactive_refresh_interval_ms", 200) or 200))
            self.live_refresh_timer.start()
        if getattr(self, "drive_dcc_camera_enabled", False):
            self.camera_drive_lock_timer.start()
            QTimer.singleShot(0, lambda: self.schedule_dcc_camera_drive("viewer shown"))
        QTimer.singleShot(0, self._start_maya_deformation_bindings_for_loaded_scenes)
        # The unified Garden embeds this viewport in the main application.
        # Only the standalone viewer owns a startup recovery prompt; embedded
        # recovery is handled non-modally by EngineWorkspaceWindow.
        standalone_viewer = self.window() is self
        if (
            standalone_viewer
            and not self._startup_recovery_checked
            and os.environ.get("QT_QPA_PLATFORM", "").casefold() != "offscreen"
        ):
            self._startup_recovery_checked = True
            QTimer.singleShot(0, self._offer_startup_scene_recovery)

    def hideEvent(self, event) -> None:
        self._suspend_async_dcc_camera_drive()
        self._suspend_async_dcc_scene_refresh()
        self._suspend_async_full_dcc_scene_refresh()
        self._detach_deformation_binding_workers()
        self._detach_native_fbx_import_worker()
        self._detach_usd_composition_worker()
        self._detach_skin_weight_io_worker()
        self._detach_mesh_lod_worker()
        self._detach_runtime_geometry_worker()
        self.stop_dcc_viewport_stream()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        noninteractive = os.environ.get("QT_QPA_PLATFORM", "").casefold() == "offscreen"
        if self._scene_lifecycle.dirty and noninteractive and not getattr(self, "_force_close_prompt_for_testing", False):
            self.autosave_federated_scene()
        elif self._scene_lifecycle.dirty:
            answer = QMessageBox.question(
                self,
                "Unsaved Scene Changes",
                "Save changes to the Tech Connector scene before closing?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if answer == QMessageBox.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.Save:
                saved = (
                    self._save_federated_scene_to_path(self._federated_scene_path)
                    if self._federated_scene_path
                    else self.save_federated_scene_dialog()
                )
                if not saved:
                    event.ignore()
                    return
        from tech_connector.game_engine.integration.active_viewer_command_service import unregister_active_viewer
        unregister_active_viewer(self)
        self._suspend_async_dcc_camera_drive()
        self.cancel_effect_bake()
        bake_thread = self._effect_bake_thread
        if bake_thread is not None and bake_thread.isRunning():
            bake_thread.quit()
            bake_thread.wait(2000)
        self._detach_timeline_cache_for_close()
        self._suspend_async_full_dcc_scene_refresh()
        self._detach_scene_model_compile()
        self._detach_dcc_scene_restore()
        self._detach_deformation_binding_workers()
        self._detach_native_fbx_import_worker()
        self._detach_usd_composition_worker()
        self._detach_skin_weight_io_worker()
        self._detach_mesh_lod_worker()
        self._detach_runtime_geometry_worker()
        self._detach_tc_scene_conversion_worker()
        self._detach_tc_native_background_workers()
        super().closeEvent(event)

    @property
    def camera_fov_degrees(self) -> float:
        return float(getattr(self.viewport_camera, "fov_degrees", 45.0))

    @camera_fov_degrees.setter
    def camera_fov_degrees(self, value: float) -> None:
        self.viewport_camera.fov_degrees = float(value)

    @property
    def camera_focus_view(self) -> tuple[float, float, float]:
        return tuple(getattr(self.viewport_camera, "target", (0.0, 0.0, 0.0)))

    @camera_focus_view.setter
    def camera_focus_view(self, value: tuple[float, float, float]) -> None:
        self.viewport_camera.focus(tuple(float(v) for v in value))

    @property
    def camera_zoom(self) -> float:
        return self.viewport_camera.distance

    @camera_zoom.setter
    def camera_zoom(self, value: float) -> None:
        direction = _vec_normalize(_vec_sub(self.viewport_camera.eye, self.viewport_camera.target), (0.0, 0.0, -1.0))
        self.viewport_camera.eye = _vec_add(self.viewport_camera.target, _vec_scale(direction, float(value)))

    @property
    def camera_pan_x(self) -> float:
        return 0.0

    @camera_pan_x.setter
    def camera_pan_x(self, value: float) -> None:
        pass

    @property
    def camera_pan_y(self) -> float:
        return 0.0

    @camera_pan_y.setter
    def camera_pan_y(self, value: float) -> None:
        pass

    @property
    def camera_rot_x(self) -> float:
        delta = _vec_sub(self.viewport_camera.eye, self.viewport_camera.target)
        distance = max(0.001, _vec_length(delta))
        return math.degrees(math.asin(max(-1.0, min(1.0, -delta[1] / distance))))

    @camera_rot_x.setter
    def camera_rot_x(self, value: float) -> None:
        delta = _vec_sub(self.viewport_camera.eye, self.viewport_camera.target)
        distance = max(0.001, _vec_length(delta))
        yaw = math.atan2(delta[0], -delta[2])
        pitch = math.radians(float(value))
        self.viewport_camera.eye = _vec_add(self.viewport_camera.target, (
            math.sin(yaw) * math.cos(pitch) * distance,
            -math.sin(pitch) * distance,
            -math.cos(yaw) * math.cos(pitch) * distance,
        ))

    @property
    def camera_rot_y(self) -> float:
        delta = _vec_sub(self.viewport_camera.eye, self.viewport_camera.target)
        return math.degrees(math.atan2(delta[0], -delta[2]))

    @camera_rot_y.setter
    def camera_rot_y(self, value: float) -> None:
        delta = _vec_sub(self.viewport_camera.eye, self.viewport_camera.target)
        distance = max(0.001, _vec_length(delta))
        pitch = math.asin(max(-1.0, min(1.0, -delta[1] / distance)))
        yaw = math.radians(float(value))
        self.viewport_camera.eye = _vec_add(self.viewport_camera.target, (
            math.sin(yaw) * math.cos(pitch) * distance,
            -math.sin(pitch) * distance,
            -math.cos(yaw) * math.cos(pitch) * distance,
        ))

    def shared_local_to_display_local(self, point: tuple[float, float, float]) -> tuple[float, float, float]:
        coord = str(getattr(self, "viewer_coord_space", "maya") or "maya").lower()
        up_axis = str(getattr(self, "viewer_coord_up_axis", "") or "")
        if coord == "maya" and not up_axis.startswith("z"):
            return tuple(float(v) for v in point)
        return shared_to_provider_native(coord, point, "centimeters", up_axis)

    def display_local_to_shared_local(self, point: tuple[float, float, float]) -> tuple[float, float, float]:
        coord = str(getattr(self, "viewer_coord_space", "maya") or "maya").lower()
        up_axis = str(getattr(self, "viewer_coord_up_axis", "") or "")
        if coord == "maya" and not up_axis.startswith("z"):
            return tuple(float(v) for v in point)
        return provider_native_to_shared(coord, point, "centimeters", up_axis)

    def change_viewer_coord_space(self, text: str) -> None:
        old_eye_shared = self.display_local_to_shared_local(self.viewport_camera.eye)
        old_target_shared = self.display_local_to_shared_local(self.viewport_camera.target)
        old_up_target_shared = self.display_local_to_shared_local(_vec_add(self.viewport_camera.target, self.viewport_camera.view_axes()[2]))
        label = str(text or "Maya").lower()
        if "blender" in label:
            self.viewer_coord_space = "blender"
            self.viewer_coord_up_axis = "z"
        elif "unreal" in label:
            self.viewer_coord_space = "unreal"
            self.viewer_coord_up_axis = "z"
        elif "z-up" in label or "z up" in label:
            self.viewer_coord_space = "maya"
            self.viewer_coord_up_axis = "z"
        else:
            self.viewer_coord_space = "maya"
            self.viewer_coord_up_axis = "y"
        new_eye = self.shared_local_to_display_local(old_eye_shared)
        new_target = self.shared_local_to_display_local(old_target_shared)
        new_up_target = self.shared_local_to_display_local(old_up_target_shared)
        self.viewport_camera.eye = new_eye
        self.viewport_camera.target = new_target
        self.viewport_camera.up = _vec_normalize(_vec_sub(new_up_target, new_target), (0.0, 1.0, 0.0))
        self.update_viewport_status()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()
        self.schedule_dcc_camera_drive("coord space changed")
        self.schedule_resolved_shaded_refresh("coord space changed")

    def dolly_camera(self, delta_y: float):
        """Maya-like exponential dolly so zoom feels stable near and far."""
        self.viewport_camera.dolly(delta_y)
        return self.camera_zoom

    def frame_mesh_camera(self):
        """Frame the loaded mesh, equivalent to Maya's A framing."""
        points = frameable_scene_points(self.mesh)
        if not points:
            return
        min_x = min(point[0] for point in points)
        max_x = max(point[0] for point in points)
        min_y = min(point[1] for point in points)
        max_y = max(point[1] for point in points)
        min_z = min(point[2] for point in points)
        max_z = max(point[2] for point in points)
        display_points = [
            self.shared_local_to_display_local((min_x, min_y, min_z)),
            self.shared_local_to_display_local((max_x, min_y, min_z)),
            self.shared_local_to_display_local((min_x, max_y, min_z)),
            self.shared_local_to_display_local((max_x, max_y, min_z)),
            self.shared_local_to_display_local((min_x, min_y, max_z)),
            self.shared_local_to_display_local((max_x, min_y, max_z)),
            self.shared_local_to_display_local((min_x, max_y, max_z)),
            self.shared_local_to_display_local((max_x, max_y, max_z)),
        ]
        min_point = tuple(min(point[i] for point in display_points) for i in range(3))
        max_point = tuple(max(point[i] for point in display_points) for i in range(3))
        self._camera_pivot_source_key = ""
        self.viewport_camera.frame_bounds(min_point, max_point)
        # A scene load uploads the GPU mesh before framing this camera. Keep
        # the GPU view on the same bounds instead of showing an empty grid at
        # its previous position.
        self.sync_gpu_camera()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()
        self.schedule_dcc_camera_drive("frame mesh")

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Compact command surface. Advanced DCC controls expand into the first row.
        toolbar_frame = QFrame(self)
        toolbar_frame.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        toolbar_frame.setObjectName("meshPainterToolbar")

        toolbar_layout = QVBoxLayout(toolbar_frame)
        toolbar_layout.setContentsMargins(10, 4, 10, 4)
        toolbar_layout.setSpacing(4)
        dcc_toolbar_widget = QWidget(toolbar_frame)
        hdr = QHBoxLayout(dcc_toolbar_widget)
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)
        hdr.setSizeConstraint(QLayout.SetMinimumSize)
        dcc_toolbar_scroll = QScrollArea(toolbar_frame)
        dcc_toolbar_scroll.setFrameShape(QFrame.NoFrame)
        dcc_toolbar_scroll.setWidgetResizable(False)
        dcc_toolbar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        dcc_toolbar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        dcc_toolbar_scroll.setWidget(dcc_toolbar_widget)
        dcc_toolbar_scroll.setFixedHeight(46)
        dcc_toolbar_scroll.setStyleSheet("QScrollArea { background: transparent; border: 0; } QWidget { background: transparent; }")
        dcc_toolbar_tabs = QTabWidget(toolbar_frame)
        dcc_toolbar_tabs.setDocumentMode(True)
        dcc_toolbar_tabs.setTabPosition(QTabWidget.North)
        dcc_toolbar_tabs.addTab(dcc_toolbar_scroll, "Scene & sources")
        paint_toolbar_widget = QWidget(toolbar_frame)
        paint_hdr = QHBoxLayout(paint_toolbar_widget)
        paint_hdr.setContentsMargins(0, 0, 0, 0)
        paint_hdr.setSpacing(8)
        paint_hdr.setSizeConstraint(QLayout.SetMinimumSize)
        paint_toolbar_scroll = QScrollArea(toolbar_frame)
        paint_toolbar_scroll.setFrameShape(QFrame.NoFrame)
        paint_toolbar_scroll.setWidgetResizable(False)
        paint_toolbar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        paint_toolbar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        paint_toolbar_scroll.setWidget(paint_toolbar_widget)
        paint_toolbar_scroll.setFixedHeight(46)
        paint_toolbar_scroll.setStyleSheet("QScrollArea { background: transparent; border: 0; } QWidget { background: transparent; }")
        toolbar_layout.addWidget(dcc_toolbar_tabs)
        toolbar_layout.addWidget(paint_toolbar_scroll)

        # This surface is the unified Garden world editor.  Keep the legacy
        # Ophanim constants for image-editor/session compatibility, but do not
        # expose that product name in the Garden viewport chrome.
        lbl = QLabel("<b>Garden</b>")
        set_ui_role(lbl, "sectionTitle")
        lbl.setToolTip("Garden local and bridged DCC scene viewport.")
        hdr.addWidget(lbl)

        reset_btn = QPushButton("Reset scene")
        configure_button(reset_btn, "refresh", text="Reset scene", tooltip="Clear imported scene sources and restore the demo sphere and camera.", role="danger")
        reset_btn.clicked.connect(self.reset_demo_sphere)
        hdr.addWidget(reset_btn)

        open_import_btn = QPushButton("Import")
        configure_button(open_import_btn, "folder", text="Import", tooltip="Open OBJ geometry or import a texture map.", role="primary")
        open_import_btn.clicked.connect(self.open_or_import_file_dialog)
        hdr.addWidget(open_import_btn)

        scene_menu_btn = QPushButton("Scene")
        configure_button(scene_menu_btn, "document", text="Scene", tooltip="Open or save a Tech Connector multi-DCC scene.")
        scene_menu = QMenu(scene_menu_btn)
        scene_menu.addAction("Open Scene...", self.open_federated_scene_dialog)
        scene_menu.addAction("Save Scene...", self.save_federated_scene_dialog)
        scene_menu.addAction("Compose USD Layers...", self.compose_usd_layers_dialog)
        scene_menu.addAction("USD Composition Status...", self.show_usd_composition_status)
        restore_menu = scene_menu.addMenu("Restore Linked DCCs")
        restore_group = QActionGroup(self)
        restore_group.setExclusive(True)
        restore_options = (
            ("Ask Before Launching", "ask"),
            ("Restore Automatically", "automatic"),
            ("Use Cached Sources Only", "cached_only"),
        )
        for label, policy in restore_options:
            action = restore_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(policy == self._dcc_scene_restore_policy)
            action.triggered.connect(lambda checked=False, value=policy: self.set_dcc_scene_restore_policy(value))
            restore_group.addAction(action)
        restore_menu.addSeparator()
        restore_menu.addAction("Linked Source Status...", self.show_dcc_scene_restore_status)
        self._dcc_scene_restore_action_group = restore_group
        scene_menu.addSeparator()
        scene_menu.addAction("Convert Scene File To TC...", self.convert_scene_file_to_tc_dialog)
        scene_menu.addAction("Convert Loaded DCC Scene To TC", self.convert_loaded_dcc_scene_to_tc)
        scene_menu.addAction("Convert Selected DCC Object To TC", lambda: self.convert_loaded_dcc_scene_to_tc(selection=True))
        scene_menu.addSeparator()
        scene_menu.addAction("Reset Selected DCC Channels", self.reset_selected_dcc_channels_to_defaults)
        scene_menu_btn.setMenu(scene_menu)
        self.scene_menu_btn = scene_menu_btn

        self.dcc_scene_provider_combo = QComboBox()
        self.dcc_scene_provider_combo.setToolTip("Choose which connected 3D application to query into this viewer.")
        self.dcc_scene_provider_combo.addItem("Maya", "maya")
        self.dcc_scene_provider_combo.addItem("Blender", "blender")
        self.dcc_scene_provider_combo.addItem("MotionBuilder", "motionbuilder")
        self.dcc_scene_provider_combo.addItem("Houdini", "houdini")
        self.dcc_scene_provider_combo.addItem("Unreal", "unreal")
        self.dcc_scene_provider_combo.addItem("Unity", "unity")
        self.dcc_scene_provider_combo.addItem("All Open", "all_open")
        hdr.addWidget(self.dcc_scene_provider_combo)

        self.viewer_coord_combo = QComboBox()
        self.viewer_coord_combo.setToolTip("Viewer coordinate basis. Maya is the default; switch when you want the local viewport to feel like another DCC.")
        self.viewer_coord_combo.addItems(["Coord: Maya", "Coord: Blender", "Coord: Unreal"])
        self.viewer_coord_combo.currentTextChanged.connect(self.change_viewer_coord_space)
        hdr.addWidget(self.viewer_coord_combo)

        load_dcc_btn = QPushButton("Refresh")
        configure_button(load_dcc_btn, "refresh", text="Refresh", tooltip="Add or refresh the selected DCC. If multiple sessions are live, choose or reuse the preferred session.")
        load_dcc_btn.clicked.connect(self.load_selected_dcc_scene_snapshot)
        hdr.addWidget(load_dcc_btn)
        self.load_dcc_btn = load_dcc_btn
        import_scene_btn = QPushButton("Import Scene")
        configure_button(import_scene_btn, "external_link", text="Import scene", tooltip="Import a live DCC session or convert a saved scene file without opening its authoring app.")
        import_scene_menu = QMenu(import_scene_btn)
        import_scene_menu.addAction("Import Live DCC Scene...", self.show_import_scene_dialog)
        import_scene_menu.addAction("Convert Saved Scene File To TC...", self.convert_scene_file_to_tc_dialog)
        import_scene_btn.setMenu(import_scene_menu)
        hdr.addWidget(import_scene_btn)

        self.maya_selected_only_checkbox = QCheckBox("Selected")
        self.maya_selected_only_checkbox.setToolTip("Load only selected Maya mesh transforms when querying the scene.")
        hdr.addWidget(self.maya_selected_only_checkbox)

        self.live_dcc_refresh_btn = QPushButton("Live")
        self.live_dcc_refresh_btn.setCheckable(True)
        self.live_dcc_refresh_btn.setToolTip("Continuously follow the loaded DCC scene. Cached frames are used when available.")
        self.live_dcc_refresh_btn.toggled.connect(self.set_live_dcc_refresh)
        hdr.addWidget(self.live_dcc_refresh_btn)

        self.cache_timeline_btn = QPushButton("Cache Timeline")
        self.cache_timeline_btn.setCheckable(True)
        self.cache_timeline_btn.setToolTip("Cache the loaded Maya timeline in the background for 1:1 local playback.")
        self.cache_timeline_btn.toggled.connect(self.set_timeline_cache_enabled)
        hdr.addWidget(self.cache_timeline_btn)

        self.camera_authority_combo = QComboBox()
        self.camera_authority_combo.setToolTip("Choose a source camera. Use Cam copies it into this viewer; Lock DCC Views keeps connected DCC viewports aligned with this viewer.")
        self.camera_authority_combo.addItem("TC Camera", {"mode": "tech_connector"})
        hdr.addWidget(self.camera_authority_combo)

        self.use_selected_camera_btn = QPushButton("Use Cam")
        self.use_selected_camera_btn.setToolTip("Make the Tech Connector viewer follow the camera selected in the dropdown.")
        self.use_selected_camera_btn.clicked.connect(self.sync_selected_camera_authority)
        hdr.addWidget(self.use_selected_camera_btn)

        constraint_btn = QPushButton("Constrain")
        constraint_btn.setToolTip("Constrain the selected target proxy to another loaded DCC object through Tech Connector shared space.")
        constraint_btn.clicked.connect(self.create_cross_dcc_transform_constraint_from_selection)
        hdr.addWidget(constraint_btn)

        flip_constraint_btn = QPushButton("Flip")
        flip_constraint_btn.setToolTip("Flip the active driver/driven direction on the most recent reversible cross-DCC constraint.")
        flip_constraint_btn.clicked.connect(self.flip_latest_cross_dcc_constraint_direction)
        hdr.addWidget(flip_constraint_btn)

        self.drive_camera_btn = QPushButton("Lock DCC Views")
        self.drive_camera_btn.setCheckable(True)
        self.drive_camera_btn.setToolTip("Keep connected DCC viewports aligned with this camera, including after navigation stops. Turn off to release the lock.")
        self.drive_camera_btn.toggled.connect(self.set_drive_dcc_camera_enabled)
        hdr.addWidget(self.drive_camera_btn)

        self.drive_time_btn = QPushButton("Drive Time")
        self.drive_time_btn.setCheckable(True)
        self.drive_time_btn.setChecked(True)
        self.drive_time_btn.setToolTip("Push this viewer timeline frame into loaded DCC applications.")
        self.drive_time_btn.toggled.connect(self.set_drive_dcc_time_enabled)
        hdr.addWidget(self.drive_time_btn)

        self.dcc_toolbar_toggle_btn = QPushButton("DCC tools")
        self.dcc_toolbar_toggle_btn.setCheckable(True)
        self.dcc_toolbar_toggle_btn.setToolTip("Show scene sources, camera, playback, and constraint tools.")
        self.dcc_toolbar_toggle_btn.toggled.connect(self.set_dcc_toolbar_expanded)
        configure_button(self.dcc_toolbar_toggle_btn, "external_link", text="DCC tools", tooltip="Show scene sources, camera, playback, and constraint tools.")
        paint_hdr.addWidget(self.dcc_toolbar_toggle_btn)
        paint_hdr.addWidget(self.scene_menu_btn)

        undo_btn = QPushButton("Undo")
        configure_button(undo_btn, "undo", text="Undo", tooltip="Undo the last viewport action (Ctrl+Z).", icon_only=True)
        undo_btn.clicked.connect(self.undo_viewer_action)
        paint_hdr.addWidget(undo_btn)

        redo_btn = QPushButton("Redo")
        configure_button(redo_btn, "redo", text="Redo", tooltip="Redo the last undone viewport action (Ctrl+Y).", icon_only=True)
        redo_btn.clicked.connect(self.redo_viewer_action)
        paint_hdr.addWidget(redo_btn)

        self.syncsketch_markup_btn = QPushButton("Markup")
        self.syncsketch_markup_btn.setCheckable(True)
        self.syncsketch_markup_btn.setToolTip("Toggle SyncSketch-style markup mode (Ctrl+M). Clear all markups with Ctrl+Shift+M.")
        self.syncsketch_markup_btn.toggled.connect(self.set_syncsketch_markup_mode)
        configure_button(self.syncsketch_markup_btn, "edit", text="Markup", tooltip="Toggle markup mode (Ctrl+M). Clear all markups with Ctrl+Shift+M.")
        paint_hdr.addWidget(self.syncsketch_markup_btn)

        self.shot_guides_btn = QPushButton("Shot")
        self.shot_guides_btn.setToolTip("Perspective shot guides. Drag guide points, then apply their math to the viewer camera.")
        shot_menu = QMenu(self.shot_guides_btn)
        shot_menu.addAction("Off", lambda: self.set_shot_guide_mode("Off"))
        shot_menu.addSeparator()
        for guide_mode in (
            "1-Point Perspective",
            "2-Point Perspective",
            "3-Point Perspective",
            "4-Point Perspective (Curvilinear)",
            "5-Point Perspective (Fisheye Lens)",
            "6-Point Perspective (360 Spherical)",
        ):
            shot_menu.addAction(guide_mode, lambda _checked=False, value=guide_mode: self.set_shot_guide_mode(value))
        shot_menu.addSeparator()
        shot_menu.addAction("Reset Guide Points", self.reset_shot_guides)
        shot_menu.addAction("Solve Guide Camera", lambda: self.solve_shot_guides(apply_camera=False))
        shot_menu.addAction("Apply To Viewer Camera", lambda: self.solve_shot_guides(apply_camera=True))
        self.shot_guides_btn.setMenu(shot_menu)
        configure_button(self.shot_guides_btn, "camera", text="Shot", tooltip="Configure perspective guides and apply their solve to the viewer camera.")
        paint_hdr.addWidget(self.shot_guides_btn)

        self.shot_take_combo = QComboBox()
        self.shot_take_combo.setToolTip("Captured shot/take profiles: camera, frame range, timecode, guide solve, and retarget handoff state.")
        self.shot_take_combo.setMinimumWidth(180)
        self.shot_take_combo.currentIndexChanged.connect(self.on_shot_take_combo_changed)
        paint_hdr.addWidget(self.shot_take_combo)
        self.refresh_shot_take_combo()

        self.motion_btn = QPushButton(HEPHAESTUS_SECTION_THREAD)
        self.motion_btn.setToolTip("Chronos-style shot/take controls for timecode, retargeting, and Unreal Sequencer handoff.")
        motion_menu = QMenu(self.motion_btn)
        motion_menu.addAction("Capture Current Shot / Take", self.capture_current_shot_take_profile)
        motion_menu.addAction("Apply Selected Shot / Take", self.apply_active_shot_take_profile)
        motion_menu.addSeparator()
        motion_menu.addAction("Create Animation Take...", self.prompt_create_animation_take)
        motion_menu.addAction("Add Animation Layer...", self.prompt_add_animation_layer)
        motion_menu.addAction("Key Selected (K)", self.key_selected_scene_element)
        motion_menu.addSeparator()
        motion_menu.addAction("Preview Assisted Pose", self.preview_selected_assisted_pose)
        motion_menu.addAction("Apply Assisted Pose Preview", self.apply_assisted_pose_preview)
        motion_menu.addAction("Undo Last Assisted Pose", self.undo_last_assisted_pose)
        motion_menu.addSeparator()
        motion_menu.addAction("Learn AI From Current Take", self.learn_animation_assistant_from_take)
        motion_menu.addAction("Preview Learned Pose From Selected", self.preview_learned_pose_from_selected)
        motion_menu.addAction("Preview AI Inbetweens...", self.preview_ai_inbetweens)
        motion_menu.addAction("Apply AI Inbetweens", self.apply_ai_inbetweens)
        motion_menu.addSeparator()
        motion_menu.addAction("Learn Temporal AI From Current Take", self.learn_temporal_animation_from_take)
        motion_menu.addAction("Preview Temporal Pose From Selected", self.preview_temporal_pose_from_selected)
        motion_menu.addAction("Preview Temporal Inbetweens...", self.preview_temporal_inbetweens)
        motion_menu.addAction("Apply Temporal Inbetweens", self.apply_temporal_inbetweens)
        self.auto_key_action = motion_menu.addAction("Auto Key On Change")
        self.auto_key_action.setCheckable(True)
        self.auto_key_action.setChecked(self.auto_key_enabled)
        self.auto_key_action.setToolTip("Set keys for changed transform channels when a manipulator edit is committed.")
        self.auto_key_action.toggled.connect(self.set_auto_key_enabled)
        motion_menu.addSeparator()
        motion_menu.addAction("Send Selected Shot To Unreal Sequencer", self.send_active_shot_to_unreal_sequence)
        motion_menu.addAction("Retarget / Take Status", self.show_active_shot_retarget_status)
        self.motion_btn.setMenu(motion_menu)
        paint_hdr.addWidget(self.motion_btn)

        self.skinning_btn = QPushButton(HEPHAESTUS_SECTION_HAMMER)
        self.skinning_btn.setToolTip(
            "Skinning & deformation\n\n1. Select a skinned mesh or deformer in the Outliner.\n"
            "2. Bind or verify portable skin weights.\n3. Add muscle, jiggle, or fleshy collision as non-destructive layers.\n"
            "4. Preview and paint influence.\n5. Export canonical skin weights plus supported deformer data."
        )
        from tech_connector.ui.ux_polish import apply_action_guidance
        skinning_menu = QMenu(self.skinning_btn)
        bind_menu = skinning_menu.addMenu("Bind Skin")
        bind_menu.addAction("Heat Map Bind", lambda: self.run_skinning_command_from_ui("skinning.bind_skin", {"bind_method": "heat"}))
        bind_menu.addAction("Geodesic Voxel Bind", lambda: self.run_skinning_command_from_ui("skinning.bind_skin", {"bind_method": "geodesic_voxel"}))
        bind_menu.addAction("Closest Distance Bind", lambda: self.run_skinning_command_from_ui("skinning.bind_skin", {"bind_method": "distance"}))
        bind_menu.addAction("Current / Existing Weights", lambda: self.run_skinning_command_from_ui("skinning.bind_skin", {"bind_method": "current"}))
        skinning_menu.addAction("Auto Skinner...", lambda: self.run_skinning_command_from_ui("skinning.auto_skin", {"bind_method": "auto"}))
        skinning_menu.addAction("Paint Weights...", self.prompt_paint_skin_weights)
        skinning_menu.addAction("Normalize Weights", lambda: self.run_skinning_command_from_ui("skinning.normalize_weights"))
        skinning_menu.addAction("Prune Weights", lambda: self.run_skinning_command_from_ui("skinning.prune_weights"))
        skinning_menu.addAction("Smooth Weights", lambda: self.run_skinning_command_from_ui("skinning.smooth_weights"))
        skinning_menu.addAction("Mirror Weights", lambda: self.run_skinning_command_from_ui("skinning.mirror_weights"))
        skinning_menu.addAction("Copy Weights", lambda: self.preview_skinning_route("skinning.copy_weights", "Copy Weights"))
        skinning_menu.addAction("Transfer Weights...", lambda: self.preview_skinning_route("skinning.transfer_weights", "Transfer Weights"))
        skinning_menu.addSeparator()
        paint_deformer_action = skinning_menu.addAction("Paint Selected Deformer Influence", self.paint_selected_deformer_influence)
        muscle_action = skinning_menu.addAction("Add Muscle Tissue To Selected Skin", self.add_muscle_to_selected_skin)
        jiggle_action = skinning_menu.addAction("Add Jiggle To Selected Skin / Deformer", self.add_jiggle_to_selected_deformer)
        flesh_action = skinning_menu.addAction("Enable Fleshy Collision On Selected Skin", self.enable_fleshy_selected_skin)
        apply_action_guidance(
            paint_deformer_action, "Paint where the selected secondary deformer affects the mesh.",
            requires="Select a muscle, jiggle, or flesh deformer in the Outliner.",
            result="Only the deformer influence map changes; base skin weights remain portable.",
        )
        apply_action_guidance(
            muscle_action, "Layer pose-driven muscle tissue after the selected skin cluster.",
            requires="Select a skin cluster with valid canonical weights.",
            result="Creates a removable muscle layer without replacing the transferable skin cluster.",
        )
        apply_action_guidance(
            jiggle_action, "Add damped secondary motion to selected skin or deformation output.",
            requires="Select a skin cluster or deformer.",
            result="Creates an editable jiggle layer; export can bake it when the destination lacks an equivalent.",
        )
        apply_action_guidance(
            flesh_action, "Add collision-responsive soft tissue after the selected skin cluster.",
            requires="Select a skin cluster; collider geometry should use the same scene scale.",
            result="Canonical weights remain intact while flesh motion can stay procedural or bake for export.",
        )
        secondary_menu = skinning_menu.addMenu("Add Secondary Motion Preset")
        for preset_id, label in (
            ("subtle_skin", "Subtle Skin"), ("soft_tissue", "Soft Tissue"),
            ("belly_chest", "Belly / Chest"), ("face_flesh", "Facial Soft Tissue"),
            ("cartilage", "Cartilage"), ("ears_tendrils", "Ears / Tendrils"),
            ("tail_overlap", "Tail Overlap"), ("muscle_follow", "Muscle Follow-through"),
            ("stylized_goop", "Stylized Goop"),
        ):
            secondary_menu.addAction(
                label, lambda _checked=False, key=preset_id: self.add_secondary_motion_preset_to_selected_skin(key)
            )
        skinning_menu.addSeparator()
        skinning_menu.addAction("Import Weights...", self.prompt_import_skin_weights)
        skinning_menu.addAction("Export Weights...", self.prompt_export_skin_weights)
        self.skinning_btn.setMenu(skinning_menu)
        paint_hdr.addWidget(self.skinning_btn)

        self.modeling_btn = QPushButton(HEPHAESTUS_SECTION_ANVIL)
        self.modeling_btn.setToolTip("Native polygon component modeling. All edits share the chat-callable command layer and Viewer undo stack.")
        modeling_menu = QMenu(self.modeling_btn)
        modeling_menu.addAction("Select Faces By Index...", self.prompt_mesh_face_selection)
        modeling_menu.addAction("Select Vertices By Index...", self.prompt_mesh_vertex_selection)
        modeling_menu.addAction("Select Edges By Vertex Pair...", self.prompt_mesh_edge_selection)
        modeling_menu.addAction("Grow Component Selection", self.grow_mesh_component_selection)
        modeling_menu.addAction("Shrink Component Selection", self.shrink_mesh_component_selection)
        pose_menu = modeling_menu.addMenu("Default Pose")
        pose_menu.addAction(
            "Restore Default Shape",
            lambda: self.run_modeling_command_from_ui("modeling.restore_default_pose"),
        )
        pose_menu.addAction(
            "Set Current Shape As Default",
            lambda: self.run_modeling_command_from_ui("modeling.update_default_pose"),
        )
        modeling_menu.addSeparator()
        modeling_menu.addAction("Insert Edge Loop...", self.prompt_split_selected_edge_loop)
        modeling_menu.addAction("Bevel Selected Edges...", self.prompt_bevel_selected_edges)
        modeling_menu.addAction("Bridge Two Selected Edge Loops", self.prompt_bridge_selected_edge_loops)
        modeling_menu.addSeparator()
        modeling_menu.addAction("Generate Mesh LODs...", self.prompt_generate_mesh_lods)
        modeling_menu.addAction("Compile Point Runtime Proxy...", lambda: self.prompt_compile_runtime_geometry("point"))
        modeling_menu.addAction("Compile Virtualized Hard Surface...", lambda: self.prompt_compile_runtime_geometry("virtual"))
        modeling_menu.addSeparator()
        modeling_menu.addAction("Extrude Selected Faces...", self.prompt_extrude_selected_faces)
        modeling_menu.addAction("Extrude All Faces...", lambda: self.prompt_extrude_selected_faces(all_faces=True))
        modeling_menu.addAction("Delete Selected Faces", lambda: self.run_modeling_command_from_ui("modeling.delete_faces"))
        modeling_menu.addAction("Triangulate Selected Faces", lambda: self.run_modeling_command_from_ui("modeling.triangulate_faces"))
        modeling_menu.addAction("Triangulate Entire Mesh", lambda: self.run_modeling_command_from_ui("modeling.triangulate_faces", {"all_faces": True}))
        modeling_menu.addAction("Merge Selected Vertices", lambda: self.run_modeling_command_from_ui("modeling.merge_vertices"))
        self.modeling_btn.setMenu(modeling_menu)
        paint_hdr.addWidget(self.modeling_btn)

        self.fx_btn = QPushButton("FX")
        configure_button(
            self.fx_btn,
            "sparkles",
            text="FX",
            tooltip="Create particle, energy, weather, and world effects, then preview or bake them.",
        )
        self.fluids_btn = QPushButton("Water & Fluids")
        configure_button(
            self.fluids_btn,
            "bucket",
            text="Water & Fluids",
            tooltip="Create liquids, soft matter, smoke, fire, and volume simulations.",
        )
        self.dynamics_btn = QPushButton("Dynamics")
        configure_button(
            self.dynamics_btn,
            "graph",
            text="Dynamics",
            tooltip="Create cloth, soft bodies, reformable materials, destruction, and reactive surfaces.",
        )
        self.simulation_btn = QPushButton("Simulation")
        configure_button(
            self.simulation_btn,
            "play",
            text="Simulation",
            tooltip="Configure, play, cache, diagnose, and transfer the active simulation.",
        )
        simulation_menu = QMenu(self.simulation_btn)
        simulation_menu.addAction("Simulation Setup...", self.show_simulation_runtime_setup)
        simulation_menu.addAction("Physics Joints...", self.show_physics_joint_editor)
        self.live_game_save_action = simulation_menu.addAction("Update Running Game on Save")
        self.live_game_save_action.setCheckable(True)
        self.live_game_save_action.setChecked(True)
        simulation_menu.addAction("Update Running Game Now", self.update_running_game_now)
        simulation_menu.addSeparator()
        dynamics_menu = QMenu(self.dynamics_btn)
        dynamics_menu.setTitle("Dynamics")
        cloth_menu = dynamics_menu.addMenu("Cloth & fabric")
        for label, material in (("Cotton", "cotton"), ("Silk", "silk"), ("Denim", "denim")):
            cloth_menu.addAction(label, lambda _checked=False, value=material: self.create_simulation_preset("cloth", value))
        cloth_menu.addSeparator()
        cloth_menu.addAction("Convert Current Mesh To Cloth", lambda: self.create_current_mesh_cloth("cotton"))
        fluid_menu = QMenu(self.fluids_btn)
        fluid_menu.setTitle("Water & Fluids")
        liquids_menu = fluid_menu.addMenu("Liquid presets")
        for label, material in (("Water", "water"), ("Goop / Slime", "goo"), ("Viscous Gravy", "gravy"), ("Soup", "soup")):
            liquids_menu.addAction(label, lambda _checked=False, value=material: self.create_simulation_preset("fluid", value))
        liquids_menu.addSeparator()
        liquids_menu.addAction("Fill Current Mesh With Soup", lambda: self.create_simulation_preset_from_payload(
            "simulation.fill_geometry_fluid", {"material": "soup"}
        ))
        soft_body_menu = dynamics_menu.addMenu("Soft bodies & reformable matter")
        soft_body_menu.addAction("Current Mesh To Jello", lambda: self.create_simulation_preset_from_payload(
            "simulation.create_soft_body", {"material": "jello"}
        ))
        soft_body_menu.addAction("Current Mesh To Reformable Playdoh", lambda: self.create_simulation_preset_from_payload(
            "simulation.create_reformable_dough", {"material": "playdoh"}
        ))
        destruction_menu = dynamics_menu.addMenu("Destruction & phase change")
        destruction_menu.addAction("Current Mesh To Breakable Glass", lambda: self.create_simulation_preset_from_payload(
            "simulation.create_breakable_solid", {"material": "glass"}
        ))
        destruction_menu.addAction("Current Mesh To Meltable Metal", lambda: self.create_simulation_preset_from_payload(
            "simulation.create_breakable_solid", {"material": "metal"}
        ))
        volume_menu = fluid_menu.addMenu("Fire, smoke & volumes")
        volume_menu.addAction("Fire / Smoke", lambda: self.create_simulation_preset("volume", "fire"))
        volume_menu.addAction("Plasma", lambda: self.create_simulation_preset("volume", "plasma"))
        fluid_menu.addSeparator()
        fluid_menu.addAction("Use Current Mesh As Water Emitter", lambda: self.add_current_mesh_as_simulation_emitter("water"))
        fluid_menu.addAction("Use Current Mesh As Collider", self.add_current_mesh_as_simulation_collider)

        fx_menu = QMenu(self.fx_btn)
        fx_menu.setTitle("FX")
        fx_menu.addAction("FX Properties...", self.show_fx_properties)
        fx_menu.addSeparator()
        fx_energy = fx_menu.addMenu("Energy / Magic")
        for label, preset in (("Sparks", "sparks"), ("Explosion", "explosion"), ("Portal", "portal"), ("Magic Ribbons", "magic_ribbons"), ("Lightning", "lightning"), ("Chain Lightning", "chain_lightning"), ("Tesla Coil", "tesla_coil"), ("Plasma Arc", "plasma_arc"), ("Shield Impact", "shield_impact"), ("Refractive Bubbles", "refractive_bubbles"), ("Heat Haze", "heat_haze"), ("Fireworks", "fireworks"), ("Disintegration", "disintegration")):
            fx_energy.addAction(label, lambda _checked=False, value=preset: self.create_simulation_preset_from_payload("simulation.create_effect", {"preset": value}))
        fx_weather = fx_menu.addMenu("Atmosphere / Weather")
        for label, preset in (("Rain", "rain"), ("Snow", "snow"), ("Fog", "fog"), ("Cloud Bank", "clouds"), ("Dust", "dust"), ("Sandstorm", "sandstorm"), ("Electrical Storm", "electrical_storm"), ("Aurora", "aurora")):
            fx_weather.addAction(label, lambda _checked=False, value=preset: self.create_simulation_preset_from_payload("simulation.create_effect", {"preset": value}))
        fx_disasters = fx_menu.addMenu("World / Disasters")
        for label, preset in (("Tornado", "tornado"), ("Hurricane", "hurricane"), ("Volcano", "volcano"), ("Earthquake", "earthquake"), ("Mudslide", "mudslide"), ("Avalanche", "avalanche")):
            fx_disasters.addAction(label, lambda _checked=False, value=preset: self.create_simulation_preset_from_payload("simulation.create_effect", {"preset": value}))
        fx_menu.addSeparator()
        fx_menu.addAction("Use Current Mesh As Particle", lambda: self.create_simulation_preset_from_payload("simulation.set_effect_renderer", {"renderer_type": "mesh"}))
        fx_menu.addSeparator()
        fx_menu.addAction(
            "Bake Active FX (Timeline Range)",
            lambda: self.create_simulation_preset_from_payload(
                "simulation.bake_effect",
                {
                    "start_frame": int(getattr(self, "_dcc_timeline_frame_start", 1)),
                    "end_frame": int(getattr(self, "_dcc_timeline_frame_end", 120)),
                    "frame_rate": float(getattr(self, "simulation_frame_rate", 30.0)),
                },
            ),
        )
        fx_menu.addAction(
            "Renderer Performance...",
            lambda: self.create_simulation_preset_from_payload("simulation.renderer_stats", {}),
        )
        surface_menu = dynamics_menu.addMenu("Reactive surfaces")
        for label, material in (("Snow", "snow"), ("Mud", "mud"), ("Sand", "sand"), ("Soil", "soil"), ("Wood", "wood"), ("Glass", "glass"), ("Metal", "metal")):
            surface_menu.addAction(label, lambda _checked=False, value=material: self.create_simulation_preset_from_payload("simulation.create_deformable_surface", {"material": value}))
        surface_menu.addSeparator()
        surface_menu.addAction("Stamp Footprint", lambda: self.create_simulation_preset_from_payload("simulation.apply_footprint", {}))
        surface_menu.addAction("Projectile Impact", lambda: self.create_simulation_preset_from_payload("simulation.apply_projectile", {"energy": 8.0}))
        simulation_menu.addSeparator()
        simulation_menu.addAction("Use Current Mesh As Collider", self.add_current_mesh_as_simulation_collider)
        fields_menu = simulation_menu.addMenu("Fields")
        fields_menu.addAction("Point Gravity At Origin", self.add_default_simulation_gravity_source)
        fields_menu.addAction("Curve Flow", lambda: self.create_simulation_preset_from_payload(
            "simulation.add_curve_flow", {}
        ))
        fields_menu.addAction("Heat At Origin", lambda: self.create_simulation_preset_from_payload(
            "simulation.add_temperature_source", {"temperature_rate": 2200.0, "radius": 2.0}
        ))
        simulation_menu.addSeparator()
        self.simulation_play_action = simulation_menu.addAction("Play Simulation")
        self.simulation_play_action.setCheckable(True)
        self.simulation_play_action.toggled.connect(self.set_simulation_playing)
        simulation_menu.addAction("Step One Frame", self.step_active_simulation)
        simulation_menu.addAction("Reset Simulation", self.reset_active_simulation)
        runtime_profile_menu = simulation_menu.addMenu("Advanced Runtime")
        for label, profile in (
            ("Cinematic", "cinematic"), ("Photoreal Realtime", "photoreal"),
            ("Realtime", "realtime"), ("Mobile", "mobile"), ("Toony", "toony"),
            ("Stylized", "stylized"), ("Retro", "retro"),
        ):
            runtime_profile_menu.addAction(
                label,
                lambda _checked=False, value=profile: self.create_simulation_preset_from_payload(
                    "simulation.compile_runtime_profile", {"profile": value}
                ),
            )
        runtime_profile_menu.addSeparator()
        runtime_profile_menu.addAction(
            "Inspect Execution Plan",
            lambda: self.create_simulation_preset_from_payload("simulation.inspect_execution_plan", {}),
        )
        simulation_menu.addAction("Transfer Manifest...", self.show_simulation_transfer_manifest)
        self.fx_btn.setMenu(fx_menu)
        self.fluids_btn.setMenu(fluid_menu)
        self.dynamics_btn.setMenu(dynamics_menu)
        self.simulation_btn.setMenu(simulation_menu)
        paint_hdr.addWidget(self.fx_btn)
        paint_hdr.addWidget(self.fluids_btn)
        paint_hdr.addWidget(self.dynamics_btn)
        paint_hdr.addWidget(self.simulation_btn)

        self.look_btn = QPushButton(HEPHAESTUS_SECTION_ORACLE)
        self.look_btn.setToolTip("Oracle (Rendering): choose visual style and world layout without changing gameplay or simulation.")
        look_menu = QMenu(self.look_btn)
        visual_style_menu = look_menu.addMenu("Visual Style")
        for label, style in (
            ("8-Bit Pixel Art", "pixel_8bit"),
            ("16-Bit Pixel Art", "pixel_16bit"),
            ("Clean Vector", "vector_flat"),
            ("Hand Painted", "hand_painted"),
            ("Toon / Cel Shaded", "toon"),
            ("Low Poly", "low_poly"),
            ("Retro 3D", "retro_3d"),
            ("Stylized Real-Time", "stylized_pbr"),
            ("Photoreal", "photoreal"),
            ("Hyper Real", "hyperreal"),
        ):
            visual_style_menu.addAction(label, lambda _checked=False, value=style: self.set_viewer_visual_style(value))
        world_layout_menu = look_menu.addMenu("World Layout")
        for label, layout in (("2D", "2d"), ("2.5D", "2.5d"), ("3D", "3d"), ("Mixed", "mixed")):
            world_layout_menu.addAction(label, lambda _checked=False, value=layout: self.set_viewer_world_layout(value))
        environment_menu = look_menu.addMenu("Environment")
        lighting_profile_menu = environment_menu.addMenu(f"{HEPHAESTUS_SECTION_HELIOS} Profile")
        from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile_groups
        for category, profiles in lighting_profile_groups():
            category_menu = lighting_profile_menu.addMenu(category)
            for profile in profiles:
                action = category_menu.addAction(profile.display_name)
                action.setToolTip(profile.description)
                action.triggered.connect(
                    lambda _checked=False, value=profile.profile_id: self.set_viewport_lighting_profile(value)
                )
        environment_menu.addSeparator()
        environment_menu.addAction("Load HDRI / Environment...", self.choose_viewport_environment)
        environment_menu.addAction("Clear Environment", self.clear_viewport_environment)
        exposure_menu = environment_menu.addMenu("Exposure")
        for label, exposure in (
            ("Dark Studio", 0.65),
            ("Neutral", 1.0),
            ("Bright Exterior", 1.5),
            ("Fantasy Glow", 2.25),
        ):
            exposure_menu.addAction(
                label,
                lambda _checked=False, value=exposure: self.set_viewport_environment_exposure(value),
            )
        debug_display_menu = look_menu.addMenu("Debug Display")
        self.object_vectors_action = debug_display_menu.addAction("Object Local Axes")
        self.object_vectors_action.setCheckable(True)
        self.object_vectors_action.setChecked(self.show_object_vector_handles)
        self.object_vectors_action.toggled.connect(
            lambda enabled: self.set_viewport_debug_setting("show_object_vector_handles", enabled)
        )
        self.vertex_normals_action = debug_display_menu.addAction("Vertex Normals")
        self.vertex_normals_action.setCheckable(True)
        self.vertex_normals_action.setChecked(self.show_vertex_normals)
        self.vertex_normals_action.toggled.connect(
            lambda enabled: self.set_viewport_debug_setting("show_vertex_normals", enabled)
        )
        self.face_normals_action = debug_display_menu.addAction("Face Normals")
        self.face_normals_action.setCheckable(True)
        self.face_normals_action.setChecked(self.show_face_normals)
        self.face_normals_action.toggled.connect(
            lambda enabled: self.set_viewport_debug_setting("show_face_normals", enabled)
        )
        self.simulation_diagnostics_action = debug_display_menu.addAction("Simulation Physics Diagnostics")
        self.simulation_diagnostics_action.setCheckable(True)
        self.simulation_diagnostics_action.setChecked(self.show_simulation_diagnostics)
        self.simulation_diagnostics_action.toggled.connect(
            lambda enabled: self.set_viewport_debug_setting("show_simulation_diagnostics", enabled)
        )
        debug_display_menu.addSeparator()
        vector_length_menu = debug_display_menu.addMenu("Object Axis Length")
        for label, length in (("Short", 0.15), ("Medium", 0.35), ("Long", 0.75), ("Extra Long", 1.5)):
            vector_length_menu.addAction(
                label,
                lambda _checked=False, value=length: self.set_viewport_debug_setting("debug_vector_length", value),
            )
        normal_length_menu = debug_display_menu.addMenu("Normal Length")
        for label, length in (("Short", 0.05), ("Medium", 0.2), ("Long", 0.5), ("Extra Long", 1.0)):
            normal_length_menu.addAction(
                label,
                lambda _checked=False, value=length: self.set_viewport_debug_setting("debug_normal_length", value),
            )
        normal_density_menu = debug_display_menu.addMenu("Normal Density")
        for label, stride in (("Every Normal", 1), ("1 in 4", 4), ("1 in 8", 8), ("1 in 16", 16)):
            normal_density_menu.addAction(
                label,
                lambda _checked=False, value=stride: self.set_viewport_debug_setting("debug_normal_stride", value),
            )
        look_menu.addSeparator()
        self.pixel_perfect_action = look_menu.addAction("Pixel Perfect")
        self.pixel_perfect_action.setCheckable(True)
        self.pixel_perfect_action.toggled.connect(
            lambda enabled: self.update_viewer_visual_setting("pixel_perfect", enabled)
        )
        look_menu.addAction("Explain Current Look", self.explain_viewer_visual_settings)
        look_menu.addAction("Preview Desktop Render Plan", self.preview_viewer_visual_plan)
        self.look_btn.setMenu(look_menu)
        paint_hdr.addWidget(self.look_btn)

        rigging_btn = QPushButton(HEPHAESTUS_SECTION_FORGE)
        rigging_btn.setToolTip(
            "Rigging\n\nSelect a skeleton, control, or mesh first. Build or constrain the rig, test the full motion range, "
            "then export the skeleton, skin weights, animation, and any baked unsupported layers."
        )
        rigging_menu = QMenu(rigging_btn)
        open_rigging_action = rigging_menu.addAction("Open Rigging Workspace", self.open_rigging_workspace)
        apply_action_guidance(
            open_rigging_action, "Open the guided skeleton, controls, constraints, skin, and export workspace.",
            result="The existing editable rig graph is opened; scene data is not replaced.",
        )
        rigging_menu.addSeparator()
        rigging_menu.addAction(
            "Constrain Selected Control To Face",
            lambda: self.run_surface_constraint_from_ui("rigging.constrain_to_mesh"),
        )
        rigging_menu.addAction(
            "Align Selected Control To Face Normal",
            lambda: self.run_surface_constraint_from_ui("rigging.constrain_to_normal"),
        )
        rigging_menu.addSeparator()
        rigging_menu.addAction("Create Quadruped Leg IK...", self.prompt_create_quadruped_leg)
        rigging_menu.addAction("Create Mechanical Relationship...", self.prompt_create_mechanical_rig)
        rigging_btn.setMenu(rigging_menu)
        paint_hdr.addWidget(rigging_btn)

        # Color Swatch Button
        self.color_btn = QPushButton("Color")
        self.color_btn.setStyleSheet(f"background-color: {self.primary_color.name()}; color: #000000; font-weight: bold;")
        self.color_btn.clicked.connect(self.pick_primary_color)
        paint_hdr.addWidget(self.color_btn)
        screen_pick_btn = QPushButton("Pick")
        screen_pick_btn.setToolTip("Sample a color from anywhere on the screen.")
        screen_pick_btn.clicked.connect(self.start_desktop_color_pick)
        paint_hdr.addWidget(screen_pick_btn)
        save_palette_btn = QPushButton("Save")
        save_palette_btn.setToolTip("Save the active paint color to your preferred palette.")
        save_palette_btn.clicked.connect(self.add_current_color_to_palette)
        paint_hdr.addWidget(save_palette_btn)
        self.palette_swatch_row = QWidget(self)
        palette_swatch_layout = QHBoxLayout(self.palette_swatch_row)
        palette_swatch_layout.setContentsMargins(0, 0, 0, 0)
        palette_swatch_layout.setSpacing(3)
        self.palette_swatch_layout = palette_swatch_layout
        paint_hdr.addWidget(self.palette_swatch_row)


        # Primitive Selector Dropdown
        paint_hdr.addWidget(QLabel("<span style='color:#a0b0c0;'>Create:</span>"))
        self.primitive_combo = QComboBox()
        self.primitive_combo.addItems(["Sphere", "Cube", "Cylinder"])
        self.primitive_combo.currentTextChanged.connect(self.create_primitive_mesh)
        paint_hdr.addWidget(self.primitive_combo)

        # Transform Gizmo Mode Selector
        self.gizmo_mode_combo = QComboBox()
        self.gizmo_mode_combo.addItems(["Select (Q)", "Paint (P)", "Translate (W)", "Rotate (E)", "Scale (S)", "Vertex (F8)", "Edge (F9)", "Face (F10)"])
        self.gizmo_mode_combo.setCurrentText("Select (Q)")
        self.gizmo_mode_combo.currentTextChanged.connect(self.change_viewport_mode_from_combo)
        paint_hdr.addWidget(self.gizmo_mode_combo)

        self.transform_orientation_combo = QComboBox()
        self.transform_orientation_combo.setToolTip("Transform manipulator orientation basis. Parent uses object basis until parent transforms are present in the scene snapshot.")
        self.transform_orientation_combo.addItems(["World", "Object", "Parent"])
        self.transform_orientation_combo.currentTextChanged.connect(self.change_transform_orientation_mode)
        paint_hdr.addWidget(self.transform_orientation_combo)

        self.transform_pivot_combo = QComboBox()
        self.transform_pivot_combo.setToolTip("Transform pivot: object origin, selection center, world origin, or an edited custom pivot (D / Insert).")
        self.transform_pivot_combo.addItems(["Object Pivot", "Selection Center", "World Origin", "Custom Pivot"])
        self.transform_pivot_combo.currentTextChanged.connect(self.configure_transform_pivot)
        paint_hdr.addWidget(self.transform_pivot_combo)
        self.transform_snap_target_combo = QComboBox()
        self.transform_snap_target_combo.setToolTip("Snap target. Maya Move: hold X for Grid, V for Mesh Vertex, or C for Curve. Blender: hold Ctrl for incremental snapping.")
        self.transform_snap_target_combo.addItems(["Snap: Off", "Snap: Increment", "Snap: Grid", "Snap: Mesh Vertex", "Snap: Curve"])
        self.transform_snap_target_combo.currentTextChanged.connect(self.change_transform_snap_target)
        paint_hdr.addWidget(self.transform_snap_target_combo)

        # Medium Preset Dropdown
        self.medium_combo = QComboBox()
        self.medium_combo.addItems(["PaintBrush", "FillBrush", "SprayCan", "Pencil", "Watercolor", "FillBucket", "Eraser"])
        self.medium_combo.currentTextChanged.connect(self.change_brush_medium)
        paint_hdr.addWidget(self.medium_combo)
        self.paint_target_combo = QComboBox()
        self.paint_target_combo.setToolTip("Choose what the brush edits. Deformation maps use blue for upstream and green for fully driven.")
        self.paint_target_combo.addItem("Color", "color")
        self.paint_target_combo.addItem("Skin Output", "skin_output")
        self.paint_target_combo.addItem("Skin Spatial Smooth", "skin_spatial_smooth")
        self.paint_target_combo.addItem("Skin ↔ Simulation", "cloth_skin_simulation")
        self.paint_target_combo.addItem("Cloth Animation Drive", "cloth_animation_drive")
        self.paint_target_combo.addItem("Cloth Max Distance", "cloth_max_distance")
        self.paint_target_combo.addItem("Emission Source", "emission_source")
        self.paint_target_combo.addItem("Jiggle", "jiggle")
        self.paint_target_combo.currentIndexChanged.connect(self.change_paint_target)
        paint_hdr.addWidget(self.paint_target_combo)
        custom_brush_btn = QPushButton("Load Alpha")
        custom_brush_btn.setToolTip("Load a custom brush alpha image. PNG alpha is used when present; grayscale masks also work.")
        custom_brush_btn.clicked.connect(self.load_custom_brush_alpha)
        paint_hdr.addWidget(custom_brush_btn)

        # Brush Size SpinBox
        paint_hdr.addWidget(QLabel("<span style='color:#a0b0c0;'>Size:</span>"))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(1, 300)
        self.size_spin.setValue(self.brush_size)
        self.size_spin.valueChanged.connect(self.change_brush_size)
        paint_hdr.addWidget(self.size_spin)
        paint_hdr.addWidget(QLabel("<span style='color:#a0b0c0;'>Soft:</span>"))
        self.softness_spin = QSpinBox()
        self.softness_spin.setRange(0, 100)
        self.softness_spin.setValue(self.brush_softness)
        self.softness_spin.setToolTip("Brush edge softness. Works on built-in and loaded alpha brushes.")
        self.softness_spin.valueChanged.connect(self.change_brush_softness)
        paint_hdr.addWidget(self.softness_spin)

        # Symmetry Toggle
        self.sym_btn = QPushButton("X-Symmetry")
        self.sym_btn.setCheckable(True)
        self.sym_btn.setChecked(False)
        paint_hdr.addWidget(self.sym_btn)

        self.texture_btn = QPushButton(HEPHAESTUS_SECTION_KILN)
        self.texture_btn.setCheckable(True)
        self.texture_btn.setChecked(True)
        self.texture_btn.setToolTip("Toggle local texture sampling. Use 5 for solid/highlight and 6 for shader mode.")
        self.texture_btn.toggled.connect(self.toggle_texture_display)
        paint_hdr.addWidget(self.texture_btn)

        self.shader_mode_btn = QPushButton("Shader")
        self.shader_mode_btn.setCheckable(True)
        self.shader_mode_btn.setToolTip("6: use source material approximations in the local viewport and request resolved shaded frames.")
        self.shader_mode_btn.toggled.connect(self.toggle_shader_viewport_mode)
        paint_hdr.addWidget(self.shader_mode_btn)

        self.resolved_shaded_btn = QPushButton("Resolved")
        self.resolved_shaded_btn.setCheckable(True)
        self.resolved_shaded_btn.setChecked(bool(getattr(self, "show_resolved_shaded_frames", False)))
        self.resolved_shaded_btn.setToolTip("Request real shaded DCC viewport frames after interaction settles.")
        self.resolved_shaded_btn.toggled.connect(self.toggle_resolved_shaded_frames)
        paint_hdr.addWidget(self.resolved_shaded_btn)

        self.wire_btn = QPushButton("Wire")
        self.wire_btn.setCheckable(True)
        self.wire_btn.setChecked(True)
        self.wire_btn.setToolTip("4: wireframe/highlight view.")
        self.wire_btn.toggled.connect(self.toggle_wireframe_display)
        paint_hdr.addWidget(self.wire_btn)

        bake_btn = QPushButton("Bake PBR")
        bake_btn.setStyleSheet("background-color: #1a2634; color: #16f26a; border: 1px solid #0c7a47;")
        bake_btn.clicked.connect(self.bake_and_sync_textures)
        paint_hdr.addWidget(bake_btn)

        hdr.addStretch(1)
        paint_hdr.addStretch(1)
        def add_dcc_tab(title: str, controls: tuple[QWidget, ...]) -> None:
            content = QWidget(dcc_toolbar_tabs)
            row = QHBoxLayout(content)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            row.setSizeConstraint(QLayout.SetMinimumSize)
            for control in controls:
                hdr.removeWidget(control)
                row.addWidget(control)
            row.addStretch(1)
            content.setMinimumWidth(row.sizeHint().width())
            scroll = QScrollArea(dcc_toolbar_tabs)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(False)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setStyleSheet("QScrollArea { background: transparent; border: 0; } QWidget { background: transparent; }")
            scroll.setWidget(content)
            dcc_toolbar_tabs.addTab(scroll, title)

        add_dcc_tab("Camera", (self.camera_authority_combo, self.use_selected_camera_btn, self.drive_camera_btn))
        add_dcc_tab("Playback", (self.cache_timeline_btn, self.drive_time_btn))
        add_dcc_tab("Constraints", (constraint_btn, flip_constraint_btn))
        # A resizable scroll area only scrolls when its child advertises the
        # real width of the command row. Without this minimum the layout
        # compresses controls into each other before a scrollbar appears.
        dcc_toolbar_widget.setMinimumWidth(hdr.sizeHint().width())
        dcc_toolbar_widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        paint_toolbar_widget.setMinimumWidth(paint_hdr.sizeHint().width())
        paint_toolbar_widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        root.addWidget(toolbar_frame)
        self._mesh_toolbar_frame = toolbar_frame
        self._dcc_toolbar_scroll = dcc_toolbar_tabs
        self._dcc_toolbar_layout = hdr
        self.set_dcc_toolbar_expanded(False)

        # 2. Federated outliner + center 3D orbit/paint canvas.
        self.scene_splitter = QSplitter(Qt.Horizontal, self)
        self.scene_splitter.setChildrenCollapsible(False)
        self.scene_splitter.setStyleSheet("QSplitter::handle { background:#13202c; }")

        self.scene_outliner = QTreeWidget(self)
        self.scene_outliner.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.scene_outliner.setHeaderLabels(["Scene Element", "Type", "State"])
        self.scene_outliner.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.scene_outliner.setMinimumWidth(220)
        self.scene_outliner.setMaximumWidth(420)
        self.scene_outliner.setAlternatingRowColors(True)
        self.scene_outliner.setStyleSheet(
            "QTreeWidget { background:#071018; alternate-background-color:#091722; color:#d7f7ff; border-right:1px solid #1a2938; } "
            "QTreeWidget::item { min-height:20px; } "
            "QTreeWidget::item:selected { background:#12324a; color:#16f26a; } "
            "QHeaderView::section { background:#0b1118; color:#9cc7d8; border:0; padding:4px; }"
        )
        self.scene_outliner.itemSelectionChanged.connect(self.on_scene_outliner_selection_changed)
        self.scene_outliner.itemChanged.connect(self.on_scene_outliner_item_changed)
        self.scene_outliner.itemExpanded.connect(self.on_scene_outliner_item_expanded)
        self.scene_outliner.setContextMenuPolicy(Qt.CustomContextMenu)
        self.scene_outliner.customContextMenuRequested.connect(self.show_scene_outliner_context_menu)
        # The outliner moves into its own dock. Its child can still send
        # events after Qt has deleted the tree during tab teardown.
        self._outliner_viewport = self.scene_outliner.viewport()
        self.scene_outliner.installEventFilter(self)
        self._outliner_viewport.installEventFilter(self)
        left_panel = QWidget(self)
        self.scene_left_panel = left_panel
        left_panel_layout = QVBoxLayout(left_panel)
        left_panel_layout.setContentsMargins(0, 0, 0, 0)
        left_panel_layout.setSpacing(0)
        self.scene_outliner_filter = QLineEdit(left_panel)
        self.scene_outliner_filter.setPlaceholderText("Find scene elements…")
        self.scene_outliner_filter.setClearButtonEnabled(True)
        self.scene_outliner_filter.setToolTip("Filter by name, type, state, or source path. Matching parents stay visible.")
        self.outliner_filter_timer = QTimer(self)
        self.outliner_filter_timer.setSingleShot(True)
        self.outliner_filter_timer.setInterval(120)
        self.outliner_filter_timer.timeout.connect(self.filter_scene_outliner)
        self.scene_outliner_filter.textChanged.connect(lambda _text: self.outliner_filter_timer.start())
        left_panel_layout.addWidget(self.scene_outliner_filter)
        left_panel_layout.addWidget(self.scene_outliner, 1)

        self.instance_details_panel = QFrame(self)
        self.instance_details_panel.setMinimumHeight(190)
        self.instance_details_panel.setMaximumHeight(320)
        self.instance_details_panel.setStyleSheet(
            "QFrame { background:#071018; border-top:1px solid #1a2938; border-right:1px solid #1a2938; } "
            "QLabel { color:#d7f7ff; font-size:11px; } "
            "QPushButton { background:#162432; color:#16f26a; border:1px solid #0c7a47; border-radius:4px; padding:3px 6px; font-weight:bold; }"
        )
        panel_layout = QVBoxLayout(self.instance_details_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        self.instance_details_scroll = QScrollArea(self.instance_details_panel)
        self.instance_details_scroll.setWidgetResizable(True)
        self.instance_details_scroll.setFrameShape(QFrame.NoFrame)
        self.instance_details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.instance_details_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        details_content = QWidget(self.instance_details_scroll)
        details_layout = QVBoxLayout(details_content)
        details_layout.setContentsMargins(8, 7, 8, 7)
        details_layout.setSpacing(5)
        self.instance_details_scroll.setWidget(details_content)
        panel_layout.addWidget(self.instance_details_scroll)
        self.instance_title_label = QLabel("Instance Details")
        self.instance_title_label.setStyleSheet("color:#16f26a; font-weight:bold;")
        details_layout.addWidget(self.instance_title_label)
        self.instance_source_label = QLabel("Source: none")
        self.instance_mesh_label = QLabel("Mesh: none")
        self.instance_material_label = QLabel("Material: none")
        self.instance_texture_label = QLabel("Textures: none")
        self.instance_context_label = QLabel("Context: none")
        for label in (self.instance_source_label, self.instance_mesh_label, self.instance_material_label, self.instance_texture_label, self.instance_context_label):
            label.setWordWrap(True)
            details_layout.addWidget(label)
        transform_label = QLabel("Transform Channels")
        transform_label.setStyleSheet("color:#a0d8ff; font-weight:bold;")
        details_layout.addWidget(transform_label)
        transform_grid = QGridLayout()
        transform_grid.setContentsMargins(0, 0, 0, 0)
        transform_grid.setSpacing(4)
        for column, axis in enumerate(("X", "Y", "Z"), 1):
            heading = QLabel(axis)
            heading.setAlignment(Qt.AlignCenter)
            transform_grid.addWidget(heading, 0, column)
        self.instance_transform_channels = {}
        for row, (group, label, default, minimum, maximum) in enumerate((
            ("translation", "Move", 0.0, -100000000.0, 100000000.0),
            ("rotation", "Rotate", 0.0, -1000000.0, 1000000.0),
            ("scale", "Scale", 1.0, 0.001, 1000000.0),
        ), 1):
            transform_grid.addWidget(QLabel(label), row, 0)
            controls = []
            for column in range(1, 4):
                control = QDoubleSpinBox(details_content)
                control.setDecimals(4)
                control.setRange(minimum, maximum)
                control.setValue(default)
                control.setKeyboardTracking(False)
                control.setSingleStep(0.1 if group != "rotation" else 1.0)
                control.setEnabled(False)
                control.editingFinished.connect(
                    lambda channel=group: self.commit_instance_transform_channels(channel)
                )
                transform_grid.addWidget(control, row, column)
                controls.append(control)
            self.instance_transform_channels[group] = controls
        details_layout.addLayout(transform_grid)
        self.instance_visibility_section_btn = QPushButton("Visibility >")
        self.instance_visibility_section_btn.setCheckable(True)
        self.instance_visibility_section_btn.setToolTip("Show visibility controls for the selected scene proxy.")
        self.instance_visibility_section_btn.toggled.connect(self.set_instance_visibility_section_open)
        details_layout.addWidget(self.instance_visibility_section_btn)
        self.instance_visibility_section = QWidget(details_content)
        visibility_layout = QVBoxLayout(self.instance_visibility_section)
        visibility_layout.setContentsMargins(0, 0, 0, 0)
        visibility_layout.setSpacing(4)
        self.instance_visible_checkbox = QCheckBox("Visible in TC viewport")
        self.instance_visible_checkbox.setStyleSheet("color:#a0d8ff;")
        self.instance_visible_checkbox.toggled.connect(self.set_selected_proxy_visibility)
        visibility_layout.addWidget(self.instance_visible_checkbox)
        action_buttons = QGridLayout()
        action_buttons.setSpacing(4)
        self.instance_visibility_btn = QPushButton("Hide")
        self.instance_visibility_btn.setToolTip("Show or hide the selected scene proxy in the Tech Connector viewport.")
        self.instance_visibility_btn.clicked.connect(self.toggle_selected_proxy_visibility)
        action_buttons.addWidget(self.instance_visibility_btn, 0, 0)
        self.instance_show_only_btn = QPushButton("Show Only")
        self.instance_show_only_btn.setToolTip("Hide all other scene elements and keep the selected proxy visible.")
        self.instance_show_only_btn.clicked.connect(self.show_only_selected_proxy)
        action_buttons.addWidget(self.instance_show_only_btn, 0, 1)
        self.instance_show_all_btn = QPushButton("Show All")
        self.instance_show_all_btn.setToolTip("Restore visibility for every retained scene element.")
        self.instance_show_all_btn.clicked.connect(self.show_all_scene_proxies)
        action_buttons.addWidget(self.instance_show_all_btn, 1, 0)
        self.instance_context_btn = QPushButton("Actions")
        self.instance_context_btn.setToolTip("Show DCC-specific actions for the selected proxy.")
        self.instance_context_btn.clicked.connect(self.show_selected_proxy_actions_menu)
        action_buttons.addWidget(self.instance_context_btn, 1, 1)
        visibility_layout.addLayout(action_buttons)
        self.instance_visibility_section.setVisible(False)
        details_layout.addWidget(self.instance_visibility_section)
        texture_buttons = QGridLayout()
        texture_buttons.setSpacing(4)
        bind_base_btn = QPushButton("Bind Base / Media")
        bind_base_btn.setToolTip("Apply a still image, animated GIF/APNG, or video as the selected proxy's base-color texture.")
        bind_base_btn.clicked.connect(lambda: self.bind_texture_to_selected_proxy("base_color"))
        texture_buttons.addWidget(bind_base_btn, 0, 0, 1, 2)
        bind_normal_btn = QPushButton("Bind Normal")
        bind_normal_btn.setToolTip("Apply a still or animated source as the selected proxy's normal texture.")
        bind_normal_btn.clicked.connect(lambda: self.bind_texture_to_selected_proxy("normal"))
        texture_buttons.addWidget(bind_normal_btn, 1, 0)
        bind_roughness_btn = QPushButton("Bind Rough")
        bind_roughness_btn.setToolTip("Apply a still or animated source as the selected proxy's roughness texture.")
        bind_roughness_btn.clicked.connect(lambda: self.bind_texture_to_selected_proxy("roughness"))
        texture_buttons.addWidget(bind_roughness_btn, 1, 1)
        media_settings_btn = QPushButton("Playback")
        media_settings_btn.setToolTip("Edit looping, autoplay, speed, trim, and timeline synchronization for animated texture sources.")
        media_settings_btn.clicked.connect(self.edit_selected_proxy_media_playback)
        texture_buttons.addWidget(media_settings_btn, 2, 0)
        shader_preset_btn = QPushButton("Procedural")
        shader_preset_btn.setToolTip("Apply an editable procedural shader preset such as a ramp, fractal marble, lava, Voronoi cells, or water ripples.")
        shader_preset_btn.clicked.connect(self.apply_selected_proxy_procedural_shader_preset)
        texture_buttons.addWidget(shader_preset_btn, 2, 1)
        details_layout.addLayout(texture_buttons)
        left_panel_layout.addWidget(self.instance_details_panel)
        self.scene_splitter.addWidget(left_panel)

        # Center 3D Orbit & Paint Canvas (Fills remaining viewport space)
        self.viewport_stack = QWidget(self.scene_splitter)
        viewport_stack_layout = QStackedLayout(self.viewport_stack)
        viewport_stack_layout.setContentsMargins(0, 0, 0, 0)
        viewport_stack_layout.setStackingMode(QStackedLayout.StackingMode.StackAll)
        self.gpu_viewport = None
        self.gpu_viewport_enabled = os.environ.get("TECH_CONNECTOR_GPU_VIEWPORT", "1").strip().lower() not in {"0", "false", "off"}
        self._gpu_viewport_recreate_after_reparent = False
        self._initial_gpu_install_scheduled = False
        self.dcc_viewport_stream = None
        self._dcc_stream_frame = QImage()
        self._dcc_stream_provider = ""
        stream_env = os.environ.get("TECH_CONNECTOR_DCC_VIEWPORT_STREAM", "1").strip().lower()
        offscreen_platform = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
        if stream_env in {"0", "false", "off"} or offscreen_platform:
            self._dcc_stream_status = "DCC window streaming disabled for this session."
        else:
            try:
                from tech_connector.game_engine.integration.dcc_viewport_stream import DccViewportStream

                self.dcc_viewport_stream = DccViewportStream(self, max_fps=30.0)
                self.dcc_viewport_stream.frame_ready.connect(self.on_dcc_viewport_stream_frame)
                self.dcc_viewport_stream.status_changed.connect(self.on_dcc_viewport_stream_status)
            except Exception as exc:
                self._dcc_stream_status = f"DCC window streaming unavailable: {exc}"
        self.canvas = ThreeDMeshCanvas(self.viewport_stack, viewport_owner=self)
        self.canvas.setAttribute(Qt.WA_TranslucentBackground, True)
        self.canvas.setAttribute(Qt.WA_NoSystemBackground, True)
        self.canvas.setAutoFillBackground(False)
        viewport_stack_layout.addWidget(self.canvas)
        # StackAll still uses the current widget for z order. Keep the
        # transparent interaction canvas above the Qt Quick scene so its
        # selection and transform handles remain visible and clickable.
        viewport_stack_layout.setCurrentWidget(self.canvas)
        self.canvas.raise_()
        self.scene_splitter.addWidget(self.viewport_stack)
        self.scene_splitter.setSizes([260, 1200])
        root.addWidget(self.scene_splitter, 1)

        self.viewport_status_label = QLabel("Ready")
        self.viewport_status_label.setMinimumHeight(24)
        self.viewport_status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        set_ui_role(self.viewport_status_label, "muted")
        root.addWidget(self.viewport_status_label)
        self.scene_load_progress = QProgressBar(self)
        self.scene_load_progress.setRange(0, 100)
        self.scene_load_progress.setValue(0)
        self.scene_load_progress.setTextVisible(True)
        self.scene_load_progress.setFormat("Opening scene… %p%")
        self.scene_load_progress.setAccessibleName("Scene loading progress")
        self.scene_load_progress.hide()
        self.scene_task_cancel_btn = QPushButton("Cancel", self)
        self.scene_task_cancel_btn.setAccessibleName("Cancel scene task")
        self.scene_task_cancel_btn.clicked.connect(self.cancel_tc_scene_conversion)
        self.scene_task_cancel_btn.hide()
        scene_task_row = QHBoxLayout()
        scene_task_row.setContentsMargins(0, 0, 0, 0)
        scene_task_row.addWidget(self.scene_load_progress, 1)
        scene_task_row.addWidget(self.scene_task_cancel_btn)
        root.addLayout(scene_task_row)

        # 3. Bottom 3D Animation Scrubber & Timeline Bar (FPS, Keyframes, Playback, Onion Skinning)
        from tech_connector.ui.game_engine.animation_timeline import AnimationFrameSequence, AnimationTimelineBar
        self.anim_timeline = AnimationTimelineBar(AnimationFrameSequence(), parent=self)
        self.anim_timeline.setVisible(True)
        self.anim_timeline.frame_changed.connect(self.on_timeline_frame_changed)
        self.anim_timeline.playback_toggled.connect(self.on_media_playback_toggled)
        root.addWidget(self.anim_timeline)
        self.undo_shortcut = QShortcut(QKeySequence.Undo, self)
        self.undo_shortcut.activated.connect(self.undo_viewer_action)
        self.redo_shortcut = QShortcut(QKeySequence.Redo, self)
        self.redo_shortcut.activated.connect(self.redo_viewer_action)
        self.syncsketch_markup_shortcut = QShortcut(QKeySequence("Ctrl+M"), self)
        self.syncsketch_markup_shortcut.activated.connect(self.toggle_syncsketch_markup_mode)
        self.clear_syncsketch_markup_shortcut = QShortcut(QKeySequence("Ctrl+Shift+M"), self)
        self.clear_syncsketch_markup_shortcut.activated.connect(self.clear_all_syncsketch_markups)
        # Outliner selection keeps keyboard focus; the canvas handles its own keys.
        self._outliner_tool_shortcuts = []
        for sequence, callback in (
            ("Q", lambda: self.set_viewport_interaction_mode("Selection")),
            ("W", lambda: self.set_viewport_interaction_mode("Translate")),
            ("E", lambda: self.set_viewport_interaction_mode("Rotate")),
            ("S", lambda: self.set_viewport_interaction_mode("Scale")),
            ("K", self.key_selected_scene_element),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self.scene_outliner)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self._outliner_tool_shortcuts.append(shortcut)
        self._standard_viewport_shortcuts = []

        def bind_viewport_shortcut(sequence, callback) -> None:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self._standard_viewport_shortcuts.append(shortcut)

        def save_scene() -> None:
            path = str(getattr(self, "_federated_scene_path", "") or "")
            self._save_federated_scene_to_path(path) if path else self.save_federated_scene_dialog()

        def rename_actor() -> None:
            proxy = getattr(self, "_selected_scene_proxy", None)
            if not isinstance(proxy, (dict, SceneProxyInstance)) or str(proxy.get("provider_id") or "") != "tech_connector":
                return
            value, accepted = QInputDialog.getText(
                self, "Rename Actor", "Name", text=str(proxy.get("name") or "Actor")
            )
            if accepted and value.strip():
                self.rename_selected_level_actor(value)

        bind_viewport_shortcut(QKeySequence.Save, save_scene)
        bind_viewport_shortcut("4", lambda: self.set_viewport_display_preset("wireframe"))
        bind_viewport_shortcut("5", lambda: self.set_viewport_display_preset("shaded"))
        bind_viewport_shortcut("6", lambda: self.set_viewport_display_preset("textured"))
        bind_viewport_shortcut("Ctrl+D", self.duplicate_selected_level_actors)
        bind_viewport_shortcut(QKeySequence.Delete, self.delete_selected_level_actors)
        bind_viewport_shortcut("F2", rename_actor)
        self.refresh_palette_swatches()
        # GPU creation and the first scene upload are started by showEvent so
        # construction never creates a hidden native render surface.

    def _finish_initial_gpu_viewport_install(self) -> None:
        """Attach Quick 3D only after Garden is visible in its final window."""
        self._initial_gpu_install_scheduled = False
        if not self.isVisible() or bool(getattr(self, "_viewport_rendering_suspended", False)):
            return
        live = getattr(self, "live_game_viewport", None)
        if live is not None and live.uses_player_surface():
            # Quick 3D is still needed for other editing modes. Postpone
            # creating and filling the second GPU scene until the first use.
            self._gpu_install_deferred = True
            return
        self._gpu_install_deferred = False
        if self._install_gpu_viewport():
            # This callback already runs on the first visible event turn.
            # Deferring upload again makes the CPU draw the entire level
            # before Quick 3D has geometry, stalling the native player launch.
            if getattr(getattr(self, "live_game_viewport", None), "enabled", False) and self.gpu_viewport.ready:
                self.sync_gpu_viewport(full=True)
                return
            QTimer.singleShot(0, lambda: self.sync_gpu_viewport(full=True))

    def _install_gpu_viewport(self) -> bool:
        """Create a fresh Quick 3D surface under the current top-level window."""
        if not getattr(self, "gpu_viewport_enabled", False):
            return False
        if getattr(self, "gpu_viewport", None) is not None:
            return True
        viewport_stack = getattr(self, "viewport_stack", None)
        if viewport_stack is None:
            return False
        try:
            from tech_connector.ui.three_d_gpu_viewport import ThreeDGpuViewport

            gpu = ThreeDGpuViewport(viewport_stack)
            gpu.backend_failed.connect(self.on_gpu_viewport_failed)
            gpu.editor_selection_requested.connect(self.select_gpu_editor_actor)
            gpu.editor_multi_selection_requested.connect(self.select_gpu_editor_actors)
            gpu.editor_transform_requested.connect(self.apply_gpu_editor_transform)
            gpu.editor_action_requested.connect(self.handle_gpu_editor_action)
            layout = viewport_stack.layout()
            canvas = getattr(self, "canvas", None)
            if canvas is not None and hasattr(layout, "insertWidget"):
                layout.insertWidget(0, gpu)
                layout.setCurrentWidget(canvas)
                canvas.raise_()
            else:
                layout.addWidget(gpu)
            self.gpu_viewport = gpu
            return True
        except Exception as exc:
            self.gpu_viewport_enabled = False
            self._gpu_viewport_error = str(exc)
            self.gpu_viewport = None
            return False

    def prepare_gpu_viewport_for_reparent(self) -> None:
        """Destroy Quick 3D before its QWidget ancestry changes windows."""
        gpu = getattr(self, "gpu_viewport", None)
        self._gpu_viewport_recreate_after_reparent = bool(
            getattr(self, "gpu_viewport_enabled", False)
            and (
                gpu is not None
                or bool(getattr(self, "_initial_gpu_install_scheduled", False))
            )
        )
        if gpu is None:
            return
        fly_timer = getattr(gpu, "_fly_timer", None)
        if fly_timer is not None:
            fly_timer.stop()
        gpu.setUpdatesEnabled(False)
        gpu.hide()
        try:
            quick_window = gpu.quickWindow()
            if quick_window is not None:
                quick_window.setPersistentGraphics(False)
                quick_window.setPersistentSceneGraph(False)
                quick_window.releaseResources()
        except (AttributeError, RuntimeError):
            pass
        try:
            gpu.setSource(QUrl())
        except RuntimeError:
            pass
        layout = getattr(self, "viewport_stack", None)
        layout = layout.layout() if layout is not None else None
        if layout is not None:
            layout.removeWidget(gpu)
        self.gpu_viewport = None
        gpu.deleteLater()
        # A live QQuickWidget cannot safely cross top-level windows. Complete
        # native scene-graph destruction before the parent hierarchy moves.
        QApplication.sendPostedEvents(gpu, QEvent.DeferredDelete)

    def restore_gpu_viewport_after_reparent(self) -> None:
        recreate = bool(getattr(self, "_gpu_viewport_recreate_after_reparent", False))
        self._gpu_viewport_recreate_after_reparent = False
        if not recreate or not self._install_gpu_viewport():
            return
        QTimer.singleShot(0, lambda: self.sync_gpu_viewport(full=True))

    def _apply_accessibility_metadata(self) -> None:
        """Give keyboard and assistive-technology users stable control names."""
        self.setAccessibleName("Tech Connector 3D scene editor")
        explicit_names = {
            "canvas": "3D scene viewport",
            "dcc_scene_provider_combo": "DCC scene provider",
            "viewer_coord_combo": "Viewport coordinate system",
            "camera_authority_combo": "Camera authority",
            "shot_take_combo": "Shot and take profile",
            "gizmo_mode_combo": "Viewport interaction mode",
            "medium_combo": "Paint medium",
            "paint_target_combo": "Paint target",
            "scene_outliner": "Scene hierarchy",
            "scene_outliner_filter": "Filter scene hierarchy",
            "instance_details_panel": "Selected object properties",
            "viewport_status_label": "Viewport status",
            "anim_timeline": "Animation timeline",
        }
        for attribute, accessible_name in explicit_names.items():
            control = getattr(self, attribute, None)
            if control is not None:
                control.setAccessibleName(accessible_name)
        for control in self.findChildren(QWidget):
            if not control.accessibleName():
                text_method = getattr(control, "text", None)
                label = str(text_method() if callable(text_method) else "").replace("&", "").strip()
                if label:
                    control.setAccessibleName(label)
            if not control.accessibleDescription() and control.toolTip():
                control.setAccessibleDescription(control.toolTip())
        self.gizmo_mode_combo.setAccessibleDescription(
            "Choose object, paint, transform, vertex, edge, or face interaction. Shortcuts: Q Select, P Paint, "
            "W Move, E Rotate, S Scale, K Key selected, F Frame, H Hide, Shift+H Isolate, Ctrl+H Show All, "
            "F8 Vertex, F9 Edge, F10 Face, Ctrl+D Duplicate, F2 Rename, Delete Remove."
        )
        tab_controls = [
            getattr(self, name, None) for name in (
                "scene_menu_btn", "dcc_scene_provider_combo", "viewer_coord_combo",
                "live_dcc_refresh_btn", "cache_timeline_btn", "camera_authority_combo",
                "use_selected_camera_btn", "drive_camera_btn", "drive_time_btn",
                "gizmo_mode_combo", "medium_combo", "paint_target_combo", "canvas", "anim_timeline",
            )
        ]
        tab_controls = [control for control in tab_controls if isinstance(control, QWidget)]
        for first, second in zip(tab_controls, tab_controls[1:]):
            QWidget.setTabOrder(first, second)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        splitter = getattr(self, "scene_splitter", None)
        if splitter is None:
            return
        sizes = splitter.sizes()
        if len(sizes) < 2:
            return
        left_panel = getattr(self, "scene_left_panel", None)
        if event.size().width() < 760 and left_panel is not None and not left_panel.isHidden():
            self._compact_scene_panel_auto = True
            left_panel.hide()
        elif event.size().width() >= 760 and self._compact_scene_panel_auto:
            self._compact_scene_panel_auto = False
            if left_panel is not None:
                left_panel.show()
            splitter.setSizes([260, max(1, event.size().width() - 260)])

    def pick_primary_color(self):
        from PySide6.QtWidgets import QColorDialog
        c = QColorDialog.getColor(self.primary_color, self, "Select 3D Paint Color")
        if c.isValid():
            self.apply_primary_color(c)

    def apply_primary_color(self, color: QColor) -> None:
        if not color.isValid():
            return
        self.primary_color = QColor(color)
        if getattr(self, "active_brush_name", "") != "Eraser":
            self._last_paint_color = QColor(color)
            self.color_btn.setText("Color")
            self.color_btn.setStyleSheet(f"background-color: {color.name()}; color: #000000; font-weight: bold;")
        self.canvas.update()

    def start_desktop_color_pick(self) -> None:
        if getattr(self, "_desktop_color_sampler", None) is not None:
            self._desktop_color_sampler.close()
        sampler = DesktopColorSamplerOverlay(None)
        sampler.color_picked.connect(self.on_desktop_color_picked)
        sampler.canceled.connect(lambda: self.viewport_status_label.setText("Screen color pick canceled."))
        self._desktop_color_sampler = sampler
        self.viewport_status_label.setText("Pick a color from anywhere on screen.")
        sampler.show()
        sampler.activateWindow()
        sampler.raise_()

    def on_desktop_color_picked(self, color: QColor) -> None:
        self.apply_primary_color(color)
        self.viewport_status_label.setText(f"Picked screen color {color.name().upper()}.")

    def open_rigging_workspace(self) -> None:
        try:
            from maya_tools.Rigging.mocap.hik_ui import launch_hik_ui

            def selected_rig_nodes() -> list[str]:
                tree = getattr(self, "scene_outliner", None)
                items = list(tree.selectedItems()) if tree is not None else []
                current = tree.currentItem() if tree is not None else None
                if current in items:
                    items = [item for item in items if item is not current] + [current]
                selected_ids = []
                for item in items:
                    data = self._scene_outliner_item_data(item)
                    kind = str(data.get("kind") or "")
                    if kind == "rig_joint":
                        value = data.get("joint_id")
                    elif kind == "rig_node":
                        value = data.get("node_id")
                    elif kind == "object":
                        proxy = data.get("proxy") or {}
                        getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
                        value = getter("native_id", "") or getter("mesh_id", "") or getter("key", "") or getter("name", "")
                    else:
                        value = ""
                    if value and str(value) not in selected_ids:
                        selected_ids.append(str(value))
                return selected_ids

            # The launcher owns the live dialog and releases it on destruction.
            # A second strong reference here would retain its retired Qt wrappers.
            launch_hik_ui(
                parent=self,
                graph=self.editable_rig_graph,
                selection_provider=selected_rig_nodes,
                undo_callback=self.push_rig_undo_state,
                refresh_callback=self.refresh_scene_outliner,
            )
        except Exception as exc:
            QMessageBox.warning(self, "HIK & Rig Builder unavailable", str(exc))

    def _active_scene_command_target_payload(self, *, component_type: str = "object") -> dict[str, Any]:
        selected = getattr(self, "_selected_scene_proxy", None)
        if selected is not None:
            getter = selected.get if hasattr(selected, "get") else lambda key, default=None: getattr(selected, key, default)
            return {
                "provider": str(getter("provider_id", getter("provider", "tech_connector")) or "tech_connector"),
                "native_id": str(getter("native_id", getter("name", "")) or ""),
                "source_key": str(getter("source_key", "") or ""),
                "object_type": str(getter("object_type", getter("type", "mesh")) or "mesh"),
                "component_type": component_type,
                "components": (),
                "metadata": {
                    "name": str(getter("name", "") or getter("native_id", "")),
                    "representation": str(getter("representation", "") or ""),
                },
            }
        mesh_name = str(getattr(getattr(self, "mesh", None), "name", "") or "TC_Local_Mesh")
        return {
            "provider": "tech_connector",
            "native_id": mesh_name,
            "source_key": f"tech_connector:{mesh_name}",
            "object_type": "mesh",
            "component_type": component_type,
            "components": (),
            "metadata": {"name": mesh_name, "representation": "local_mesh"},
        }

    def set_viewer_visual_style(self, visual_style: str) -> dict[str, Any]:
        presentation = getattr(getattr(self, "game_experience_profile", None), "presentation", None)
        world_layout = getattr(presentation, "dimensionality", "3d")
        result = self.execute_adaptive_scene_command(
            "gameplay.set_visual_style",
            {"style": str(visual_style), "world_layout": world_layout, "force_local": True},
        )
        self._sync_viewer_visual_actions()
        self._resolved_shaded_status = str(result.get("message") or "Visual style updated.")
        self.update_viewport_status()
        return result

    def set_viewer_world_layout(self, world_layout: str) -> dict[str, Any]:
        presentation = getattr(getattr(self, "game_experience_profile", None), "presentation", None)
        if presentation is None:
            result = self.execute_adaptive_scene_command(
                "gameplay.set_visual_style",
                {"style": "stylized_pbr", "world_layout": str(world_layout), "force_local": True},
            )
        else:
            result = self.execute_adaptive_scene_command(
                "gameplay.update_visual_setting",
                {"setting": "world_layout", "value": str(world_layout), "force_local": True},
            )
        self._sync_viewer_visual_actions()
        self._resolved_shaded_status = str(result.get("message") or "World layout updated.")
        self.update_viewport_status()
        return result

    def update_viewer_visual_setting(self, setting: str, value: Any) -> dict[str, Any]:
        presentation = getattr(getattr(self, "game_experience_profile", None), "presentation", None)
        if presentation is None:
            result = self.execute_adaptive_scene_command(
                "gameplay.set_visual_style",
                {"style": "stylized_pbr", "world_layout": "3d", str(setting): value, "force_local": True},
            )
        else:
            result = self.execute_adaptive_scene_command(
                "gameplay.update_visual_setting",
                {"setting": str(setting), "value": value, "force_local": True},
            )
        self._sync_viewer_visual_actions()
        self._resolved_shaded_status = str(result.get("message") or "Visual setting updated.")
        self.update_viewport_status()
        return result

    def explain_viewer_visual_settings(self) -> dict[str, Any]:
        if getattr(getattr(self, "game_experience_profile", None), "presentation", None) is None:
            self.set_viewer_visual_style("stylized_pbr")
        result = self.execute_adaptive_scene_command(
            "gameplay.explain_visual_settings", {"force_local": True}
        )
        self._resolved_shaded_status = str(result.get("message") or "Visual settings ready.")
        self.update_viewport_status()
        return result

    def preview_viewer_visual_plan(self) -> dict[str, Any]:
        if getattr(getattr(self, "game_experience_profile", None), "presentation", None) is None:
            self.set_viewer_visual_style("stylized_pbr")
        result = self.execute_adaptive_scene_command(
            "gameplay.preview_visual_plan",
            {"target": "desktop", "viewport_size": [max(1, self.width()), max(1, self.height())], "force_local": True},
        )
        self._resolved_shaded_status = str(result.get("message") or "Visual plan ready.")
        self.update_viewport_status()
        return result

    def _sync_viewer_visual_actions(self) -> None:
        presentation = getattr(getattr(self, "game_experience_profile", None), "presentation", None)
        action = getattr(self, "pixel_perfect_action", None)
        if action is not None:
            enabled = bool(
                presentation is not None
                and presentation.resolution.pixel_snap
                and presentation.resolution.integer_scaling
            )
            action.blockSignals(True)
            action.setChecked(enabled)
            action.blockSignals(False)
        button = getattr(self, "look_btn", None)
        if button is not None:
            from tech_connector.game_engine.authoring.presentation_profile_service import VISUAL_STYLE_LABELS

            button.setToolTip(
                "Choose visual style and world layout without changing gameplay or simulation."
                if presentation is None
                else f"{VISUAL_STYLE_LABELS.get(presentation.visual_style, presentation.visual_style)} / {presentation.dimensionality.upper()}; gameplay and simulation unchanged."
            )
        if getattr(self, "gpu_viewport", None) is not None:
            self.sync_gpu_viewport(full=False)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def execute_adaptive_scene_command(self, command: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        revision_before = self._scene_lifecycle.revision
        result = self._execute_adaptive_scene_command_impl(command, payload)
        return finalize_adaptive_command(self._scene_lifecycle, command, result, revision_before)

    def _execute_adaptive_scene_command_impl(self, command: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        from tech_connector.game_engine.integration.adaptive_scene_command_service import resolve_adaptive_scene_command

        payload = dict(payload or {})
        target = self._active_scene_command_target_payload(component_type=str(payload.get("component_type") or "object"))
        if payload.pop("force_local", False):
            target.update({"provider": "tech_connector", "native_id": str(getattr(self.mesh, "name", "TC_Local_Mesh"))})
        fallback_route = {
            "command": {"key": str(command)},
            "target": dict(target),
            "host": "tech_connector",
            "execution_mode": "tc_native",
            "status": "unresolved",
            "callable": "",
            "script": "",
            "required_payload": dict(payload),
            "validation": [],
            "fallback": "Adaptive command execution is temporarily unavailable.",
            "notes": [],
        }
        route = dict(fallback_route)
        try:
            route = resolve_adaptive_scene_command(command, target, payload).to_dict()
            if route["host"] != "tech_connector":
                return {
                    **route,
                    "executed": False,
                    "message": "Command resolved to the selected bridge target; execution remains with that host bridge.",
                }
            if command in {"scene.convert_to_tc", "scene.convert_selection_to_tc"}:
                result = self._execute_tc_scene_conversion_command(command, {**route.get("required_payload", {}), **payload})
                return {**route, **result, "executed": True}
            if command in {
                "scene.compose_usd",
                "scene.inspect_usd_composition",
                "scene.set_usd_variant",
                "scene.set_usd_payload",
                "scene.set_usd_override",
            }:
                result = self._execute_tc_usd_composition_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("animation."):
                result = self._execute_tc_animation_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("simulation."):
                result = self._execute_tc_simulation_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("procedural."):
                result = self._execute_tc_procedural_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("engine."):
                result = self._execute_tc_engine_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("characters.") or str(command).startswith("narrative."):
                result = self._execute_tc_character_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("world_ai.") or str(command).startswith("gameplay."):
                result = self._execute_tc_world_intelligence_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("deformation."):
                result = self._execute_tc_deformation_command(command, payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("skinning."):
                result = self._execute_tc_skinning_command(command, payload)
                return {**route, **result, "executed": True}
            if command in {"rigging.constrain_to_mesh", "rigging.constrain_to_normal"}:
                result = self._execute_tc_surface_constraint_command(command, payload)
                return {**route, **result, "executed": True}
            if command == "rigging.create_mechanical_ik":
                result = self._execute_tc_mechanical_rig_command(payload)
                return {**route, **result, "executed": True}
            if command == "rigging.create_quadruped_leg_ik":
                result = self._execute_tc_quadruped_leg_command(payload)
                return {**route, **result, "executed": True}
            if str(command).startswith("rigging."):
                result = self._execute_tc_rigging_command(command, payload)
                return {**route, **result, "executed": True}
            if not str(command).startswith("modeling."):
                return {**route, "executed": False, "message": "This native command is routable but has no live Viewer executor yet."}
            result = self._execute_tc_modeling_command(command, payload)
            return {**route, **result, "executed": True}
        except Exception as exc:
            return {**route, "executed": False, "message": str(exc) if str(exc) else "Adaptive command failed."}

    def _execute_tc_rigging_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.integration.rigging_host_adapter_service import create_rigging_adapter
        from tech_connector.game_engine.authoring.rigging_workspace_service import RiggingWorkspaceController

        if command == "rigging.create_joint":
            name = str(payload.get("name") or payload.get("joint_name") or "Joint")
            parent_id = str(payload.get("parent_id") or payload.get("parent") or "")
            local_matrix = payload.get("local_matrix")
            self.push_rig_undo_state("Create Joint")
            try:
                joint_id = self.editable_rig_graph.add_joint(
                    name,
                    parent_id=parent_id,
                    local_matrix=list(local_matrix) if local_matrix is not None else None,
                    joint_id=str(payload.get("joint_id") or "") or None,
                )
            except Exception:
                if getattr(self, "_viewer_undo_stack", None):
                    self._viewer_undo_stack.pop()
                raise
            self.refresh_scene_outliner()
            return {"joint_id": joint_id, "created_ids": [joint_id], "message": f"Created joint {joint_id}."}

        operation_payload: dict[str, Any]
        capability: str
        if command == "rigging.parent_constraint":
            capability = "rig.create_constraint"
            drivers = payload.get("drivers") or payload.get("source_ids") or ([payload.get("driver")] if payload.get("driver") else [])
            operation_payload = {
                "type": "parent",
                "drivers": list(drivers),
                "driven": str(payload.get("driven") or payload.get("target_id") or ""),
                "axes": list(payload.get("axes") or ("x", "y", "z")),
                "offset": bool(payload.get("maintain_offset", payload.get("offset", True))),
            }
        elif command == "rigging.create_ik_handle":
            solver = str(payload.get("solver") or payload.get("solver_type") or "rp").lower()
            if solver not in {"rp", "rotate_plane", "two_bone", "ikrp"}:
                raise ValueError("TC-native adaptive IK currently requires an RP/two-bone solver; use the specialized ribbon, motion-path, or quadruped command for those solvers.")
            capability = "rig.create_ik_fk_limb"
            operation_payload = {
                "start": str(payload.get("start") or payload.get("start_joint") or ""),
                "mid": str(payload.get("mid") or payload.get("mid_joint") or ""),
                "end": str(payload.get("end") or payload.get("end_joint") or ""),
                "target": str(payload.get("target") or payload.get("target_node") or ""),
                "pole": str(payload.get("pole") or payload.get("pole_node") or ""),
                "module": str(payload.get("module") or "ik_limb"),
                "blend": float(payload.get("blend", 1.0)),
            }
        elif command == "rigging.create_ribbon_ik":
            capability = "rig.create_ribbon"
            operation_payload = {
                "joint_chain": list(payload.get("joint_chain") or payload.get("joints") or ()),
                "width": float(payload.get("width", 1.0)),
                "up_vector": list(payload.get("up_vector") or (0.0, 1.0, 0.0)),
            }
        elif command == "rigging.create_motion_path_ik":
            capability = "rig.create_motion_path"
            operation_payload = {
                "target": str(payload.get("target") or ""),
                "curve": payload.get("curve") or payload.get("control_points") or [],
                "parameter": float(payload.get("parameter", 0.0)),
                "follow": bool(payload.get("follow", True)),
                "closed": bool(payload.get("closed", False)),
            }
        elif command == "rigging.create_pose_reader":
            capability = "rig.create_pose_reader"
            operation_payload = {
                "driver": str(payload.get("driver") or ""),
                "name": str(payload.get("name") or ""),
                "axis": str(payload.get("axis") or "x"),
                "rotation_mode": str(payload.get("rotation_mode", "world_euler")),
                "range": list(payload.get("range") or (-90.0, 90.0)),
            }
        elif command == "rigging.create_space_switch":
            capability = "rig.create_space_switch"
            operation_payload = {
                "driven": str(payload.get("driven") or ""),
                "targets": list(payload.get("targets") or ()),
                "names": list(payload.get("names") or payload.get("targets") or ()),
                "mode": str(payload.get("mode") or "parent"),
                "active": int(payload.get("active", 0)),
            }
        else:
            raise ValueError(f"No TC-native rigging executor is registered for {command}.")

        self.push_rig_undo_state(command.replace("rigging.", "").replace("_", " ").title())
        controller = RiggingWorkspaceController(create_rigging_adapter("tc", graph=self.editable_rig_graph))
        result = controller.run(capability, **operation_payload)
        if not result.ok:
            if getattr(self, "_viewer_undo_stack", None):
                self._viewer_undo_stack.pop()
            raise ValueError(result.message or "; ".join(result.warnings) or f"{command} failed.")
        self.refresh_scene_outliner()
        return {**result.to_dict(), "message": result.message or f"Executed {command}."}

    def _execute_tc_mechanical_rig_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.authoring.mechanical_rig_service import create_mechanical_rig

        self.push_rig_undo_state("Create Mechanical Rig")
        try:
            result = create_mechanical_rig(
                self.editable_rig_graph,
                mode=str(payload.get("mode") or "gear"),
                driver=str(payload.get("driver") or ""),
                driven=str(payload.get("driven") or ""),
                driver_axis=str(payload.get("driver_axis") or "y"),
                driven_axis=str(payload.get("driven_axis") or "y"),
                ratio=float(payload["ratio"]) if payload.get("ratio") is not None else None,
                module=str(payload.get("module") or "mechanical"),
                bidirectional_aim=bool(payload.get("bidirectional_aim", False)),
            )
        except Exception:
            if getattr(self, "_viewer_undo_stack", None):
                self._viewer_undo_stack.pop()
            raise
        self.refresh_scene_outliner()
        created = list(result.created_node_ids + result.created_connection_ids + result.created_constraint_ids)
        return {
            "mechanical_rig": result.to_dict(),
            "created_ids": created,
            "message": f"Created {result.mode.replace('_', ' ')} relationship from {result.driver} to {result.driven}.",
        }

    def _execute_tc_quadruped_leg_command(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.authoring.quadruped_leg_rig_service import create_quadruped_leg_rig

        self.push_rig_undo_state("Create Quadruped Leg IK")
        try:
            result = create_quadruped_leg_rig(
                self.editable_rig_graph,
                joint_chain=payload.get("joint_chain") or (),
                module=str(payload.get("module") or "quadruped_leg"),
                foot_control=str(payload.get("foot_control") or ""),
                pole_control=str(payload.get("pole_control") or ""),
                pole_distance=float(payload.get("pole_distance", 5.0)),
                gait_phase=float(payload.get("gait_phase", 0.0)),
                stride_scale=float(payload.get("stride_scale", 1.0)),
            )
        except Exception:
            if getattr(self, "_viewer_undo_stack", None):
                self._viewer_undo_stack.pop()
            raise
        self.refresh_scene_outliner()
        return {
            "quadruped_leg": result.to_dict(),
            "created_ids": [result.foot_control, result.pole_control, result.hock_target, *result.solver_ids],
            "message": f"Created quadruped leg {result.module} with upper and hock IK stages.",
        }

    def _execute_tc_surface_constraint_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.authoring.rig_evaluation_service import (
            calculate_constraint_offset_matrix,
            evaluate_rig_graph,
        )
        from tech_connector.game_engine.authoring.surface_attachment_service import create_surface_attachment
        from tech_connector.game_engine.deformation.skinning_tool_service import skin_topology_identity

        target_id = str(payload.get("driven") or payload.get("target_id") or getattr(self, "_selected_rig_node_id", "") or "")
        if target_id not in self.editable_rig_graph.nodes:
            raise ValueError("Select a TC rig control/joint or provide a valid driven node.")
        requested_face = payload.get("face_index")
        if requested_face is None:
            selected_faces = sorted(self.selected_mesh_face_indices)
            if len(selected_faces) != 1:
                raise ValueError("Select exactly one mesh face or provide face_index for a surface constraint.")
            requested_face = selected_faces[0]
        topology, _colors, _proxies = self._canonical_mesh_topology()
        mesh_id = str(payload.get("mesh_id") or getattr(self.mesh, "name", "mesh"))
        identity = skin_topology_identity(topology.vertices, topology.faces)
        attachment = create_surface_attachment(
            mesh_id,
            topology.vertices,
            topology.faces,
            face_index=int(requested_face),
            barycentric=payload.get("barycentric") or (1.0 / 3.0,) * 3,
            triangle_offset=int(payload.get("triangle_offset", 0)),
            topology_fingerprint=identity["fingerprint"],
        )
        kind = "normal" if command == "rigging.constrain_to_normal" else "geometry"
        settings: dict[str, Any] = {
            "attachment": attachment.to_dict(),
            "maintain_offset": bool(payload.get("maintain_offset", False)),
            "source_mesh_id": mesh_id,
        }
        if settings["maintain_offset"]:
            current = evaluate_rig_graph(self.editable_rig_graph).world_matrices.get(target_id)
            if current is None:
                raise ValueError(f"Cannot evaluate driven node {target_id} for maintain offset.")
            settings["offset_matrix"] = calculate_constraint_offset_matrix(current, list(attachment.matrix))
        self.push_rig_undo_state("Constrain To Surface Normal" if kind == "normal" else "Constrain To Mesh")
        constraint_id = self.editable_rig_graph.add_constraint(
            kind,
            [mesh_id],
            target_id,
            constraint_id=str(payload.get("constraint_id") or "") or None,
            settings=settings,
        )
        evaluated = evaluate_rig_graph(self.editable_rig_graph)
        if not evaluated.ok:
            self.editable_rig_graph.constraints.pop(constraint_id, None)
            raise ValueError("Surface constraint did not evaluate: " + "; ".join(evaluated.errors[:4]))
        self.refresh_scene_outliner()
        return {
            "constraint_id": constraint_id,
            "attachment": attachment.to_dict(),
            "world_matrix": evaluated.world_matrices.get(target_id),
            "message": f"Constrained {target_id} to {mesh_id} face {int(requested_face)} ({kind}).",
        }
