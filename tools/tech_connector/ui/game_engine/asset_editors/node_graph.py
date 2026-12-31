"""Edit linked nodes and detect cycles in the asset graph."""

from __future__ import annotations
from copy import deepcopy
from pathlib import Path
from typing import Any
import uuid
from tech_connector.game_engine.assets import AssetDatabase, analyze_material_graph
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QInputDialog,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _render_json,
    _parse_cell_value,
    _table_text,
)


GRAPH_NODE_LIBRARY: dict[str, tuple[dict[str, Any], ...]] = {
    "procedural_geometry": (
        {"title": "Grid Points", "opcode": "grid_points", "inputs": [], "outputs": ["geometry:data"]},
        {"title": "Scatter Bounds", "opcode": "scatter_bounds", "inputs": [], "outputs": ["points:data"]},
        {"title": "Sample Spline", "opcode": "spline_sample", "inputs": [], "outputs": ["points:data"]},
        {"title": "Transform Points", "opcode": "transform_points", "inputs": ["geometry:data"], "outputs": ["geometry:data"]},
        {"title": "Repeat Points", "opcode": "repeat_transform", "inputs": ["geometry:data"], "outputs": ["geometry:data"]},
        {"title": "Noise Attribute", "opcode": "noise_attribute", "inputs": ["geometry:data"], "outputs": ["geometry:data"]},
        {"title": "Filter Attribute", "opcode": "filter_attribute", "inputs": ["geometry:data"], "outputs": ["geometry:data"]},
        {"title": "Select Asset", "opcode": "select_asset", "inputs": ["points:data"], "outputs": ["points:data"]},
        {"title": "Instance on Points", "opcode": "instance_on_points", "inputs": ["points:data"], "outputs": ["instances:data"]},
        {"title": "Project Heightfield", "opcode": "project_heightfield", "inputs": ["points:data"], "outputs": ["points:data"]},
        {"title": "Filter Slope", "opcode": "filter_slope", "inputs": ["points:data"], "outputs": ["points:data"]},
        {"title": "Biome Scatter", "opcode": "biome_scatter", "inputs": ["terrain:data"], "outputs": ["instances:data"]},
        {"title": "Hydraulic Erosion", "opcode": "terrain_hydraulic_erosion", "inputs": ["terrain:data"], "outputs": ["terrain:data"]},
        {"title": "Shape Grammar Spline", "opcode": "shape_grammar_spline", "inputs": ["spline:data"], "outputs": ["geometry:data"]},
        {"title": "Curve Line", "opcode": "curve_line", "inputs": [], "outputs": ["curve:data"]},
        {"title": "Curve Circle", "opcode": "curve_circle", "inputs": [], "outputs": ["curve:data"]},
        {"title": "Curve to Mesh", "opcode": "curve_to_mesh", "inputs": ["curve:data"], "outputs": ["mesh:data"]},
        {"title": "Store Field", "opcode": "field_set", "inputs": ["geometry:data"], "outputs": ["geometry:data"], "parameters": {"domain": "point", "name": "value", "data_type": "float", "value": 0.0}},
        {"title": "Field Math", "opcode": "field_math", "inputs": ["geometry:data"], "outputs": ["geometry:data"], "parameters": {"domain": "point", "source": "value", "target": "value", "operation": "multiply", "value": 1.0}},
        {"title": "Map Field Domain", "opcode": "field_map_domain", "inputs": ["geometry:data"], "outputs": ["geometry:data"], "parameters": {"source_domain": "point", "target_domain": "face", "source": "value", "target": "value"}},
        {"title": "Cube", "opcode": "mesh_cube", "inputs": [], "outputs": ["mesh:data"]},
        {"title": "Grid Mesh", "opcode": "mesh_grid", "inputs": [], "outputs": ["mesh:data"]},
        {"title": "Cylinder", "opcode": "mesh_cylinder", "inputs": [], "outputs": ["mesh:data"]},
        {"title": "UV Sphere", "opcode": "mesh_uv_sphere", "inputs": [], "outputs": ["mesh:data"]},
        {"title": "Join Geometry", "opcode": "mesh_join", "inputs": ["geometry:data"], "outputs": ["mesh:data"]},
        {"title": "Transform Geometry", "opcode": "mesh_transform", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Extrude Faces", "opcode": "mesh_extrude_faces", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Subdivide", "opcode": "mesh_subdivide", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Bevel Edges", "opcode": "mesh_bevel_edges", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Delete Faces", "opcode": "mesh_delete_faces", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Weld", "opcode": "mesh_weld", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Compute Normals", "opcode": "mesh_compute_normals", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Generate UV", "opcode": "mesh_generate_uv", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Mesh Boolean", "opcode": "mesh_boolean", "inputs": ["mesh:data", "mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Smooth Geometry", "opcode": "mesh_smooth", "inputs": ["mesh:data"], "outputs": ["mesh:data"], "parameters": {"iterations": 1, "factor": 0.5}},
        {"title": "Displace Geometry", "opcode": "mesh_displace", "inputs": ["mesh:data"], "outputs": ["mesh:data"], "parameters": {"distance": 0.1, "field": ""}},
        {"title": "Voxel Remesh", "opcode": "mesh_voxel_remesh", "inputs": ["mesh:data"], "outputs": ["mesh:data"], "parameters": {"voxel_size": 0.1}},
        {"title": "Mesh to Volume", "opcode": "mesh_to_volume", "inputs": ["mesh:data"], "outputs": ["volume:data"], "parameters": {"resolution": 16}},
        {"title": "Volume to Mesh", "opcode": "volume_to_mesh", "inputs": ["volume:data"], "outputs": ["mesh:data"]},
        {"title": "Triangulate", "opcode": "mesh_triangulate", "inputs": ["mesh:data"], "outputs": ["mesh:data"]},
        {"title": "Merge", "opcode": "merge", "inputs": ["geometry:data"], "outputs": ["geometry:data"]},
        {"title": "Output", "opcode": "output", "inputs": ["geometry:data"], "outputs": []},
    ),
    "material": (
        {"title": "Scalar Parameter", "opcode": "parameter", "inputs": [], "outputs": ["value:float"]},
        {"title": "Vector Parameter", "opcode": "parameter", "inputs": [], "outputs": ["value:vec4"]},
        {"title": "Static Switch", "opcode": "static_switch", "inputs": ["false:any", "true:any"], "outputs": ["result:any"]},
        {"title": "Texture Sample", "opcode": "sample_texture", "inputs": ["uv:vec2"], "outputs": ["color:vec4"]},
        {"title": "Normal Map", "opcode": "sample_normal", "inputs": ["uv:vec2", "strength:float"], "outputs": ["normal:vec3"]},
        {"title": "Virtual Texture", "opcode": "virtual_texture", "inputs": ["uv:vec2"], "outputs": ["color:vec4"]},
        {"title": "Texture Coordinates", "opcode": "uv", "inputs": [], "outputs": ["uv:vec2"]},
        {"title": "Vertex Color", "opcode": "vertex_color", "inputs": [], "outputs": ["color:vec4"]},
        {"title": "Ramp", "opcode": "color_ramp", "inputs": ["factor:float"], "outputs": ["color:vec4"]},
        {"title": "Noise", "opcode": "noise", "inputs": ["position:vec3", "scale:float"], "outputs": ["value:float", "color:vec4"]},
        {"title": "Add", "opcode": "add", "inputs": ["a:any", "b:any"], "outputs": ["result:any"]},
        {"title": "Subtract", "opcode": "subtract", "inputs": ["a:any", "b:any"], "outputs": ["result:any"]},
        {"title": "Multiply", "opcode": "multiply", "inputs": ["a:any", "b:any"], "outputs": ["result:any"]},
        {"title": "Divide", "opcode": "divide", "inputs": ["a:any", "b:any"], "outputs": ["result:any"]},
        {"title": "Lerp", "opcode": "lerp", "inputs": ["a:any", "b:any", "alpha:float"], "outputs": ["result:any"]},
        {"title": "Clamp", "opcode": "clamp", "inputs": ["value:any", "min:float", "max:float"], "outputs": ["result:any"]},
        {"title": "One Minus", "opcode": "one_minus", "inputs": ["value:any"], "outputs": ["result:any"]},
        {"title": "Fresnel", "opcode": "fresnel", "inputs": ["normal:vec3", "power:float"], "outputs": ["factor:float"]},
        {"title": "Parallax", "opcode": "parallax", "inputs": ["height:float", "uv:vec2", "scale:float"], "outputs": ["uv:vec2"]},
        {"title": "Material Function", "opcode": "material_function", "inputs": ["input:any"], "outputs": ["result:any"]},
        {"title": "Surface Output", "opcode": "surface_output", "inputs": ["base_color:vec4", "roughness:float", "metallic:float"], "outputs": []},
    ),
    "shader": (
        {"title": "Attribute", "opcode": "attribute", "inputs": [], "outputs": ["value:any"]},
        {"title": "Uniform Parameter", "opcode": "parameter", "inputs": [], "outputs": ["value:any"]},
        {"title": "Texture Sample", "opcode": "sample_texture", "inputs": ["uv:vec2"], "outputs": ["color:vec4"]},
        {"title": "Math", "opcode": "math", "inputs": ["a:float", "b:float"], "outputs": ["result:float"]},
        {"title": "Vector Math", "opcode": "vector_math", "inputs": ["a:vec3", "b:vec3"], "outputs": ["result:vec3"]},
        {"title": "Static Switch", "opcode": "static_switch", "inputs": ["false:any", "true:any"], "outputs": ["result:any"]},
        {"title": "Shader Function", "opcode": "material_function", "inputs": ["input:any"], "outputs": ["result:any"]},
        {"title": "Shader Output", "opcode": "shader_output", "inputs": ["result:any"], "outputs": []},
    ),
    "animation_state": (
        {"title": "State", "opcode": "state", "inputs": ["enter:flow"], "outputs": ["exit:flow"]},
        {"title": "Clip Player", "opcode": "clip_player", "inputs": ["time:float", "rate:float"], "outputs": ["pose:pose"]},
        {"title": "Blend Space", "opcode": "blend_space", "inputs": ["x:float", "y:float"], "outputs": ["pose:pose"]},
        {"title": "Transition", "opcode": "transition", "inputs": ["condition:bool"], "outputs": ["flow:flow"]},
        {"title": "State Machine", "opcode": "animation_state_machine", "inputs": ["parameters:data"], "outputs": ["pose:pose"]},
        {"title": "Layered Blend Per Bone", "opcode": "layered_blend_per_bone", "inputs": ["base:pose", "layer:pose", "weight:float"], "outputs": ["pose:pose"]},
        {"title": "Apply Additive", "opcode": "apply_additive", "inputs": ["base:pose", "additive:pose", "weight:float"], "outputs": ["pose:pose"]},
        {"title": "Slot", "opcode": "animation_slot", "inputs": ["source:pose"], "outputs": ["pose:pose"]},
        {"title": "Save Cached Pose", "opcode": "cache_pose", "inputs": ["pose:pose"], "outputs": ["pose:pose"]},
        {"title": "Two Bone IK", "opcode": "two_bone_ik", "inputs": ["pose:pose", "goal:transform", "pole:vec3"], "outputs": ["pose:pose"]},
        {"title": "Output Pose", "opcode": "output_pose", "inputs": ["pose:pose"], "outputs": []},
    ),
    "audio": (
        {"title": "Wave Player", "opcode": "wave_player", "inputs": ["play:flow"], "outputs": ["audio:audio"]},
        {"title": "Random", "opcode": "random", "inputs": ["choices:audio[]"], "outputs": ["audio:audio"]},
        {"title": "Sequence", "opcode": "sequence", "inputs": ["clips:audio[]"], "outputs": ["audio:audio"]},
        {"title": "Mixer", "opcode": "mixer", "inputs": ["inputs:audio[]"], "outputs": ["audio:audio"]},
        {"title": "Switch", "opcode": "switch", "inputs": ["selector:int", "inputs:audio[]"], "outputs": ["audio:audio"]},
        {"title": "Crossfade", "opcode": "crossfade", "inputs": ["a:audio", "b:audio", "alpha:float"], "outputs": ["audio:audio"]},
        {"title": "Modulator", "opcode": "modulator", "inputs": ["audio:audio", "volume:float", "pitch:float"], "outputs": ["audio:audio"]},
        {"title": "Delay", "opcode": "delay", "inputs": ["audio:audio", "seconds:float"], "outputs": ["audio:audio"]},
        {"title": "Loop", "opcode": "loop", "inputs": ["audio:audio", "count:int"], "outputs": ["audio:audio"]},
        {"title": "Attenuation", "opcode": "attenuation", "inputs": ["audio:audio", "distance:float"], "outputs": ["audio:audio"]},
        {"title": "Envelope", "opcode": "envelope", "inputs": ["audio:audio"], "outputs": ["audio:audio", "envelope:float"]},
        {"title": "Filter", "opcode": "filter", "inputs": ["audio:audio", "cutoff:float"], "outputs": ["audio:audio"]},
        {"title": "Oscillator", "opcode": "oscillator", "inputs": ["frequency:float"], "outputs": ["audio:audio"]},
        {"title": "Noise", "opcode": "noise", "inputs": [], "outputs": ["audio:audio"]},
        {"title": "Sound Output", "opcode": "output", "inputs": ["audio:audio"], "outputs": []},
    ),
    "simulation": (
        {"title": "Emitter", "opcode": "emitter", "inputs": ["activate:bool"], "outputs": ["particles:stream"]},
        {"title": "Gravity", "opcode": "gravity", "inputs": ["stream:stream"], "outputs": ["stream:stream"]},
        {"title": "Wind Field", "opcode": "wind", "inputs": ["stream:stream"], "outputs": ["stream:stream"]},
        {"title": "Collision", "opcode": "collision", "inputs": ["stream:stream"], "outputs": ["stream:stream"]},
        {"title": "Solver Output", "opcode": "solver_output", "inputs": ["stream:stream"], "outputs": []},
    ),
    "gameplay": (
        {"title": "Read Input Axis", "opcode": "input.read_axis", "inputs": ["axis:string"], "outputs": ["result:vector2"], "parameters": {"axis": "Move"}},
        {"title": "Calculate Movement", "opcode": "movement.calculate_velocity", "inputs": ["direction:vector2", "speed:float", "acceleration:float", "target:string"], "outputs": ["result:vector3"], "parameters": {"speed": 6.0, "acceleration": 24.0, "target": "Self"}},
        {"title": "Set Actor Velocity", "opcode": "actor.set_velocity", "inputs": ["target:string", "velocity:vector3"], "outputs": ["result:any"], "parameters": {"target": "Self"}},
        {"title": "Enter Ragdoll", "opcode": "character.ragdoll", "inputs": ["target:string", "skeleton:string", "blend_seconds:float", "muscle_strength:float"], "outputs": ["result:any"], "parameters": {"target": "Self", "skeleton": "", "blend_seconds": 0.15, "muscle_strength": 0.0}},
        {"title": "Recover From Ragdoll", "opcode": "character.recover", "inputs": ["target:string", "skeleton:string", "recovery_seconds:float", "get_up_seconds:float", "face_up_clip:animation", "face_down_clip:animation"], "outputs": ["result:any"], "parameters": {"target": "Self", "skeleton": "", "recovery_seconds": 0.35, "get_up_seconds": 0.45, "face_up_clip": "", "face_down_clip": ""}},
        {"title": "Emit Gameplay Event", "opcode": "event.emit", "inputs": ["event:string", "payload:map"], "outputs": ["result:any"], "parameters": {"event": "Gameplay.Event", "payload": {}}},
        {"title": "Set Variable", "opcode": "variable.set", "inputs": ["name:string", "value:any"], "outputs": ["result:any"], "parameters": {"name": "Value", "value": 0}},
        {"title": "Add Variable", "opcode": "variable.add", "inputs": ["name:string", "amount:float"], "outputs": ["result:float"], "parameters": {"name": "Value", "amount": 1.0}},
        {"title": "Greater Than", "opcode": "branch.greater", "inputs": ["name:string", "threshold:float", "event:string"], "outputs": ["result:bool"], "parameters": {"name": "Value", "threshold": 0.0, "event": ""}},
        {"title": "Spawn Entity", "opcode": "entity.spawn", "inputs": ["name:string", "x:float", "y:float", "z:float"], "outputs": ["result:string"], "parameters": {"name": "Spawned", "x": 0.0, "y": 0.0, "z": 0.0}},
        {"title": "Get Component Position", "opcode": "component.get_position", "inputs": ["target:string"], "outputs": ["result:vector3"], "parameters": {"target": "Self"}},
        {"title": "Set Component Position", "opcode": "component.set_position", "inputs": ["target:string", "x:float", "y:float", "z:float"], "outputs": ["result:any"], "parameters": {"target": "Self", "x": 0.0, "y": 0.0, "z": 0.0}},
        {"title": "Set UI Text", "opcode": "ui.set_text", "inputs": ["text:string"], "outputs": ["result:string"], "parameters": {"text": "Text"}},
        {"title": "Play Audio", "opcode": "audio.play", "inputs": ["asset:string"], "outputs": ["result:any"], "parameters": {"asset": ""}},
        {"title": "Write Save Game", "opcode": "save.write", "inputs": [], "outputs": ["result:any"], "parameters": {}},
    ),
    "gameplay_components": (
        {"title": "Scene Component", "opcode": "scene_component", "inputs": ["parent:component"], "outputs": ["component:component"]},
        {"title": "Mesh Component", "opcode": "mesh_component", "inputs": ["parent:component"], "outputs": ["component:component"]},
        {"title": "Collider Component", "opcode": "collider_component", "inputs": ["parent:component"], "outputs": ["component:component"]},
    ),
    "control_rig": (
        {"title": "Control", "opcode": "control", "inputs": ["parent:transform"], "outputs": ["transform:transform"]},
        {"title": "Get Transform", "opcode": "get_transform", "inputs": ["item:name"], "outputs": ["transform:transform"]},
        {"title": "Set Transform", "opcode": "set_transform", "inputs": ["item:name", "transform:transform", "weight:float"], "outputs": ["pose:pose"]},
        {"title": "Two Bone IK", "opcode": "two_bone_ik", "inputs": ["pose:pose", "goal:transform", "pole:vec3"], "outputs": ["pose:pose"]},
        {"title": "FABRIK", "opcode": "fabrik", "inputs": ["pose:pose", "goal:transform"], "outputs": ["pose:pose"]},
        {"title": "Aim", "opcode": "aim", "inputs": ["transform:transform", "target:vec3"], "outputs": ["transform:transform"]},
        {"title": "Parent Constraint", "opcode": "parent_constraint", "inputs": ["source:transform", "target:transform"], "outputs": ["transform:transform"]},
        {"title": "Blend Transform", "opcode": "blend_transform", "inputs": ["a:transform", "b:transform", "weight:float"], "outputs": ["transform:transform"]},
        {"title": "Sequence", "opcode": "sequence", "inputs": ["execute:flow"], "outputs": ["then:flow"]},
        {"title": "Output Pose", "opcode": "output_pose", "inputs": ["pose:pose"], "outputs": []},
    ),
}


class GraphView(QGraphicsView):
    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        current = self.transform().m11()
        if 0.25 <= current * factor <= 3.0:
            self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
            self.scale(factor, factor)
        event.accept()


class AssetNodeGraphWidget(QWidget):
    changed = Signal()

    def __init__(
        self, graph_kind: str, parent=None, *, project_root: str | Path | None = None,
        database: AssetDatabase | None = None, asset_id: str = "",
    ) -> None:
        super().__init__(parent)
        self.setAccessibleName(f"{str(graph_kind).replace('_', ' ').title()} node graph editor")
        self.graph_kind = str(graph_kind)
        self.project_root = Path(project_root).expanduser().resolve() if project_root is not None else None
        self.database = database
        self.asset_id = str(asset_id)
        self._nodes: list[dict[str, Any]] = []
        self._connections: list[dict[str, str]] = []
        self._clipboard: dict[str, Any] = {"nodes": [], "connections": []}
        self._graph_extras: dict[str, Any] = {}
        root = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.node_search = QLineEdit(self)
        self.node_search.setAccessibleName("Search graph nodes")
        self.node_search.setPlaceholderText("Search nodes…")
        self.node_search.setClearButtonEnabled(True)
        self.node_palette = QComboBox(self)
        self.node_palette.setAccessibleName("Graph node palette")
        self.node_palette.setMinimumWidth(130)
        self.node_palette.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.node_palette.setMinimumContentsLength(12)
        add = QPushButton("+ Add Node")
        connect = QPushButton("Connect Selected")
        remove = QPushButton("Delete")
        frame = QPushButton("Frame All")
        self.target_platform = QComboBox(self); self.target_platform.addItems(["desktop", "windows", "linux", "macos", "mobile", "android", "ios", "web"])
        self.target_platform.setVisible(self.graph_kind in {"material", "shader"})
        self.choose_function = QPushButton("Choose Function...", self)
        self.choose_function.setVisible(self.graph_kind in {"material", "shader"})
        self.choose_function.setEnabled(database is not None and project_root is not None)
        toolbar.addWidget(self.node_search)
        toolbar.addWidget(self.node_palette)
        toolbar.addWidget(add)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        root.addLayout(toolbar)
        actions = QHBoxLayout()
        actions.addWidget(connect)
        actions.addWidget(remove)
        actions.addWidget(frame)
        root.addLayout(actions)
        if self.graph_kind in {"material", "shader"}:
            platform = QHBoxLayout()
            platform.addWidget(self.target_platform)
            platform.addWidget(self.choose_function)
            root.addLayout(platform)
        root.addWidget(self.summary)
        self.scene = QGraphicsScene(self)
        self.view = GraphView(self.scene, self)
        self.view.setAccessibleName("Interactive node graph canvas")
        self.view.setAccessibleDescription("Select, move, connect, copy, paste, and delete graph nodes.")
        self.view.setDragMode(QGraphicsView.RubberBandDrag)
        self.view.setRenderHint(QPainter.Antialiasing, True)
        self.view.setStyleSheet("background:#071018; border:1px solid #1b3040;")
        root.addWidget(self.view, 1)
        self.compile_feedback = QLabel("", self); self.compile_feedback.setWordWrap(True)
        self.compile_feedback.setVisible(self.graph_kind in {"material", "shader"}); root.addWidget(self.compile_feedback)
        parameter_header = QHBoxLayout()
        parameter_header.addWidget(QLabel("Selected Node Parameters"))
        add_parameter = QPushButton("+ Parameter", self); add_parameter.clicked.connect(self._add_parameter)
        remove_parameter = QPushButton("Remove Parameter", self); remove_parameter.clicked.connect(self._remove_parameter)
        parameter_header.addWidget(add_parameter); parameter_header.addWidget(remove_parameter); parameter_header.addStretch(1)
        root.addLayout(parameter_header)
        self.parameter_table = QTableWidget(0, 3, self)
        self.parameter_table.setAccessibleName("Selected graph node parameters")
        self.parameter_table.setHorizontalHeaderLabels(["Name", "Value", "Type"])
        self.parameter_table.setMaximumHeight(150)
        root.addWidget(self.parameter_table)
        self._parameter_loading = False
        self._refresh_palette()
        self.node_search.textChanged.connect(self._refresh_palette)
        self.node_search.returnPressed.connect(self.add_palette_node)
        add.clicked.connect(self.add_palette_node)
        connect.clicked.connect(self.connect_selected)
        remove.clicked.connect(self.delete_selected)
        frame.clicked.connect(self.frame_all)
        self.target_platform.currentTextChanged.connect(lambda _value: self._rebuild_scene())
        self.choose_function.clicked.connect(self._choose_function_asset)
        QShortcut(QKeySequence.Copy, self, activated=self.copy_selected)
        QShortcut(QKeySequence.Paste, self, activated=self.paste)
        QShortcut(QKeySequence.Delete, self, activated=self.delete_selected)
        self.scene.selectionChanged.connect(self._load_selected_parameters)
        self.parameter_table.itemChanged.connect(self._parameter_changed)

    def _refresh_palette(self) -> None:
        query = self.node_search.text().strip().casefold()
        current = self.node_palette.currentText()
        self.node_palette.clear()
        entries = GRAPH_NODE_LIBRARY.get(self.graph_kind, ())
        for entry in entries:
            title = str(entry["title"])
            if not query or query in title.casefold() or query in str(entry.get("opcode", "")).casefold():
                self.node_palette.addItem(title)
        match = self.node_palette.findText(current)
        if match >= 0:
            self.node_palette.setCurrentIndex(match)

    def add_palette_node(self) -> str:
        return self.add_node(self.node_palette.currentText())

    def load_graph(self, payload: dict[str, Any] | None) -> None:
        graph = dict(payload or {})
        if self.graph_kind == "procedural_geometry":
            rows = [dict(item) for item in graph.get("nodes") or [] if isinstance(item, dict)]
            self._nodes = [{
                "id": str(item.get("node_id") or item.get("id") or ""),
                "title": str(item.get("label") or item.get("title") or item.get("operation") or "Node"),
                "opcode": str(item.get("operation") or item.get("opcode") or ""),
                "inputs": ["geometry:data"] if item.get("inputs") else [],
                "outputs": ["geometry:data"],
                "x": float(item.get("x", 40.0)), "y": float(item.get("y", 40.0)),
                "parameters": deepcopy(dict(item.get("parameters") or {})),
                "enabled": bool(item.get("enabled", True)),
            } for item in rows]
            self._connections = [
                {"source": str(source), "target": str(item.get("node_id") or item.get("id") or "")}
                for item in rows for source in item.get("inputs") or []
            ]
            self._graph_extras = {key: deepcopy(value) for key, value in graph.items() if key not in {"nodes", "connections"}}
        else:
            self._nodes = [dict(item) for item in graph.get("nodes") or [] if isinstance(item, dict)]
            self._connections = [dict(item) for item in graph.get("connections") or [] if isinstance(item, dict)]
            self._graph_extras = {key: deepcopy(value) for key, value in graph.items()
                                  if key not in {"nodes", "connections"}}
        self._rebuild_scene()

    def graph(self) -> dict[str, Any]:
        self._capture_positions()
        if self.graph_kind == "procedural_geometry":
            incoming: dict[str, list[str]] = {str(node.get("id") or ""): [] for node in self._nodes}
            for edge in self._connections:
                incoming.setdefault(str(edge.get("target") or ""), []).append(str(edge.get("source") or ""))
            result = deepcopy(self._graph_extras)
            result.setdefault("schema", "tc.procedural_graph.v1")
            result.setdefault("name", "Procedural Graph")
            result.setdefault("graph_id", "procedural_graph")
            result.setdefault("seed", 0)
            result["nodes"] = [{
                "node_id": str(node.get("id") or ""),
                "operation": str(node.get("opcode") or ""),
                "inputs": incoming.get(str(node.get("id") or ""), []),
                "parameters": deepcopy(dict(node.get("parameters") or {})),
                "enabled": bool(node.get("enabled", True)),
                "label": str(node.get("title") or ""),
                "x": float(node.get("x", 0.0)), "y": float(node.get("y", 0.0)),
            } for node in self._nodes]
            known = {str(node.get("id") or "") for node in self._nodes}
            if str(result.get("output_node") or "") not in known:
                result["output_node"] = str(self._nodes[-1].get("id") or "") if self._nodes else ""
            result.setdefault("metadata", {})
            return result
        return {
            **({"kind": self.graph_kind} if self.graph_kind not in {"material", "shader"} else {}),
            **deepcopy(self._graph_extras),
            "nodes": [dict(item) for item in self._nodes],
            "connections": [dict(item) for item in self._connections],
        }

    def validation_issues(self) -> list[str]:
        identifiers = [str(item.get("id") or "") for item in self._nodes]
        issues = []
        if len(set(identifiers)) != len(identifiers) or "" in identifiers:
            issues.append("Graph node IDs must be present and unique.")
        known = set(identifiers)
        for edge in self._connections:
            if edge.get("source") not in known or edge.get("target") not in known:
                issues.append("Graph contains a connection to a missing node.")
        if self.graph_kind in {"material", "shader", "simulation", "procedural_geometry"} and _graph_has_cycle(known, self._connections):
            issues.append(f"{self.graph_kind.title()} graphs cannot contain dependency cycles.")
        return issues

    def compile_diagnostics(self) -> list[dict[str, Any]]:
        if self.graph_kind not in {"material", "shader"}:
            return []
        issues, _stats = analyze_material_graph(self.graph(), platform=self.target_platform.currentText())
        return [issue.to_dict() for issue in issues]

    def add_node(self, title: str = "") -> str:
        node_id = f"node_{uuid.uuid4().hex[:10]}"
        index = len(self._nodes)
        node_title = str(title or f"{self.graph_kind.title()} Node {index + 1}")
        descriptor = next(
            (entry for entry in GRAPH_NODE_LIBRARY.get(self.graph_kind, ()) if entry["title"] == node_title),
            {"opcode": node_title.casefold().replace(" ", "_"), "inputs": [], "outputs": []},
        )
        self._nodes.append({
            "id": node_id, "title": node_title, "opcode": str(descriptor["opcode"]),
            "inputs": list(descriptor.get("inputs") or ()), "outputs": list(descriptor.get("outputs") or ()),
            "x": float(40 + (index % 4) * 180), "y": float(40 + (index // 4) * 110),
            "parameters": deepcopy(dict(descriptor.get("parameters") or {})),
        })
        if self.graph_kind == "material" and descriptor["opcode"] == "parameter":
            self._nodes[-1]["parameters"]["value"] = (
                "#ffffff" if "value:vec4" in descriptor["outputs"] else .5
            )
        self._rebuild_scene()
        self.changed.emit()
        return node_id

    def _selected_node(self) -> dict[str, Any] | None:
        selected = [item for item in self.scene.selectedItems() if isinstance(item, QGraphicsRectItem)]
        if len(selected) != 1:
            return None
        node_id = str(selected[0].data(0) or "")
        return next((node for node in self._nodes if str(node.get("id") or "") == node_id), None)

    def _load_selected_parameters(self) -> None:
        self._parameter_loading = True
        self.parameter_table.setRowCount(0)
        node = self._selected_node()
        for name, value in sorted(dict(node.get("parameters") or {}).items()) if node else ():
            row = self.parameter_table.rowCount(); self.parameter_table.insertRow(row)
            self.parameter_table.setItem(row, 0, QTableWidgetItem(str(name)))
            self.parameter_table.setItem(row, 1, QTableWidgetItem(_render_json(value)))
            kind = QTableWidgetItem(type(value).__name__); kind.setFlags(kind.flags() & ~Qt.ItemIsEditable)
            self.parameter_table.setItem(row, 2, kind)
        self._parameter_loading = False

    def _add_parameter(self) -> None:
        node = self._selected_node()
        if node is None:
            return
        parameters = dict(node.get("parameters") or {})
        index = len(parameters) + 1
        name = f"parameter_{index}"
        while name in parameters:
            index += 1; name = f"parameter_{index}"
        parameters[name] = 0.0
        node["parameters"] = parameters
        self._load_selected_parameters(); self.changed.emit()

    def _remove_parameter(self) -> None:
        node = self._selected_node(); row = self.parameter_table.currentRow()
        if node is None or row < 0:
            return
        name = _table_text(self.parameter_table, row, 0)
        parameters = dict(node.get("parameters") or {}); parameters.pop(name, None); node["parameters"] = parameters
        self._load_selected_parameters(); self.changed.emit()

    def _parameter_changed(self, _item: QTableWidgetItem) -> None:
        if self._parameter_loading:
            return
        node = self._selected_node()
        if node is None:
            return
        parameters: dict[str, Any] = {}
        for row in range(self.parameter_table.rowCount()):
            name = _table_text(self.parameter_table, row, 0).strip()
            if name:
                parameters[name] = _parse_cell_value(_table_text(self.parameter_table, row, 1))
        node["parameters"] = parameters
        self._load_selected_parameters(); self._refresh_compile_feedback(); self.changed.emit()

    def _choose_function_asset(self) -> None:
        node = self._selected_node()
        if node is None or str(node.get("opcode") or "") != "material_function" or self.database is None or self.project_root is None:
            self.compile_feedback.setText("Select a Material Function or Shader Function node first.")
            return
        from tech_connector.ui.game_engine.asset_picker import AssetPickerDialog
        current = str(dict(node.get("parameters") or {}).get("function_asset_id") or "")
        picker = AssetPickerDialog(
            self.project_root, self.database, allowed_types=("tc.shader_graph",), current_asset_id=current,
            title="Choose Reusable Shader Function", parent=self,
        )
        if picker.exec() != QDialog.Accepted or not picker.selected_asset_id or picker.selected_asset_id == self.asset_id:
            return
        parameters = dict(node.get("parameters") or {}); parameters["function_asset_id"] = picker.selected_asset_id; node["parameters"] = parameters
        selected_id = str(node.get("id") or ""); self._rebuild_scene()
        for item in self.scene.items():
            if isinstance(item, QGraphicsRectItem) and str(item.data(0) or "") == selected_id:
                item.setSelected(True); break
        self.changed.emit()

    def copy_selected(self) -> bool:
        self._capture_positions()
        selected_ids = {
            str(item.data(0) or "")
            for item in self.scene.selectedItems() if isinstance(item, QGraphicsRectItem)
        }
        if not selected_ids:
            return False
        self._clipboard = {
            "nodes": [dict(node) for node in self._nodes if str(node.get("id") or "") in selected_ids],
            "connections": [
                dict(edge) for edge in self._connections
                if edge.get("source") in selected_ids and edge.get("target") in selected_ids
            ],
        }
        return True

    def paste(self) -> list[str]:
        source_nodes = list(self._clipboard.get("nodes") or ())
        if not source_nodes:
            return []
        replacements: dict[str, str] = {}
        pasted: list[dict[str, Any]] = []
        for source in source_nodes:
            node = dict(source)
            old_id = str(node.get("id") or "")
            new_id = f"node_{uuid.uuid4().hex[:10]}"
            replacements[old_id] = new_id
            node["id"] = new_id
            node["x"] = float(node.get("x", 0.0)) + 32.0
            node["y"] = float(node.get("y", 0.0)) + 32.0
            pasted.append(node)
        self._nodes.extend(pasted)
        for source in self._clipboard.get("connections") or ():
            edge = dict(source)
            edge["source"] = replacements.get(str(edge.get("source") or ""), "")
            edge["target"] = replacements.get(str(edge.get("target") or ""), "")
            if edge["source"] and edge["target"]:
                self._connections.append(edge)
        self._rebuild_scene()
        pasted_ids = list(replacements.values())
        for item in self.scene.items():
            if isinstance(item, QGraphicsRectItem) and str(item.data(0) or "") in pasted_ids:
                item.setSelected(True)
        self.changed.emit()
        return pasted_ids

    def frame_all(self) -> None:
        bounds = self.scene.itemsBoundingRect()
        if not bounds.isEmpty():
            self.view.fitInView(bounds.adjusted(-40, -40, 40, 40), Qt.KeepAspectRatio)

    def connect(
        self, source_id: str, target_id: str, *, source_pin: str = "", target_pin: str = "",
    ) -> bool:
        source = str(source_id)
        target = str(target_id)
        if not source or not target or source == target:
            return False
        known = {str(item.get("id") or "") for item in self._nodes}
        edge = {"source": source, "target": target}
        if source_pin: edge["source_pin"] = str(source_pin)
        if target_pin: edge["target_pin"] = str(target_pin)
        if source not in known or target not in known or edge in self._connections:
            return False
        self._connections.append(edge)
        self._rebuild_scene()
        self.changed.emit()
        return True

    def connect_selected(self) -> None:
        selected = [item for item in self.scene.selectedItems() if isinstance(item, QGraphicsRectItem)]
        if self.graph_kind == "material":
            selected_ids = {str(item.data(0) or "") for item in selected}
            if len(selected_ids) != 2:
                self.compile_feedback.setText("Select two nodes to choose a connection.")
                return
            pairs = self._available_connections(selected_ids)
            if not pairs:
                self.compile_feedback.setText("No compatible free input. Check types, occupied sockets or a cycle.")
                return
            names = [label for label, *_ in pairs]
            label, ok = QInputDialog.getItem(self, "Connect nodes", "Output to input", names, 0, False)
            if ok:
                _, source, target, output, socket = pairs[names.index(label)]
                self.connect(source, target, source_pin=output, target_pin=socket)
            return
        if len(selected) == 2:
            source_id, target_id = str(selected[0].data(0) or ""), str(selected[1].data(0) or "")
            by_id = {str(node.get("id") or ""): node for node in self._nodes}
            source_node, target_node = by_id.get(source_id, {}), by_id.get(target_id, {})
            source_pin = str(next(iter(source_node.get("outputs") or ()), "")).split(":", 1)[0]
            target_pin = str(next(iter(target_node.get("inputs") or ()), "")).split(":", 1)[0]
            self.connect(source_id, target_id, source_pin=source_pin, target_pin=target_pin)

    def _available_connections(self, selected_ids):
        """Offer both directions independent of Qt selection order."""
        nodes = [n for n in self._nodes if str(n.get("id")) in selected_ids]
        if len(nodes) != 2:
            return []
        used = {(e.get("target"), e.get("target_input") or e.get("target_pin")) for e in self._connections}
        links = []
        all_ids = {str(node.get("id")) for node in self._nodes}
        for a, b in (nodes, reversed(nodes)):
            source, target = str(a["id"]), str(b["id"])
            if _graph_has_cycle(all_ids, [*self._connections, {"source": source, "target": target}]):
                continue
            for output in a.get("outputs") or ():
                pin, _, from_type = str(output).partition(":")
                for entry in b.get("inputs") or ():
                    socket, _, to_type = str(entry).partition(":")
                    if (target, socket) in used:
                        continue
                    if from_type and to_type and from_type != to_type and "any" not in {from_type, to_type}:
                        continue
                    label = (f"{a.get('title') or source} [{source[:8]}] · {pin} → "
                             f"{b.get('title') or target} [{target[:8]}] · {socket}")
                    links.append((label, source, target, pin, socket))
        return links

    def delete_selected(self) -> None:
        selected_ids = {
            str(item.data(0) or "")
            for item in self.scene.selectedItems() if isinstance(item, QGraphicsRectItem)
        }
        if not selected_ids:
            return
        self._nodes = [item for item in self._nodes if str(item.get("id") or "") not in selected_ids]
        self._connections = [
            item for item in self._connections
            if item.get("source") not in selected_ids and item.get("target") not in selected_ids
        ]
        self._rebuild_scene()
        self.changed.emit()

    def _capture_positions(self) -> None:
        positions = {
            str(item.data(0) or ""): item.pos()
            for item in self.scene.items() if isinstance(item, QGraphicsRectItem)
        }
        for node in self._nodes:
            position = positions.get(str(node.get("id") or ""))
            if position is not None:
                for name, value in (("x", position.x()), ("y", position.y())):
                    if self.graph_kind not in {"material", "shader"} or value != float(node.get(name, 0.)):
                        node[name] = float(value)

    def _rebuild_scene(self) -> None:
        self.scene.clear()
        items: dict[str, QGraphicsRectItem] = {}
        node_issues: dict[str, list[Any]] = {}
        material_stats: dict[str, Any] = {}
        material_issues: list[Any] = []
        if self.graph_kind in {"material", "shader"}:
            material_issues, material_stats = analyze_material_graph(
                {"nodes": self._nodes, "connections": self._connections}, platform=self.target_platform.currentText(),
            )
            for issue in material_issues:
                if issue.subject:
                    node_issues.setdefault(issue.subject, []).append(issue)
        for node in self._nodes:
            ports = max(len(node.get("inputs") or ()), len(node.get("outputs") or ()))
            height = max(64, 42 + ports * 16)
            item = QGraphicsRectItem(QRectF(0, 0, 170, height))
            issues = node_issues.get(str(node.get("id") or ""), [])
            severity = "error" if any(issue.severity == "error" for issue in issues) else ("warning" if issues else "")
            item.setBrush(QColor("#3a1d25" if severity == "error" else ("#3a3017" if severity == "warning" else "#13283a")))
            item.setPen(QPen(QColor("#ff6178" if severity == "error" else ("#f5bd50" if severity == "warning" else "#4ba3d8")), 2.2 if severity else 1.4))
            item.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable)
            item.setData(0, str(node.get("id") or ""))
            item.setPos(float(node.get("x", 0.0)), float(node.get("y", 0.0)))
            label = QGraphicsSimpleTextItem(str(node.get("title") or "Node"), item)
            label.setBrush(QColor("#e7f6ff"))
            label.setPos(10, 8)
            if issues:
                badge = QGraphicsSimpleTextItem("! " + str(issues[0].message), item); badge.setBrush(QColor("#ffb5bf" if severity == "error" else "#ffd67a")); badge.setPos(10, height - 18)
            inputs = QGraphicsSimpleTextItem("\n".join(str(value).split(":", 1)[0] for value in node.get("inputs") or ()), item)
            inputs.setBrush(QColor("#8eb6ce"))
            inputs.setPos(10, 28)
            outputs = QGraphicsSimpleTextItem("\n".join(str(value).split(":", 1)[0] for value in node.get("outputs") or ()), item)
            outputs.setBrush(QColor("#78d6ad"))
            outputs.setPos(105, 28)
            self.scene.addItem(item)
            items[str(node.get("id") or "")] = item
        for edge in self._connections:
            source = items.get(str(edge.get("source") or ""))
            target = items.get(str(edge.get("target") or ""))
            if source is None or target is None:
                continue
            a = source.sceneBoundingRect().center()
            b = target.sceneBoundingRect().center()
            path = QPainterPath(a)
            midpoint = (a.x() + b.x()) * 0.5
            path.cubicTo(midpoint, a.y(), midpoint, b.y(), b.x(), b.y())
            self.scene.addPath(path, QPen(QColor("#6ee7b7"), 2.0))
        if self.graph_kind in {"material", "shader"}:
            self.summary.setText(f"{len(self._nodes)} nodes - {material_stats['estimated_alu']} ALU - {material_stats['texture_samples']} samples - {len(material_issues)} diagnostics")
            self.compile_feedback.setText("\n".join(
                f"{issue.severity.upper()} [{issue.subject or 'Graph'}] {issue.message}" for issue in material_issues
            ) or f"READY [{self.target_platform.currentText()}] No compile diagnostics.")
        else:
            self.summary.setText(f"{len(self._nodes)} nodes • {len(self._connections)} links")
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-80, -80, 80, 80))
        self._load_selected_parameters()

    def _refresh_compile_feedback(self) -> None:
        if self.graph_kind not in {"material", "shader"}:
            return
        issues, stats = analyze_material_graph(self.graph(), platform=self.target_platform.currentText())
        self.summary.setText(f"{len(self._nodes)} nodes - {stats['estimated_alu']} ALU - {stats['texture_samples']} samples - {len(issues)} diagnostics")
        self.compile_feedback.setText("\n".join(
            f"{issue.severity.upper()} [{issue.subject or 'Graph'}] {issue.message}" for issue in issues
        ) or f"READY [{self.target_platform.currentText()}] No compile diagnostics.")


def _graph_has_cycle(node_ids: set[str], connections: list[dict[str, str]]) -> bool:
    outgoing = {node_id: [] for node_id in node_ids}
    for edge in connections:
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source in outgoing and target in node_ids:
            outgoing[source].append(target)
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node_id: str) -> bool:
        if node_id in visiting:
            return True
        if node_id in visited:
            return False
        visiting.add(node_id)
        if any(visit(target) for target in outgoing.get(node_id, ())):
            return True
        visiting.remove(node_id)
        visited.add(node_id)
        return False

    return any(visit(node_id) for node_id in node_ids)
