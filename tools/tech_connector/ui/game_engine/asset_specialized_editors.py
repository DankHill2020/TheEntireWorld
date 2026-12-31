"""Interactive, serializable controls used by dedicated engine asset editors."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import wave
from typing import Any
import uuid

from tech_connector.game_engine.assets import (
    AssetDatabase, BUILD_PLATFORM_TARGETS, PrefabService, SUPPORTED_BUILD_CONFIGURATIONS,
    FABRIC_PRESETS, RAGDOLL_PRESETS, automatic_cloth_maps, audit_input_map,
    CHARACTER_PERFORMANCE_PROFILES, generate_bone_lods, recommended_mesh_lods,
    constraint_from_preset, plan_build_profile, validate_constraint_properties,
    validate_character_lods, validate_skeleton_properties, validate_skin_binding_properties,
    validate_physics_asset_properties,
    GEOMETRY_OPTIMIZATION_PRESETS, GEOMETRY_PROCESSORS, geometry_optimization_preset,
    plan_geometry_optimization,
    GROOM_GROUP_PRESETS, HAIR_MATERIAL_PRESETS, automatic_groom_lods, hair_material_preset,
    validate_groom_binding_properties, validate_groom_properties,
    MATERIAL_BLEND_MODES, MATERIAL_DOMAINS, MATERIAL_SHADING_MODELS,
    MaterialService, analyze_material_graph, material_preset,
    EFFECT_PHASES, MODULE_LIBRARY, RENDERER_TYPES, SIMULATION_TARGETS,
    estimate_effect_cost,
    COMPONENT_TYPES, FIELD_TYPES,
    GAMEPLAY_CLASS_KINDS, REPLICATION_MODES, GameplayClassService, ProceduralGraphAssetService,
)
from tech_connector.game_engine.authoring.procedural_graph_tooling_service import build_procedural_execution_plan
from tech_connector.game_engine.authoring.tc_physics_joint_service import PHYSICS_JOINT_PRESETS, PHYSICS_JOINT_TYPES
from tech_connector.game_engine.authoring.ai_fx_creation_service import effect_fingerprint, propose_fx_from_prompt
from tech_connector.game_engine.authoring.ai_fx_media_service import preview_fx_media_generation
from tech_connector.game_engine.runtime.tc_effect_system_service import QUALITY_PROFILES
from tech_connector.game_engine.runtime.graph_debugger_service import default_graph_debug_session_manager
from tech_connector.game_engine.deformation.skinning_tool_service import normalize_skin_weights
from tech_connector.game_engine.assets.animation_asset_service import evaluate_animation_controller, evaluate_blend_space, validate_animation_clip, validate_blend_space

from PySide6.QtCore import QSignalBlocker
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush, QColor, QKeySequence, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient, QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout,
    QGraphicsItem, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem,
    QGraphicsView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QLineEdit, QPlainTextEdit, QSlider, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)
from tech_connector.ui.game_engine.skeleton_viewport import SkeletonViewportWidget, load_obj_preview

from .asset_editors.audio import QAudioOutput as QAudioOutput, QMediaPlayer as QMediaPlayer


from .asset_editors.table_values import (
    _number_or_default as _float_or,
    _render_json as _render_json,
    _parse_cell_value as _json_value,
    _get_nested_value as _dotted_value,
    _set_nested_value as _set_dotted_value,
    _append_table_row as _append_table_row,
    _parse_index_ranges as _parse_index_ranges,
    _table_float as _table_float,
    _table_text as _table_text,
    _cell_is_checked as _table_bool,
    _parse_vector as _parse_vector,
    _json_text as _json_text,
    _is_int as _is_int,
    _safe_int as _safe_int,
    _is_float as _is_float,
    _safe_float as _safe_float,
    _value_type as _value_type,
)
from .asset_editors.inventory_and_combat import (
    InventoryLoadoutEditorWidget as InventoryLoadoutEditorWidget,
    CombatDamageProfileEditorWidget as CombatDamageProfileEditorWidget,
    CombatHitVolumeEditorWidget as CombatHitVolumeEditorWidget,
)
from .asset_editors.prefabs import (
    PrefabHierarchyEditorWidget as PrefabHierarchyEditorWidget,
)
from .asset_editors.project_settings import (
    BuildProfileEditorWidget as BuildProfileEditorWidget,
    ProjectSettingsEditorWidget as ProjectSettingsEditorWidget,
)
from .asset_editors.audio import (
    WaveformCanvas as WaveformCanvas,
    AudioWaveformEditorWidget as AudioWaveformEditorWidget,
    AudioMixerEditorWidget as AudioMixerEditorWidget,
    AttenuationCurveCanvas as AttenuationCurveCanvas,
    AudioAttenuationEditorWidget as AudioAttenuationEditorWidget,
    _decode_compressed_audio as _decode_compressed_audio,
)
from .asset_editors.cloth_and_hair import (
    ClothSetupEditorWidget as ClothSetupEditorWidget,
    FabricMaterialEditorWidget as FabricMaterialEditorWidget,
    GroomEditorWidget as GroomEditorWidget,
    GroomBindingEditorWidget as GroomBindingEditorWidget,
    HairMaterialEditorWidget as HairMaterialEditorWidget,
)
from .asset_editors.physics import (
    PhysicsAssetEditorWidget as PhysicsAssetEditorWidget,
    PhysicsConstraintAssetEditorWidget as PhysicsConstraintAssetEditorWidget,
    CollisionPreviewCanvas as CollisionPreviewCanvas,
    CollisionGenerationEditorWidget as CollisionGenerationEditorWidget,
    PhysicsPhysicalAnimationEditorWidget as PhysicsPhysicalAnimationEditorWidget,
    PhysicsSolverProfilesEditorWidget as PhysicsSolverProfilesEditorWidget,
)
from .asset_editors.mesh_detail import (
    GeometryOptimizationEditorWidget as GeometryOptimizationEditorWidget,
    MeshLodEditorWidget as MeshLodEditorWidget,
    CharacterLodEditorWidget as CharacterLodEditorWidget,
)
from .asset_editors.node_graph import (
    GRAPH_NODE_LIBRARY as GRAPH_NODE_LIBRARY,
    GraphView as GraphView,
    AssetNodeGraphWidget as AssetNodeGraphWidget,
    _graph_has_cycle as _graph_has_cycle,
)
from .asset_editors.meshes import (
    ProceduralGeometryPreviewCanvas as ProceduralGeometryPreviewCanvas,
    ProceduralGeometryPreviewWidget as ProceduralGeometryPreviewWidget,
    ProceduralDiagnosticsWidget as ProceduralDiagnosticsWidget,
    MeshInspectionCanvas as MeshInspectionCanvas,
    MeshInspectionEditorWidget as MeshInspectionEditorWidget,
    MeshGeometryEditorWidget as MeshGeometryEditorWidget,
    MeshMaterialSlotsEditorWidget as MeshMaterialSlotsEditorWidget,
)
from .asset_editors.materials import (
    _resolved_material_instance as _resolved_material_instance,
    _material_parameter_group as _material_parameter_group,
    MaterialPreviewCanvas as MaterialPreviewCanvas,
    MaterialInstanceEditorWidget as MaterialInstanceEditorWidget,
    MaterialInstancePreviewEditorWidget as MaterialInstancePreviewEditorWidget,
    MaterialInstanceCostEditorWidget as MaterialInstanceCostEditorWidget,
    MaterialCompileInspectorWidget as MaterialCompileInspectorWidget,
    ShaderGeneratedCodeWidget as ShaderGeneratedCodeWidget,
    MaterialPreviewEditorWidget as MaterialPreviewEditorWidget,
    MaterialParameterEditorWidget as MaterialParameterEditorWidget,
)
from .asset_editors.textures import (
    TextureInspectorEditorWidget as TextureInspectorEditorWidget,
    TextureChannelEditorWidget as TextureChannelEditorWidget,
    TextureMipEditorWidget as TextureMipEditorWidget,
    TexturePlatformEditorWidget as TexturePlatformEditorWidget,
)
from .asset_editors.player_input import (
    InputMapEditorWidget as InputMapEditorWidget,
    InputActionsEditorWidget as InputActionsEditorWidget,
    InputContextsEditorWidget as InputContextsEditorWidget,
    InputLiveDebugWidget as InputLiveDebugWidget,
)
from .asset_editors.effects import (
    AIFxCreationEditorWidget as AIFxCreationEditorWidget,
    FxBudgetProfilerWidget as FxBudgetProfilerWidget,
    EmitterStackEditorWidget as EmitterStackEditorWidget,
    EffectTimelineEditorWidget as EffectTimelineEditorWidget,
    EffectScalabilityEditorWidget as EffectScalabilityEditorWidget,
)
from .asset_editors.skinning import (
    SkinWeightsEditorWidget as SkinWeightsEditorWidget,
    SkinDeformerStackEditorWidget as SkinDeformerStackEditorWidget,
    SkinTransferEditorWidget as SkinTransferEditorWidget,
    SkinExportEditorWidget as SkinExportEditorWidget,
)
from .asset_editors.animation_clips import (
    CurveCanvas as CurveCanvas,
    AssetCurveEditorWidget as AssetCurveEditorWidget,
    DopesheetEditorWidget as DopesheetEditorWidget,
    AnimationClipTimelineEditorWidget as AnimationClipTimelineEditorWidget,
    AnimationClipCurvesEditorWidget as AnimationClipCurvesEditorWidget,
    AnimationClipEventsEditorWidget as AnimationClipEventsEditorWidget,
    AnimationRootMotionEditorWidget as AnimationRootMotionEditorWidget,
    AnimationCompressionEditorWidget as AnimationCompressionEditorWidget,
)
from .asset_editors.gameplay import (
    DataSchemaEditorWidget as DataSchemaEditorWidget,
    ComponentArchetypeEditorWidget as ComponentArchetypeEditorWidget,
    GameplayClassDefinitionEditorWidget as GameplayClassDefinitionEditorWidget,
    GameplayClassDebuggerWidget as GameplayClassDebuggerWidget,
)
from .asset_editors.animation_states import (
    BlendSpaceEditorWidget as BlendSpaceEditorWidget,
    AnimationStateMachineEditorWidget as AnimationStateMachineEditorWidget,
    AnimationControllerPreviewCanvas as AnimationControllerPreviewCanvas,
    AnimationControllerDebuggerWidget as AnimationControllerDebuggerWidget,
    AnimationControllerParametersEditorWidget as AnimationControllerParametersEditorWidget,
    AnimationControllerTransitionsEditorWidget as AnimationControllerTransitionsEditorWidget,
)
from .asset_editors.skeletons import (
    SkeletonHierarchyEditorWidget as SkeletonHierarchyEditorWidget,
    SkeletonSocketsEditorWidget as SkeletonSocketsEditorWidget,
    SkeletonRetargetPoseEditorWidget as SkeletonRetargetPoseEditorWidget,
)
from .asset_editors.rigs import (
    IKRigEditorWidget as IKRigEditorWidget,
    IKRetargeterEditorWidget as IKRetargeterEditorWidget,
    ProceduralIKEditorWidget as ProceduralIKEditorWidget,
    VehicleRigEditorWidget as VehicleRigEditorWidget,
    RigAssetStructuredEditorWidget as RigAssetStructuredEditorWidget,
    RigAssetRelationshipViewportWidget as RigAssetRelationshipViewportWidget,
)


class FacialCorrectivesEditorWidget(QWidget):
    """Editable multi-control RBF correctives with immediate solver validation."""

    changed = Signal()
    COLUMNS = ("corrective_id", "target_id", "center", "radius", "gain", "kernel", "enabled")

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self._loading = False
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(6)
        intro = QLabel(
            "Correct combined expressions without replacing the primary FACS shapes. Each row activates a target from a multi-control pose center using a bounded RBF falloff.", self,
        )
        intro.setWordWrap(True); intro.setStyleSheet("color:#9fc6dd; padding:3px;"); root.addWidget(intro)
        self.table = QTableWidget(0, len(self.COLUMNS), self)
        self.table.setHorizontalHeaderLabels(["Corrective", "Target shape", "Driver center", "Radius", "Gain", "Kernel", "Enabled"])
        self.table.setAlternatingRowColors(True); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        actions = QHBoxLayout(); self.add_button = QPushButton("Add Corrective", self)
        self.example_button = QPushButton("Add Smile + Blink Example", self)
        self.duplicate_button = QPushButton("Duplicate", self); self.remove_button = QPushButton("Remove", self)
        self.status = QLabel("", self); self.status.setWordWrap(True); self.status.setStyleSheet("color:#79d7a5; font-weight:600;")
        for button in (self.add_button, self.example_button, self.duplicate_button, self.remove_button): actions.addWidget(button)
        actions.addStretch(1); actions.addWidget(self.status, 1); root.addLayout(actions)
        self.add_button.clicked.connect(self.add_corrective); self.example_button.clicked.connect(self.add_example)
        self.duplicate_button.clicked.connect(self.duplicate_selected); self.remove_button.clicked.connect(self.remove_selected)
        self.table.itemChanged.connect(self._changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for raw in values.get("correctives") or ():
            if isinstance(raw, Mapping): self._append(dict(raw))
        self._loading = False; self._refresh_status()

    def settings(self) -> dict[str, Any]:
        return {"correctives": self.correctives()}

    def correctives(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in range(self.table.rowCount()):
            center_raw = self.table.item(row, 2).text().strip()
            try: center = dict(json.loads(center_raw))
            except (json.JSONDecodeError, TypeError, ValueError): center = {}
            rows.append({
                "corrective_id": self.table.item(row, 0).text().strip(),
                "target_id": self.table.item(row, 1).text().strip(), "center": center,
                "radius": self._float_cell(row, 3, 0.35), "gain": self._float_cell(row, 4, 1.0),
                "kernel": self.table.item(row, 5).text().strip().casefold(),
                "enabled": self.table.item(row, 6).checkState() == Qt.Checked,
            })
        return rows

    def validation_issues(self) -> list[str]:
        from tech_connector.game_engine.authoring.pose_space_deformer_service import build_pose_space_deformer
        try: build_pose_space_deformer(self.correctives())
        except (TypeError, ValueError) as exc: return [str(exc)]
        return []

    def add_corrective(self) -> None:
        index = self.table.rowCount() + 1
        self._append({
            "corrective_id": f"face_corrective_{index}", "target_id": f"corr_face_{index}",
            "center": {"smile_L": 1.0, "smile_R": 1.0}, "radius": 0.35,
            "gain": 1.0, "kernel": "gaussian", "enabled": True,
        }); self._changed()

    def add_example(self) -> None:
        self._append({
            "corrective_id": "smile_blink_volume", "target_id": "corr_smile_blink_volume",
            "center": {"smile_L": 0.85, "smile_R": 0.85, "blink_L": 0.65, "blink_R": 0.65},
            "radius": 0.42, "gain": 1.0, "kernel": "wendland", "enabled": True,
        }); self._changed()

    def duplicate_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0: return
        source = self.correctives()[row]; source["corrective_id"] += "_copy"; source["target_id"] += "_copy"
        self._append(source); self._changed()

    def remove_selected(self) -> None:
        row = self.table.currentRow()
        if row >= 0: self.table.removeRow(row); self._changed()

    def _append(self, value: Mapping[str, Any]) -> None:
        blocker = QSignalBlocker(self.table)
        row = self.table.rowCount(); self.table.insertRow(row); value = dict(value)
        rendered = (
            str(value.get("corrective_id") or value.get("id") or f"corrective_{row + 1}"),
            str(value.get("target_id") or value.get("target") or f"corr_{row + 1}"),
            json.dumps(dict(value.get("center") or value.get("pose") or {}), sort_keys=True, separators=(",", ":")),
            str(float(value.get("radius", 0.35))), str(float(value.get("gain", 1.0))),
            str(value.get("kernel") or "gaussian"), "",
        )
        for column, text_value in enumerate(rendered): self.table.setItem(row, column, QTableWidgetItem(text_value))
        enabled = self.table.item(row, 6); enabled.setFlags((enabled.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
        enabled.setCheckState(Qt.Checked if bool(value.get("enabled", True)) else Qt.Unchecked)
        self.table.resizeColumnsToContents(); self.table.setColumnWidth(2, max(260, self.table.columnWidth(2)))
        del blocker

    def _changed(self, *_args) -> None:
        if self._loading: return
        self._refresh_status(); self.changed.emit()

    def _refresh_status(self) -> None:
        issues = self.validation_issues()
        if issues: self.status.setText("Blocked · " + issues[0]); return
        from tech_connector.game_engine.authoring.pose_space_deformer_service import evaluate_pose_space_correctives
        rows = self.correctives(); peak = 0
        for row in rows:
            weights = evaluate_pose_space_correctives((row,), dict(row["center"])) if row["enabled"] else {}
            peak += int(float(weights.get(row["target_id"], 0.0)) > 0.99)
        self.status.setText(f"{len(rows)} correctives valid · {peak} reach full weight at their authored center")

    def _float_cell(self, row: int, column: int, fallback: float) -> float:
        try: return float(self.table.item(row, column).text())
        except (AttributeError, TypeError, ValueError): return fallback


class FacialCalibrationEditorWidget(QWidget):
    """Landmark-driven identity fitting for the shared corrective-joint skeleton."""

    changed = Signal()
    DEFAULT_LANDMARKS = {
        "eye_left": (0.040, 0.080, 0.100), "eye_right": (-0.040, 0.080, 0.100),
        "nose_tip": (0.000, 0.010, 0.160), "mouth_corner_left": (0.055, -0.045, 0.120),
        "mouth_corner_right": (-0.055, -0.045, 0.120), "chin": (0.000, -0.125, 0.085),
        "forehead": (0.000, 0.150, 0.055), "brow_left": (0.060, 0.105, 0.095),
        "brow_right": (-0.060, 0.105, 0.095), "cheek_left": (0.085, -0.005, 0.090),
        "cheek_right": (-0.085, -0.005, 0.090),
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._values: dict[str, Any] = {}; self._rig: dict[str, Any] = {}; self._loading = False
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(6)
        intro = QLabel(
            "Fit the portable corrective skeleton to this character's head-local landmarks. "
            "Eye spacing determines scale automatically; FACS names, drivers, expressions, and LOD behavior remain unchanged.", self,
        )
        intro.setWordWrap(True); intro.setStyleSheet("color:#9fc6dd; padding:3px;"); root.addWidget(intro)
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Landmark", "X", "Y", "Z"])
        self.table.setAlternatingRowColors(True); root.addWidget(self.table, 1)
        limits_title = QLabel("Corrective joint safety limits", self); limits_title.setStyleSheet("font-weight:600;")
        root.addWidget(limits_title)
        self.limits_table = QTableWidget(0, 3, self)
        self.limits_table.setHorizontalHeaderLabels(["Region", "Maximum translation (m)", "Maximum rotation (°)"])
        self.limits_table.setAlternatingRowColors(True); self.limits_table.setMaximumHeight(190)
        root.addWidget(self.limits_table)
        tools = QHBoxLayout(); self.auto_scale = QCheckBox("Auto scale from eye spacing", self); self.auto_scale.setChecked(True)
        self.scale = QDoubleSpinBox(self); self.scale.setRange(0.1, 10.0); self.scale.setValue(1.0); self.scale.setDecimals(4)
        self.fit_button = QPushButton("Fit Corrective Skeleton", self)
        self.stress_button = QPushButton("Stress Test Combined Expressions", self)
        self.status = QLabel("", self); self.status.setWordWrap(True); self.status.setStyleSheet("color:#79d7a5; font-weight:600;")
        tools.addWidget(self.auto_scale); tools.addWidget(QLabel("Manual scale")); tools.addWidget(self.scale)
        tools.addWidget(self.fit_button); tools.addWidget(self.stress_button); tools.addStretch(1); tools.addWidget(self.status, 1); root.addLayout(tools)
        self.auto_scale.toggled.connect(lambda checked: self.scale.setEnabled(not checked))
        self.scale.setEnabled(False); self.fit_button.clicked.connect(self.fit)
        self.stress_button.clicked.connect(self.stress_test)
        self.limits_table.itemChanged.connect(self._limits_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        from tech_connector.game_engine.authoring.facial_corrective_joint_service import build_facial_corrective_joint_rig
        self._values = deepcopy(dict(values or {}))
        self._rig = deepcopy(dict(self._values.get("corrective_joint_rig") or build_facial_corrective_joint_rig()))
        landmarks = dict(self._values.get("facial_calibration_landmarks") or self.DEFAULT_LANDMARKS)
        self._loading = True; self.table.setRowCount(0)
        for name, point in landmarks.items():
            row = self.table.rowCount(); self.table.insertRow(row)
            item = QTableWidgetItem(str(name).replace("_", " ").title()); item.setData(Qt.UserRole, str(name))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable); self.table.setItem(row, 0, item)
            try: resolved = [float(value) for value in list(point)[:3]]
            except (TypeError, ValueError): resolved = []
            resolved += [0.0] * (3 - len(resolved))
            for axis, value in enumerate(resolved[:3]): self.table.setItem(row, axis + 1, QTableWidgetItem(f"{value:.6f}"))
        self._load_limits_table()
        self.table.resizeColumnsToContents(); self.table.setColumnWidth(0, max(200, self.table.columnWidth(0)))
        calibration = dict(self._rig.get("calibration") or {})
        if calibration:
            self.status.setText(
                f"Fitted · {calibration.get('matched_count', 0)} landmarks · scale {float(calibration.get('uniform_scale', 1.0)):.4f}"
            )
        else:
            self.status.setText("Ready to fit · review coordinates, then apply")
        self._loading = False

    def settings(self) -> dict[str, Any]:
        self._sync_limits()
        return {
            "corrective_joint_rig": deepcopy(self._rig),
            "facial_calibration_landmarks": self.landmarks(),
        }

    def _load_limits_table(self) -> None:
        from tech_connector.game_engine.authoring.facial_corrective_joint_service import DEFAULT_FACIAL_DEFORMATION_LIMITS
        blocker = QSignalBlocker(self.limits_table); self.limits_table.setRowCount(0)
        limits = dict(self._rig.get("deformation_limits") or DEFAULT_FACIAL_DEFORMATION_LIMITS)
        for region in sorted(limits):
            values = dict(limits[region]); row = self.limits_table.rowCount(); self.limits_table.insertRow(row)
            name = QTableWidgetItem(str(region).replace("_", " ").title()); name.setData(Qt.UserRole, str(region))
            name.setFlags(name.flags() & ~Qt.ItemIsEditable); self.limits_table.setItem(row, 0, name)
            self.limits_table.setItem(row, 1, QTableWidgetItem(f"{float(values.get('translation_m', 0.025)):.6f}"))
            self.limits_table.setItem(row, 2, QTableWidgetItem(f"{float(values.get('rotation_degrees', 25.0)):.3f}"))
        self.limits_table.resizeColumnsToContents(); self.limits_table.horizontalHeader().setStretchLastSection(True)
        del blocker

    def _sync_limits(self) -> None:
        limits: dict[str, dict[str, float]] = {}
        for row in range(self.limits_table.rowCount()):
            name = self.limits_table.item(row, 0); region = str(name.data(Qt.UserRole) or "") if name else ""
            if not region: continue
            limits[region] = {
                "translation_m": float(self.limits_table.item(row, 1).text()),
                "rotation_degrees": float(self.limits_table.item(row, 2).text()),
            }
        if limits: self._rig["deformation_limits"] = limits

    def _limits_changed(self, *_args) -> None:
        if self._loading: return
        try: self._sync_limits()
        except (AttributeError, TypeError, ValueError):
            self.status.setText("Limit values must be numeric."); return
        self.status.setText("Limits edited · run the combined-expression stress test before saving")
        self.changed.emit()

    def validation_issues(self) -> list[str]:
        issues: list[str] = []
        for row in range(self.limits_table.rowCount()):
            region = self.limits_table.item(row, 0).text() if self.limits_table.item(row, 0) else f"Row {row + 1}"
            for column, label, low, high in ((1, "translation", 0.001, 0.25), (2, "rotation", 1.0, 90.0)):
                item = self.limits_table.item(row, column)
                try: value = float(item.text())
                except (AttributeError, TypeError, ValueError):
                    issues.append(f"{region} {label} limit must be numeric."); continue
                if not math.isfinite(value) or not low <= value <= high:
                    issues.append(f"{region} {label} limit must be between {low:g} and {high:g}.")
        return issues

    def stress_test(self) -> None:
        issues = self.validation_issues()
        if issues: self.status.setText("Stress test blocked · " + issues[0]); return
        from tech_connector.game_engine.authoring.facs_facial_rig_service import default_facs_controls
        from tech_connector.game_engine.authoring.facial_corrective_joint_service import evaluate_facial_corrective_joints
        self._sync_limits()
        result = evaluate_facial_corrective_joints(
            self._rig, {row.control_id: 1.0 for row in default_facs_controls()},
        )
        stability = result["stability"]
        self.status.setText(
            f"Stress test passed · {stability['saturated_joint_count']} saturated joint(s) · "
            f"max move {float(stability['maximum_translation_m']):.4f} m · "
            f"volume error {float(stability['maximum_volume_error']):.5f}"
        )

    def landmarks(self) -> dict[str, list[float]]:
        result: dict[str, list[float]] = {}
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, 0); name = str(name_item.data(Qt.UserRole) or "") if name_item else ""
            if name:
                result[name] = [float(self.table.item(row, axis).text()) for axis in (1, 2, 3)]
        return result

    def fit(self) -> None:
        from tech_connector.game_engine.authoring.facial_corrective_joint_service import calibrate_facial_corrective_joint_rig
        try:
            self._sync_limits()
            landmarks = self.landmarks()
            self._rig = calibrate_facial_corrective_joint_rig(
                self._rig, landmarks, uniform_scale=None if self.auto_scale.isChecked() else self.scale.value(),
            )
        except (TypeError, ValueError, KeyError) as exc:
            self.status.setText(f"Fit blocked · {exc}"); return
        calibration = dict(self._rig["calibration"])
        self._load_limits_table()
        self.status.setText(
            f"Fitted · {calibration['matched_count']} landmarks · scale {float(calibration['uniform_scale']):.4f} · Save Asset to keep it"
        )
        self.changed.emit()


class CharacterSurfaceMaterialSetEditorWidget(QWidget):
    """Unified physical authoring for visible character surfaces and quality fallbacks."""

    changed = Signal()
    SURFACE_LABELS = {
        "skin": "Skin", "eye_sclera": "Sclera", "eye_iris": "Iris", "eye_cornea": "Cornea",
        "tearline": "Tearline", "eye_occlusion": "Eye Occlusion", "eye_caruncle": "Caruncle",
        "teeth": "Teeth", "tongue": "Tongue", "gums": "Gums", "saliva": "Saliva",
        "hair": "Hair", "eyelashes": "Eyelashes", "eyebrows": "Eyebrows", "runtime": "Runtime",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._profile: dict[str, Any] = {}
        self._binding_plan: dict[str, Any] = {}
        self._binding_rows: list[dict[str, str]] = []
        self._loading = False
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(6)
        tools = QHBoxLayout()
        self.quality = QComboBox(self); self.quality.addItems(["cinematic", "high", "medium", "mobile"])
        self.reset_button = QPushButton("Restore Production Defaults", self)
        self.status = QLabel("", self); self.status.setWordWrap(True); self.status.setStyleSheet("color:#79d7a5; font-weight:600;")
        tools.addWidget(QLabel("Profile quality")); tools.addWidget(self.quality); tools.addWidget(self.reset_button)
        tools.addStretch(1); tools.addWidget(self.status, 1); root.addLayout(tools)

        split = QSplitter(Qt.Horizontal, self)
        self.surfaces = QListWidget(split)
        for key, label in self.SURFACE_LABELS.items():
            item = QListWidgetItem(label); item.setData(Qt.UserRole, key); self.surfaces.addItem(item)
        split.addWidget(self.surfaces)
        self.parameters = QTableWidget(0, 2, split)
        self.parameters.setHorizontalHeaderLabels(["Physical parameter", "Value"])
        self.parameters.setAlternatingRowColors(True); self.parameters.setSelectionBehavior(QAbstractItemView.SelectRows)
        split.addWidget(self.parameters); split.setStretchFactor(0, 1); split.setStretchFactor(1, 4)
        root.addWidget(split, 1)

        preview = QHBoxLayout()
        self.skin_flush = QDoubleSpinBox(self); self.skin_flush.setRange(0.0, 1.0); self.skin_flush.setSingleStep(0.05)
        self.skin_moisture = QDoubleSpinBox(self); self.skin_moisture.setRange(0.0, 1.0); self.skin_moisture.setSingleStep(0.05)
        self.pupil_response = QDoubleSpinBox(self); self.pupil_response.setRange(0.0, 1.0); self.pupil_response.setValue(0.5); self.pupil_response.setSingleStep(0.05)
        self.scene_luminance = QDoubleSpinBox(self); self.scene_luminance.setRange(0.0, 100000.0); self.scene_luminance.setDecimals(1); self.scene_luminance.setValue(500.0); self.scene_luminance.setSuffix(" lux")
        self.eye_wetness = QDoubleSpinBox(self); self.eye_wetness.setRange(0.0, 1.0); self.eye_wetness.setValue(1.0); self.eye_wetness.setSingleStep(0.05)
        self.preview_distance = QDoubleSpinBox(self); self.preview_distance.setRange(0.0, 1000.0); self.preview_distance.setDecimals(1); self.preview_distance.setSuffix(" m")
        self.preview = QLabel("", self); self.preview.setStyleSheet("color:#9fc6dd; padding:3px;")
        for label, spin in (("Skin flush", self.skin_flush), ("Skin moisture", self.skin_moisture), ("Prior pupil", self.pupil_response), ("Lighting", self.scene_luminance), ("Eye wetness", self.eye_wetness), ("Preview distance", self.preview_distance)):
            preview.addWidget(QLabel(label)); preview.addWidget(spin)
        preview.addStretch(1); preview.addWidget(self.preview, 1); root.addLayout(preview)

        binding_header = QHBoxLayout()
        binding_title = QLabel("Imported mesh material assignments", self); binding_title.setStyleSheet("font-weight:600;")
        self.binding_button = QPushButton("Auto-map Safely", self)
        self.binding_status = QLabel("Paste mesh and slot names to map imported characters.", self)
        self.binding_status.setStyleSheet("color:#9fc6dd;")
        binding_header.addWidget(binding_title); binding_header.addStretch(1)
        binding_header.addWidget(self.binding_status, 1); binding_header.addWidget(self.binding_button)
        root.addLayout(binding_header)
        self.binding_input = QPlainTextEdit(self)
        self.binding_input.setPlaceholderText(
            "One row per line: mesh name | material slot | current material\n"
            "Examples: Head_Geo | FaceSkin | M_Skin   or   EyeWet_L | Cornea | M_EyeWet"
        )
        self.binding_input.setMaximumHeight(76); root.addWidget(self.binding_input)
        self.binding_table = QTableWidget(0, 3, self)
        self.binding_table.setHorizontalHeaderLabels(["Mesh / slot", "Assigned surface", "Status"])
        self.binding_table.setAlternatingRowColors(True); self.binding_table.setMaximumHeight(180)
        root.addWidget(self.binding_table)

        self.surfaces.currentItemChanged.connect(lambda *_args: self._rebuild_parameters())
        self.parameters.itemChanged.connect(self._parameter_changed)
        self.quality.currentTextChanged.connect(self._quality_changed)
        self.reset_button.clicked.connect(self.restore_defaults)
        self.skin_flush.valueChanged.connect(self._update_preview)
        self.skin_moisture.valueChanged.connect(self._update_preview)
        self.pupil_response.valueChanged.connect(self._update_preview)
        self.scene_luminance.valueChanged.connect(self._update_preview)
        self.eye_wetness.valueChanged.connect(self._update_preview)
        self.preview_distance.valueChanged.connect(self._update_preview)
        self.binding_button.clicked.connect(self._auto_map_bindings)
        self.binding_table.itemChanged.connect(self._binding_assignment_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        from tech_connector.game_engine.assets.character_surface_material_service import default_character_surface_material_set

        profile = dict(values.get("surface_material_profile") or {})
        if not profile and str(values.get("schema") or "").startswith("tech_connector.character_surface_material_set"):
            profile = dict(values)
        self._profile = deepcopy(profile or default_character_surface_material_set())
        stored_plan = values.get("surface_bindings")
        self._binding_plan = deepcopy(dict(stored_plan)) if isinstance(stored_plan, Mapping) else {}
        self._binding_rows = [
            {
                "mesh_id": str(row.get("mesh_id") or ""),
                "slot_name": str(row.get("slot_name") or ""),
                "material_name": str(row.get("material_name") or ""),
            }
            for row in self._binding_plan.get("bindings") or () if isinstance(row, Mapping)
        ]
        input_blocker = QSignalBlocker(self.binding_input)
        self.binding_input.setPlainText("\n".join(
            " | ".join((row["mesh_id"], row["slot_name"], row["material_name"]))
            for row in self._binding_rows
        )); del input_blocker
        quality = str(self._profile.get("quality") or "cinematic")
        blocker = QSignalBlocker(self.quality)
        if self.quality.findText(quality) < 0: self.quality.addItem(quality)
        self.quality.setCurrentText(quality); del blocker
        if self.surfaces.currentRow() < 0: self.surfaces.setCurrentRow(0)
        self._rebuild_parameters(); self._render_binding_plan(); self._update_preview()

    def settings(self) -> dict[str, Any]:
        plan = deepcopy(self._binding_plan)
        if plan:
            plan["surface_material_profile"] = deepcopy(self._profile)
            from tech_connector.game_engine.assets.character_surface_material_service import validate_character_surface_bindings
            plan["issues"] = validate_character_surface_bindings(plan)
        return {"surface_material_profile": deepcopy(self._profile), "surface_bindings": plan}

    def validation_issues(self) -> list[dict[str, str]]:
        from tech_connector.game_engine.assets.character_surface_material_service import (
            validate_character_surface_bindings, validate_character_surface_material_set,
        )
        issues = validate_character_surface_material_set(self._profile)
        if self._binding_plan:
            plan = deepcopy(self._binding_plan); plan["surface_material_profile"] = deepcopy(self._profile)
            issues.extend(validate_character_surface_bindings(plan))
        return issues

    def _parsed_binding_rows(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for line in self.binding_input.toPlainText().splitlines():
            parts = [part.strip() for part in line.split("|")]
            if not any(parts):
                continue
            while len(parts) < 3: parts.append("")
            rows.append({"mesh_id": parts[0], "slot_name": parts[1], "material_name": parts[2]})
        return rows

    def _auto_map_bindings(self) -> None:
        from tech_connector.game_engine.assets.character_surface_material_service import infer_character_surface_bindings
        self._binding_rows = self._parsed_binding_rows()
        self._binding_plan = infer_character_surface_bindings(
            self._binding_rows, material_set=self._profile,
        ) if self._binding_rows else {}
        self._render_binding_plan(); self._update_preview(); self.changed.emit()

    def _render_binding_plan(self) -> None:
        blocker = QSignalBlocker(self.binding_table); self.binding_table.setRowCount(0)
        bindings = list(self._binding_plan.get("bindings") or ())
        for raw in bindings:
            row = dict(raw); index = self.binding_table.rowCount(); self.binding_table.insertRow(index)
            source = QTableWidgetItem(" · ".join(
                value for value in (str(row.get("mesh_id") or ""), str(row.get("slot_name") or ""), str(row.get("material_name") or "")) if value
            ))
            source.setData(Qt.UserRole, str(row.get("binding_id") or "")); source.setFlags(source.flags() & ~Qt.ItemIsEditable)
            assigned = QTableWidgetItem(str(row.get("surface") or ""))
            status = QTableWidgetItem(str(row.get("status") or "")); status.setFlags(status.flags() & ~Qt.ItemIsEditable)
            self.binding_table.setItem(index, 0, source); self.binding_table.setItem(index, 1, assigned); self.binding_table.setItem(index, 2, status)
        self.binding_table.resizeColumnsToContents(); self.binding_table.horizontalHeader().setStretchLastSection(True)
        del blocker
        errors = [row for row in self._binding_plan.get("issues") or () if row.get("severity") == "error"]
        mapped = sum(row.get("status") == "mapped" for row in bindings)
        if errors:
            self.binding_status.setText(f"{mapped}/{len(bindings)} mapped · {len(errors)} row(s) need review")
            self.binding_status.setStyleSheet("color:#ffb36b; font-weight:600;")
        elif bindings:
            self.binding_status.setText(f"{mapped}/{len(bindings)} mapped safely · Save Asset to keep assignments")
            self.binding_status.setStyleSheet("color:#79d7a5; font-weight:600;")
        else:
            self.binding_status.setText("Paste mesh and slot names to map imported characters.")
            self.binding_status.setStyleSheet("color:#9fc6dd;")

    def _binding_assignment_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 1 or not self._binding_plan:
            return
        source = self.binding_table.item(item.row(), 0)
        binding_id = str(source.data(Qt.UserRole) or "") if source is not None else ""
        surface = item.text().strip()
        if not binding_id:
            return
        from tech_connector.game_engine.assets.character_surface_material_service import infer_character_surface_bindings
        overrides = {
            str(row.get("binding_id") or ""): str(row.get("surface") or "")
            for row in self._binding_plan.get("bindings") or ()
            if row.get("status") == "mapped" and str(row.get("surface") or "")
        }
        if surface: overrides[binding_id] = surface
        else: overrides.pop(binding_id, None)
        try:
            self._binding_plan = infer_character_surface_bindings(
                self._binding_rows, material_set=self._profile, overrides=overrides,
            )
        except ValueError as exc:
            self.binding_status.setText(f"Assignment blocked · {exc}"); return
        self._render_binding_plan(); self._update_preview(); self.changed.emit()

    def restore_defaults(self) -> None:
        from tech_connector.game_engine.assets.character_surface_material_service import default_character_surface_material_set
        self._profile = default_character_surface_material_set(quality=self.quality.currentText())
        self._rebuild_parameters(); self._update_preview(); self.changed.emit()

    def _selected_surface(self) -> str:
        item = self.surfaces.currentItem()
        return str(item.data(Qt.UserRole) or "skin") if item is not None else "skin"

    def _rebuild_parameters(self) -> None:
        self._loading = True; self.parameters.setRowCount(0)
        surface = self._selected_surface(); values = dict(self._profile.get(surface) or {})
        for key, value in values.items():
            row = self.parameters.rowCount(); self.parameters.insertRow(row)
            name = QTableWidgetItem(str(key).replace("_", " ").title()); name.setData(Qt.UserRole, str(key))
            name.setFlags(name.flags() & ~Qt.ItemIsEditable); self.parameters.setItem(row, 0, name)
            rendered = json.dumps(value, separators=(",", ":")) if isinstance(value, (dict, list, bool)) or value is None else str(value)
            self.parameters.setItem(row, 1, QTableWidgetItem(rendered))
        self.parameters.resizeColumnsToContents(); self.parameters.setColumnWidth(0, max(180, self.parameters.columnWidth(0)))
        self._loading = False

    def _parameter_changed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 1:
            return
        name_item = self.parameters.item(item.row(), 0)
        key = str(name_item.data(Qt.UserRole) or "") if name_item is not None else ""
        if not key:
            return
        raw = item.text().strip()
        try: value = json.loads(raw)
        except json.JSONDecodeError:
            try: value = float(raw)
            except ValueError: value = raw
        self._profile.setdefault(self._selected_surface(), {})[key] = value
        self._update_preview(); self.changed.emit()

    def _quality_changed(self, quality: str) -> None:
        if not self._profile:
            return
        from tech_connector.game_engine.assets.character_surface_material_service import CHARACTER_SURFACE_QUALITY_PROFILES
        self._profile["quality"] = str(quality)
        self._profile.setdefault("runtime", {})["quality_profile"] = deepcopy(
            CHARACTER_SURFACE_QUALITY_PROFILES[str(quality)]
        )
        self._update_preview(); self.changed.emit()

    def _update_preview(self) -> None:
        if not self._profile:
            return
        from tech_connector.game_engine.assets.character_surface_material_service import (
            evaluate_character_surface_materials, resolve_character_surface_runtime_profile,
        )
        issues = self.validation_issues(); errors = [row for row in issues if row.get("severity") == "error"]
        if errors:
            self.status.setText(f"{len(errors)} blocking material issue(s) · select the named surface and correct its value")
            self.preview.setText("Preview blocked"); return
        iris = dict(self._profile["eye_iris"])
        previous_pupil = float(iris["pupil_min"]) + (
            float(iris["pupil_max"]) - float(iris["pupil_min"])
        ) * self.pupil_response.value()
        result = evaluate_character_surface_materials(
            self._profile, {}, pupil_response=self.pupil_response.value(),
            skin_flush=self.skin_flush.value(), skin_moisture=self.skin_moisture.value(),
            eye_wetness=self.eye_wetness.value(), scene_luminance_lux=self.scene_luminance.value(),
            previous_pupil_radius=previous_pupil, delta_seconds=1.0 / 24.0,
        )
        runtime = resolve_character_surface_runtime_profile(
            self._profile, distance_m=self.preview_distance.value(),
        )
        self.status.setText("Skin · eye optics · mouth wetness · hair scattering · fallbacks valid")
        self.preview.setText(
            f"Pupil {result['eyes']['pupil_radius']:.3f} · cornea roughness {result['eyes']['cornea_roughness']:.3f} · "
            f"tearline {result['eyes']['tearline_opacity']:.3f} · skin SSS {result['skin']['subsurface_weight']:.3f} · "
            f"skin oil {result['skin']['oil_roughness']:.3f} · LOD {runtime['quality']} / {runtime['fallback_active']} / {runtime['texture_limit']} px"
        )


class FacialPerformanceEditorWidget(QWidget):
    """Live FACS, wrinkle, corrective-joint, expression, and viseme authoring surface."""

    changed = Signal()

    BUILTIN_POSES: dict[str, dict[str, float]] = {
        "Neutral": {},
        "Smile": {"smile_L": 0.85, "smile_R": 0.85, "cheek_raise_L": 0.35, "cheek_raise_R": 0.35},
        "Blink": {"blink_L": 1.0, "blink_R": 1.0},
        "Surprise": {
            "jaw_open": 0.72, "inner_brow_raise_L": 0.75, "inner_brow_raise_R": 0.75,
            "outer_brow_raise_L": 0.58, "outer_brow_raise_R": 0.58,
            "upper_lid_raise_L": 0.55, "upper_lid_raise_R": 0.55,
        },
        "Anger": {
            "brow_lower_L": 0.82, "brow_lower_R": 0.82,
            "lid_tighten_L": 0.45, "lid_tighten_R": 0.45,
            "lip_press": 0.42,
        },
        "Viseme AA": {"jaw_open": 0.72, "lips_part": 0.62, "mouth_funnel": 0.12},
        "Viseme EE": {"lip_stretch_L": 0.68, "lip_stretch_R": 0.68, "lips_part": 0.28},
        "Viseme OH": {"jaw_open": 0.45, "mouth_funnel": 0.76, "mouth_pucker": 0.30},
        "Viseme MBP": {"lip_press": 0.92, "jaw_open": 0.03},
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._values: dict[str, Any] = {}
        self._controls: list[dict[str, Any]] = []
        self._poses: list[dict[str, Any]] = []
        self._rig: dict[str, Any] = {}
        self._evaluation_plan: dict[str, Any] = {}
        self._spins: dict[str, QDoubleSpinBox] = {}
        self._updating = False
        self._last_eye_region: dict[str, Any] = {}

        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(6)
        toolbar = QHBoxLayout()
        self.region_filter = QComboBox(self); self.region_filter.addItem("All regions")
        self.mirror = QCheckBox("Mirror left / right", self); self.mirror.setChecked(True)
        self.lod = QComboBox(self); self.lod.addItems(["LOD 0 · full face", "LOD 1 · performance", "LOD 2 · gameplay", "LOD 3 · disabled"])
        self.reset_button = QPushButton("Reset Pose", self)
        toolbar.addWidget(QLabel("Region")); toolbar.addWidget(self.region_filter)
        toolbar.addWidget(self.mirror); toolbar.addStretch(1)
        toolbar.addWidget(QLabel("Corrective detail")); toolbar.addWidget(self.lod); toolbar.addWidget(self.reset_button)
        root.addLayout(toolbar)

        gaze_row = QHBoxLayout()
        self.gaze_x = QDoubleSpinBox(self); self.gaze_y = QDoubleSpinBox(self); self.gaze_z = QDoubleSpinBox(self)
        for spin in (self.gaze_x, self.gaze_y, self.gaze_z):
            spin.setRange(-100.0, 100.0); spin.setDecimals(3); spin.setSingleStep(0.05)
        self.gaze_y.setValue(0.10); self.gaze_z.setValue(1.0)
        self.apply_gaze_button = QPushButton("Apply Gaze to Controls", self)
        self.eye_safety = QLabel("Eye target preview is ready.", self)
        self.eye_safety.setStyleSheet("color:#91aaba;")
        gaze_row.addWidget(QLabel("Head-local gaze target")); gaze_row.addWidget(QLabel("X")); gaze_row.addWidget(self.gaze_x)
        gaze_row.addWidget(QLabel("Y")); gaze_row.addWidget(self.gaze_y); gaze_row.addWidget(QLabel("Z")); gaze_row.addWidget(self.gaze_z)
        gaze_row.addWidget(self.apply_gaze_button); gaze_row.addWidget(self.eye_safety, 1)
        root.addLayout(gaze_row)

        tongue_row = QHBoxLayout()
        self.tongue_curl = QDoubleSpinBox(self); self.tongue_side = QDoubleSpinBox(self)
        self.tongue_extension = QDoubleSpinBox(self)
        for spin in (self.tongue_curl, self.tongue_side, self.tongue_extension):
            spin.setRange(-1.0, 1.0); spin.setDecimals(3); spin.setSingleStep(0.05)
            spin.setKeyboardTracking(False); spin.valueChanged.connect(self._evaluate)
        self.tongue_safety = QLabel("Tongue oral contact preview is neutral.", self)
        self.tongue_safety.setStyleSheet("color:#91aaba;")
        tongue_row.addWidget(QLabel("Tongue oral contact")); tongue_row.addWidget(QLabel("Curl"))
        tongue_row.addWidget(self.tongue_curl); tongue_row.addWidget(QLabel("Side"))
        tongue_row.addWidget(self.tongue_side); tongue_row.addWidget(QLabel("Extension"))
        tongue_row.addWidget(self.tongue_extension); tongue_row.addWidget(self.tongue_safety, 1)
        root.addLayout(tongue_row)

        cavity_row = QHBoxLayout()
        self.cavity_width = QDoubleSpinBox(self); self.cavity_height = QDoubleSpinBox(self)
        self.cavity_depth = QDoubleSpinBox(self); self.cavity_clearance = QDoubleSpinBox(self)
        for spin in (self.cavity_width, self.cavity_height, self.cavity_depth):
            spin.setRange(0.005, 0.25); spin.setDecimals(4); spin.setSingleStep(0.001)
            spin.setKeyboardTracking(False); spin.valueChanged.connect(self._evaluate)
        self.cavity_clearance.setRange(0.0, 0.02); self.cavity_clearance.setDecimals(4)
        self.cavity_clearance.setSingleStep(0.0005); self.cavity_clearance.setKeyboardTracking(False)
        self.cavity_clearance.valueChanged.connect(self._evaluate)
        cavity_row.addWidget(QLabel("Identity oral cavity (m)")); cavity_row.addWidget(QLabel("Width"))
        cavity_row.addWidget(self.cavity_width); cavity_row.addWidget(QLabel("Height"))
        cavity_row.addWidget(self.cavity_height); cavity_row.addWidget(QLabel("Depth"))
        cavity_row.addWidget(self.cavity_depth); cavity_row.addWidget(QLabel("Clearance"))
        cavity_row.addWidget(self.cavity_clearance); cavity_row.addStretch(1)
        root.addLayout(cavity_row)

        split = QSplitter(Qt.Horizontal, self)
        control_panel = QWidget(split); control_layout = QVBoxLayout(control_panel); control_layout.setContentsMargins(0, 0, 0, 0)
        self.control_table = QTableWidget(0, 4, control_panel)
        self.control_table.setHorizontalHeaderLabels(["Control", "Action Unit", "Side", "Value"])
        self.control_table.setAlternatingRowColors(True)
        self.control_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.control_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        control_layout.addWidget(self.control_table, 1)
        split.addWidget(control_panel)

        result_panel = QWidget(split); result_layout = QVBoxLayout(result_panel); result_layout.setContentsMargins(4, 0, 0, 0)
        self.summary = QLabel("Load a facial rig to preview its evaluated result.", result_panel)
        self.summary.setWordWrap(True); self.summary.setStyleSheet("color:#79d7a5; font-weight:600; padding:3px;")
        result_layout.addWidget(self.summary)
        self.result_tree = QTreeWidget(result_panel)
        self.result_tree.setHeaderLabels(["Runtime output", "Value", "Detail"])
        self.result_tree.setAlternatingRowColors(True)
        result_layout.addWidget(self.result_tree, 1)
        split.addWidget(result_panel); split.setStretchFactor(0, 3); split.setStretchFactor(1, 2)
        root.addWidget(split, 1)

        pose_row = QHBoxLayout()
        self.pose_combo = QComboBox(self)
        self.pose_name = QLineEdit(self); self.pose_name.setPlaceholderText("Expression name")
        self.apply_pose_button = QPushButton("Preview Expression", self)
        self.capture_pose_button = QPushButton("Save Current Expression", self)
        self.remove_pose_button = QPushButton("Remove Authored", self)
        pose_row.addWidget(QLabel("Expressions / visemes")); pose_row.addWidget(self.pose_combo, 1)
        pose_row.addWidget(self.apply_pose_button); pose_row.addWidget(self.pose_name, 1)
        pose_row.addWidget(self.capture_pose_button); pose_row.addWidget(self.remove_pose_button)
        root.addLayout(pose_row)

        self.region_filter.currentTextChanged.connect(self._filter_rows)
        self.lod.currentIndexChanged.connect(self._evaluate)
        self.reset_button.clicked.connect(self.reset_pose)
        self.apply_pose_button.clicked.connect(self.apply_selected_pose)
        self.capture_pose_button.clicked.connect(self.capture_expression)
        self.remove_pose_button.clicked.connect(self.remove_expression)
        self.apply_gaze_button.clicked.connect(self.apply_gaze_target)

    def load_settings(self, values: dict[str, Any]) -> None:
        from tech_connector.game_engine.authoring.facs_facial_rig_service import default_facs_controls

        self._values = deepcopy(dict(values or {}))
        controls = self._values.get("controls")
        self._controls = (
            [deepcopy(dict(row)) for row in controls if isinstance(row, Mapping)]
            if isinstance(controls, (list, tuple)) else [asdict(control) for control in default_facs_controls()]
        )
        if not self._controls:
            self._controls = [asdict(control) for control in default_facs_controls()]
        poses = self._values.get("poses") or self._values.get("expressions") or ()
        self._poses = [deepcopy(dict(row)) for row in poses if isinstance(row, Mapping)]
        from tech_connector.game_engine.authoring.facs_facial_rig_service import build_facs_facial_rig, compile_facs_evaluation_plan
        try:
            self._rig = build_facs_facial_rig(
                controls=self._controls, correctives=list(self._values.get("correctives") or ()),
                corrective_joint_rig=dict(self._values.get("corrective_joint_rig") or {}),
                blend_shape_deformer_id=str(self._values.get("blend_shape_deformer_id") or ""),
                oral_cavity_profile=dict(self._values.get("oral_cavity_profile") or {}),
                rig_id=str(self._values.get("rig_id") or "face_facs"),
            )
            self._evaluation_plan = compile_facs_evaluation_plan(self._rig)
        except (TypeError, ValueError, KeyError) as exc:
            self._rig = {}; self._evaluation_plan = {}; self.summary.setText(f"Facial preview is blocked: {exc}")
        tongue_preview = dict(self._values.get("tongue_preview") or {})
        from tech_connector.game_engine.authoring.facial_performance_service import resolve_oral_cavity_profile
        try:
            cavity = resolve_oral_cavity_profile(self._values.get("oral_cavity_profile"))
        except (TypeError, ValueError):
            cavity = resolve_oral_cavity_profile()
        self.cavity_width.setValue(cavity["cavity_width_m"])
        self.cavity_height.setValue(cavity["cavity_height_m"])
        self.cavity_depth.setValue(cavity["cavity_depth_m"])
        self.cavity_clearance.setValue(cavity["minimum_clearance_m"])
        self.tongue_curl.setValue(float(tongue_preview.get("curl", 0.0)))
        self.tongue_side.setValue(float(tongue_preview.get("side", 0.0)))
        self.tongue_extension.setValue(float(tongue_preview.get("extension", 0.0)))
        self._rebuild_controls(); self._rebuild_pose_combo(); self._evaluate()
        preview = dict(self._values.get("eye_gaze_preview") or {})
        target = list(preview.get("target") or ())
        if len(target) == 3:
            self.gaze_x.setValue(float(target[0])); self.gaze_y.setValue(float(target[1])); self.gaze_z.setValue(float(target[2]))

    def settings(self) -> dict[str, Any]:
        return {
            "poses": deepcopy(self._poses),
            "eye_gaze_preview": {"target": [self.gaze_x.value(), self.gaze_y.value(), self.gaze_z.value()]},
            "tongue_preview": {
                "curl": self.tongue_curl.value(), "side": self.tongue_side.value(),
                "extension": self.tongue_extension.value(),
            },
            "oral_cavity_profile": {
                "cavity_width_m": self.cavity_width.value(),
                "cavity_height_m": self.cavity_height.value(),
                "cavity_depth_m": self.cavity_depth.value(),
                "minimum_clearance_m": self.cavity_clearance.value(),
            },
        }

    def control_values(self) -> dict[str, float]:
        return {name: float(spin.value()) for name, spin in self._spins.items()}

    def reset_pose(self) -> None:
        self._last_eye_region = {}; self.eye_safety.setText("Eye target preview is ready.")
        self._set_control_values({}); self._evaluate()

    def apply_gaze_target(self) -> None:
        from tech_connector.game_engine.authoring.facial_performance_service import (
            eye_gaze_facs_controls, solve_eye_gaze,
        )

        target = (self.gaze_x.value(), self.gaze_y.value(), self.gaze_z.value())
        try:
            gaze = solve_eye_gaze((-0.032, 0.08, 0.08), (0.032, 0.08, 0.08), target)
            authored = {key: value for key, value in self.control_values().items() if value > 1.0e-5}
            eye = eye_gaze_facs_controls(gaze, existing_controls=authored)
        except (TypeError, ValueError, KeyError) as exc:
            self.eye_safety.setText(f"Gaze preview blocked: {exc}")
            return
        authored.update(eye["generated_controls"])
        self._last_eye_region = eye
        self._set_control_values(authored); self._evaluate()
        minimum = min(float(row["lid_aperture"]) for row in eye["eyes"].values())
        limited = " · contact limited" if eye["collision_limited"] else ""
        self.eye_safety.setText(f"Lids safe · minimum aperture {minimum:.3f}{limited}")
        self.changed.emit()

    def apply_selected_pose(self) -> None:
        name = self.pose_combo.currentText()
        values = self.BUILTIN_POSES.get(name)
        if values is None:
            row = next((item for item in self._poses if str(item.get("name") or item.get("id") or "") == name), {})
            values = dict(row.get("controls") or row.get("values") or {})
        self._set_control_values(values or {}); self._evaluate()

    def capture_expression(self) -> None:
        name = self.pose_name.text().strip()
        if not name:
            self.summary.setText("Give the expression a name before saving it.")
            return
        values = {key: value for key, value in self.control_values().items() if value > 1.0e-5}
        row = next((item for item in self._poses if str(item.get("name") or item.get("id") or "") == name), None)
        if row is None:
            self._poses.append({"name": name, "controls": values, "kind": "expression"})
        else:
            row.update({"name": name, "controls": values, "kind": str(row.get("kind") or "expression")})
        self._rebuild_pose_combo(select=name); self.changed.emit()
        self.summary.setText(f"Saved expression '{name}' with {len(values)} active controls. Save Asset to keep it.")

    def remove_expression(self) -> None:
        name = self.pose_combo.currentText()
        before = len(self._poses)
        self._poses = [row for row in self._poses if str(row.get("name") or row.get("id") or "") != name]
        if len(self._poses) != before:
            self._rebuild_pose_combo(); self.changed.emit()

    def _rebuild_controls(self) -> None:
        self._updating = True; self.control_table.setRowCount(0); self._spins.clear()
        regions = sorted({str(row.get("region") or "face") for row in self._controls})
        blocker = QSignalBlocker(self.region_filter); self.region_filter.clear(); self.region_filter.addItem("All regions")
        self.region_filter.addItems([region.title() for region in regions]); del blocker
        for raw in self._controls:
            row = dict(raw); control_id = str(row.get("control_id") or row.get("id") or row.get("name") or "").strip()
            if not control_id or control_id in self._spins:
                continue
            index = self.control_table.rowCount(); self.control_table.insertRow(index)
            label = str(row.get("label") or row.get("name") or control_id)
            name_item = QTableWidgetItem(label); name_item.setData(Qt.UserRole, control_id)
            name_item.setToolTip(f"{control_id} · {str(row.get('region') or 'face')}")
            self.control_table.setItem(index, 0, name_item)
            self.control_table.setItem(index, 1, QTableWidgetItem(str(row.get("action_unit") or row.get("type") or "custom")))
            self.control_table.setItem(index, 2, QTableWidgetItem(str(row.get("side") or "center").title()))
            spin = QDoubleSpinBox(self.control_table); spin.setRange(float(row.get("minimum", 0.0)), float(row.get("maximum", 1.0)))
            spin.setDecimals(3); spin.setSingleStep(0.05); spin.setKeyboardTracking(False); spin.setObjectName(f"facs_{control_id}")
            spin.valueChanged.connect(lambda value, name=control_id: self._control_changed(name, value))
            self.control_table.setCellWidget(index, 3, spin); self._spins[control_id] = spin
        self.control_table.resizeColumnsToContents(); self.control_table.setColumnWidth(0, max(190, self.control_table.columnWidth(0)))
        self._updating = False

    def _rebuild_pose_combo(self, *, select: str = "") -> None:
        blocker = QSignalBlocker(self.pose_combo); self.pose_combo.clear()
        self.pose_combo.addItems(list(self.BUILTIN_POSES))
        for row in self._poses:
            name = str(row.get("name") or row.get("id") or "").strip()
            if name and self.pose_combo.findText(name) < 0:
                self.pose_combo.addItem(name)
        if select and self.pose_combo.findText(select) >= 0:
            self.pose_combo.setCurrentText(select)
        del blocker

    def _set_control_values(self, values: Mapping[str, Any]) -> None:
        self._updating = True
        for name, spin in self._spins.items():
            spin.setValue(float(values.get(name, 0.0)))
        self._updating = False

    def _control_changed(self, name: str, value: float) -> None:
        if self._updating:
            return
        if self.mirror.isChecked() and (name.endswith("_L") or name.endswith("_R")):
            paired = name[:-2] + ("_R" if name.endswith("_L") else "_L")
            target = self._spins.get(paired)
            if target is not None and abs(target.value() - value) > 1.0e-6:
                self._updating = True; target.setValue(value); self._updating = False
        self._evaluate()

    def _filter_rows(self, label: str) -> None:
        region = str(label).casefold()
        for row_index, raw in enumerate(self._controls[:self.control_table.rowCount()]):
            self.control_table.setRowHidden(
                row_index, region != "all regions" and str(raw.get("region") or "face").casefold() != region,
            )

    def _evaluate(self) -> None:
        if self._updating or not self._spins:
            return
        from tech_connector.game_engine.authoring.facs_facial_rig_service import evaluate_facs_controls
        from tech_connector.game_engine.authoring.facial_performance_service import (
            evaluate_wrinkle_drivers, solve_tongue_chain, solve_tongue_oral_contact,
        )

        self.result_tree.clear(); controls = self.control_values()
        if not self._rig:
            return
        try:
            rig = self._rig
            result = evaluate_facs_controls(
                rig, controls, evaluation_plan=self._evaluation_plan,
                lod_level=self.lod.currentIndex(),
            )
            wrinkles = evaluate_wrinkle_drivers(dict(result["controls"]), self._values.get("wrinkle_drivers") or ()) \
                if self._values.get("wrinkle_drivers") else evaluate_wrinkle_drivers(dict(result["controls"]))
            tongue_active = any(abs(spin.value()) > 1.0e-5 for spin in (
                self.tongue_curl, self.tongue_side, self.tongue_extension,
            ))
            tongue_contact = None
            if tongue_active:
                tongue_contact = solve_tongue_oral_contact(
                    solve_tongue_chain(
                        5, curl=self.tongue_curl.value(), side=self.tongue_side.value(),
                        extension=self.tongue_extension.value(),
                    ),
                    jaw_open=float(result["controls"].get("jaw_open", 0.0)),
                    cavity_width_m=self.cavity_width.value(),
                    cavity_height_m=self.cavity_height.value(),
                    cavity_depth_m=self.cavity_depth.value(),
                    minimum_clearance_m=self.cavity_clearance.value(),
                )
        except (TypeError, ValueError, KeyError) as exc:
            self.summary.setText(f"Facial preview is blocked: {exc}")
            return
        active_controls = {key: value for key, value in controls.items() if value > 1.0e-5}
        active_shapes = {key: value for key, value in dict(result["shape_weights"]).items() if value > 1.0e-5}
        active_wrinkles = {key: value for key, value in wrinkles.items() if float(value.get("activation", 0.0)) > 1.0e-5}
        interactions = list(dict(result.get("control_interactions") or {}).get("reconciled") or ())
        self.summary.setText(
            f"{len(active_controls)} controls → {len(active_shapes)} shapes · "
            f"{len(result['active_joint_drivers'])} corrective-joint drivers · {len(active_wrinkles)} wrinkle regions · "
            f"{len(interactions)} anatomical interaction(s) · LOD {self.lod.currentIndex()}"
        )
        sections = (
            ("Blend shapes", active_shapes, lambda value: (f"{float(value):.3f}", "morph weight")),
            ("Corrective joints", {name: 1.0 for name in result["active_joint_drivers"]}, lambda value: ("active", "volume preserved")),
            ("Wrinkle materials", active_wrinkles, lambda value: (f"{float(value['activation']):.3f}", "normal · roughness · displacement")),
        )
        for title, rows, formatter in sections:
            section = QTreeWidgetItem([title, str(len(rows)), ""]); self.result_tree.addTopLevelItem(section)
            for name, value in sorted(rows.items()):
                rendered, detail = formatter(value); section.addChild(QTreeWidgetItem([str(name), rendered, detail]))
            section.setExpanded(True)
        if interactions:
            section = QTreeWidgetItem(["Resolved facial interactions", str(len(interactions)), "anatomical blend policy"])
            self.result_tree.addTopLevelItem(section)
            for row in interactions:
                section.addChild(QTreeWidgetItem([
                    str(row.get("type") or "interaction").replace("_", " ").title(),
                    f"{float(row.get('amount', 0.0)):.3f}",
                    " · ".join(str(value) for value in row.get("controls") or ()),
                ]))
            section.setExpanded(True)
        if self._last_eye_region:
            section = QTreeWidgetItem(["Eye gaze and lid safety", "2 eyes", "collision-safe aperture"])
            self.result_tree.addTopLevelItem(section)
            for side, row in self._last_eye_region["eyes"].items():
                section.addChild(QTreeWidgetItem([
                    side.title(), f"{float(row['lid_aperture']):.3f}",
                    f"yaw {float(row['yaw']):+.1f}° · pitch {float(row['pitch']):+.1f}°",
                ]))
            section.setExpanded(True)
        if tongue_contact is not None:
            corrections = int(tongue_contact["correction_count"])
            self.tongue_safety.setText(
                f"Oral contact safe · {corrections} constrained joint(s) · volume preserved"
            )
            section = QTreeWidgetItem([
                "Tongue oral contact", str(len(tongue_contact["joints"])),
                f"{corrections} contact correction(s)",
            ])
            self.result_tree.addTopLevelItem(section)
            for row in tongue_contact["corrections"]:
                section.addChild(QTreeWidgetItem([
                    f"Joint {int(row['joint_index'])}", "constrained",
                    " · ".join(str(value) for value in row["surfaces"]),
                ]))
            section.setExpanded(True)
        else:
            self.tongue_safety.setText("Tongue oral contact preview is neutral.")
        self.result_tree.resizeColumnToContents(0); self.result_tree.resizeColumnToContents(1)
