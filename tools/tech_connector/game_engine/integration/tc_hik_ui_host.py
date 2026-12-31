"""Maya-like host facade allowing the literal HIK UI to edit a TC rig graph."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from uuid import uuid4

from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph, IDENTITY_MATRIX
from tech_connector.game_engine.authoring.rigging_workspace_service import (
    ALL_CHARACTER_SLOTS,
    CharacterDefinition,
    FACE_SLOTS,
    auto_map_character,
    validate_character_definition,
)
from tech_connector.game_engine.authoring.tc_rigging_host_adapter import TCRiggingHostAdapter, _checked_joint_slots
from tech_connector.game_engine.authoring.tc_rig_template_service import (
    default_character_template,
    instantiate_tc_rig_template,
)
from tech_connector.game_engine.authoring.quadruped_leg_rig_service import (
    create_quadruped_leg_rig,
)


_TWIST_LEAF_SLOTS = tuple(
    f"Leaf{side}{segment}{index}"
    for side in ("Left", "Right")
    for segment, count in (("ArmRoll", 3), ("ForearmRoll", 3), ("UpLegRoll", 3), ("LegRoll", 2))
    for index in range(1, count + 1)
)
_BODY_SLOTS = tuple(dict.fromkeys(ALL_CHARACTER_SLOTS + _TWIST_LEAF_SLOTS))


def _body_map() -> dict[str, dict[str, Any]]:
    return {slot: {"index": index, "joint": ""} for index, slot in enumerate(_BODY_SLOTS)}


def _face_map() -> dict[str, Any]:
    return {
        "LeftBrow": {"index": 0, "joints": []},
        "RightBrow": {"index": 1, "joints": []},
        "LeftEyelid": {"index": 10, "outer": {"joint": ""}, "upper": {"joints": []},
                        "inner": {"joint": ""}, "lower": {"joints": []}, "joints": []},
        "RightEyelid": {"index": 20, "outer": {"joint": ""}, "upper": {"joints": []},
                         "inner": {"joint": ""}, "lower": {"joints": []}, "joints": []},
        "LeftEye": {"index": 70, "joint": ""}, "RightEye": {"index": 71, "joint": ""},
        "LipChain": {"index": 30, "joints": []},
        "UpperLipCenter": {"index": 31, "joint": ""}, "LowerLipCenter": {"index": 32, "joint": ""},
        "LeftLipCorner": {"index": 33, "joint": ""}, "RightLipCorner": {"index": 34, "joint": ""},
        "Jaw": {"index": 40, "joint": ""}, "TongueChain": {"index": 50, "joints": []},
        "UpperTeeth": {"index": 60, "joint": ""}, "LowerTeeth": {"index": 61, "joint": ""},
        "NoseRoot": {"index": 80, "joint": ""}, "OtherFaceJoints": {"index": 100, "joints": []},
    }


class TCHikHostContext:
    def __init__(
        self,
        graph: EditableRigGraph,
        *,
        selection_provider: Callable[[], list[str]] | None = None,
        undo_callback: Callable[[str], None] | None = None,
        refresh_callback: Callable[[], None] | None = None,
    ):
        self.graph = graph
        self.adapter = TCRiggingHostAdapter(graph)
        self.selection_provider = selection_provider
        self.undo_callback = undo_callback
        self.refresh_callback = refresh_callback
        self.selection_ids: list[str] = []
        self.manual_selection: list[str] | None = None
        self.last_provider_selection: list[str] = []
        hik_metadata = self.graph.metadata.setdefault("hik_ui", {})
        self.metadata = hik_metadata.setdefault("modules", {})
        self.stored_connections = hik_metadata.setdefault("stored_connections", {})
        stored_definition = hik_metadata.get("character_definition")
        self.current_definition = (
            CharacterDefinition.from_dict(stored_definition)
            if isinstance(stored_definition, dict) and stored_definition.get("schema")
            else None
        )
        self.undo_chunk = ""

    def selection(self) -> list[str]:
        if self.selection_provider:
            provider_values = [str(value) for value in (self.selection_provider() or []) if value]
            if provider_values != self.last_provider_selection:
                self.last_provider_selection = provider_values
                self.manual_selection = None
            values = self.manual_selection if self.manual_selection is not None else provider_values
        else:
            values = self.manual_selection if self.manual_selection is not None else self.selection_ids
        return [str(value) for value in (values or []) if value]

    def changed(self) -> None:
        if self.refresh_callback:
            self.refresh_callback()

    def checkpoint(self, label: str) -> None:
        if not self.undo_chunk and self.undo_callback:
            self.undo_callback(str(label or "Rigging change"))

    def release(self) -> None:
        """Drop this editor's graph and viewer callbacks without unbinding a newer one."""
        global _context
        if _context is self:
            _context = None
        self.selection_provider = self.undo_callback = self.refresh_callback = None


_context: TCHikHostContext | None = None


def bind_tc_hik_host(
    graph: EditableRigGraph,
    *,
    selection_provider: Callable[[], list[str]] | None = None,
    undo_callback: Callable[[str], None] | None = None,
    refresh_callback: Callable[[], None] | None = None,
) -> TCHikHostContext:
    global _context
    _context = TCHikHostContext(
        graph,
        selection_provider=selection_provider,
        undo_callback=undo_callback,
        refresh_callback=refresh_callback,
    )
    return _context


def _ctx() -> TCHikHostContext:
    if _context is None:
        raise RuntimeError("The TC HIK host must be bound to The Entire Scene Viewer before use.")
    return _context


def _node_name(value: str) -> str:
    return str(value or "").split(".", 1)[0]


def _quadruped_rows() -> list[dict[str, Any]]:
    """Return the portable row contract consumed by skeleton detection."""
    rows = []
    for source in _ctx().adapter.scene_joints():
        row = copy.deepcopy(source)
        node_id = str(row.get("native_id") or row.get("id") or row.get("name") or "")
        row.setdefault("path", node_id)
        row.setdefault("name", node_id.rsplit("|", 1)[-1])
        row["attrs"] = copy.deepcopy(row.get("attrs") or row.get("attributes") or {})
        rows.append(row)
    return rows


class TCCmdsFacade:
    def about(self, **_kwargs):
        return "2026"

    def file(self, **_kwargs):
        return ""

    def commandPort(self, *_args, **kwargs):
        return bool(kwargs.get("q", False))

    def ls(self, *patterns, **kwargs):
        context = _ctx()
        selected = bool(kwargs.get("sl") or kwargs.get("selection"))
        node_type = str(kwargs.get("type") or "")
        values = context.selection() if selected else list(context.graph.nodes)
        if node_type == "joint":
            values = [value for value in values if value in context.graph.joints]
        elif node_type:
            values = [
                value for value in values
                if str(context.graph.nodes.get(value, {}).get("node_type") or "").lower().endswith(node_type.lower())
            ]
        if patterns:
            import fnmatch
            values = [value for value in values if any(fnmatch.fnmatch(value, str(pattern)) for pattern in patterns)]
        return values

    def objExists(self, value):
        node = _node_name(value)
        return node in _ctx().graph.nodes or node in _ctx().graph.joints

    def objectType(self, value):
        return self.nodeType(value)

    def nodeType(self, value):
        node = _node_name(value)
        if node in _ctx().graph.joints:
            return "joint"
        return str(_ctx().graph.nodes.get(node, {}).get("source_type") or
                   _ctx().graph.nodes.get(node, {}).get("node_type") or "transform")

    def listRelatives(self, value, **kwargs):
        context = _ctx()
        node = _node_name(value)
        parent_query = bool(kwargs.get("parent") or kwargs.get("p"))
        children_query = bool(kwargs.get("children") or kwargs.get("c"))
        requested_type = kwargs.get("type")
        if parent_query:
            parent = str(context.graph.joints.get(node, {}).get("parent_id") or
                         context.graph.nodes.get(node, {}).get("dag_parent_id") or "")
            return [parent] if parent else []
        values = []
        if children_query or kwargs.get("allDescendents") or kwargs.get("ad"):
            direct = [
                item_id for item_id, item in context.graph.nodes.items()
                if str(item.get("dag_parent_id") or "") == node
            ]
            values.extend(direct)
            if kwargs.get("allDescendents") or kwargs.get("ad"):
                queue = list(direct)
                while queue:
                    parent = queue.pop(0)
                    children = [item_id for item_id, item in context.graph.nodes.items()
                                if str(item.get("dag_parent_id") or "") == parent]
                    values.extend(children)
                    queue.extend(children)
        if requested_type == "joint":
            values = [value for value in values if value in context.graph.joints]
        elif requested_type == "constraint" or isinstance(requested_type, (list, tuple)):
            return [item_id for item_id, item in context.graph.constraints.items()
                    if str(item.get("target_id") or "") == node]
        return values

    def listConnections(self, value, **_kwargs):
        context = _ctx()
        node = _node_name(value)
        values = []
        for item_id, item in context.graph.connections.items():
            if node in {str(item.get("source_node") or ""), str(item.get("target_node") or "")}:
                values.append(item_id)
        for item_id, item in context.graph.constraints.items():
            if node == str(item.get("target_id") or "") or node in item.get("source_ids") or []:
                values.append(item_id)
        return values

    def connectionInfo(self, value, **_kwargs):
        node, _, attribute = str(value).partition(".")
        return any(
            str(item.get("target_node") or "") == node and str(item.get("target_attribute") or "") == attribute
            for item in _ctx().graph.connections.values()
        )

    def select(self, value=None, **kwargs):
        context = _ctx()
        values = [str(item) for item in value] if isinstance(value, (list, tuple)) else [str(value)] if value else []
        if kwargs.get("clear"):
            context.manual_selection = []
        elif kwargs.get("replace", kwargs.get("r", True)):
            context.manual_selection = values
        else:
            context.manual_selection = list(context.selection()) + values
        context.selection_ids = list(context.manual_selection or [])
        return values

    def warning(self, message):
        print("[TC HIK UI] " + str(message))

    def confirmDialog(self, **kwargs):
        print(f"[TC HIK UI] {kwargs.get('title', 'Notice')}: {kwargs.get('message', '')}")
        return str(kwargs.get("defaultButton") or (kwargs.get("button") or ["OK"])[0])

    def undoInfo(self, **kwargs):
        context = _ctx()
        if kwargs.get("openChunk"):
            context.undo_chunk = str(kwargs.get("chunkName") or "Rigging change")
            if context.undo_callback:
                context.undo_callback(context.undo_chunk)
        if kwargs.get("closeChunk"):
            context.undo_chunk = ""

    def xform(self, value, **kwargs):
        context = _ctx()
        node = _node_name(value)
        matrix = context.adapter._joint_world_matrix(node) if node in context.graph.joints else context.adapter._node_world_matrix(node)
        if kwargs.get("q") or kwargs.get("query"):
            if kwargs.get("t") or kwargs.get("translation"):
                return list(matrix[12:15])
            return matrix
        incoming = kwargs.get("matrix")
        if incoming and len(incoming) == 16:
            if node in context.graph.joints:
                context.graph.joints[node]["local_matrix"] = list(incoming)
            context.graph.nodes[node].setdefault("attributes", {})["matrix"] = list(incoming)
            context.graph.mark_node_dirty(node)
            context.changed()
        return None

    def setAttr(self, plug, *values, **_kwargs):
        node, _, attribute = str(plug).partition(".")
        if node in _ctx().graph.nodes:
            _ctx().graph.nodes[node].setdefault("attributes", {})[attribute] = values[0] if len(values) == 1 else list(values)
            _ctx().graph.mark_node_dirty(node)

    def attributeQuery(self, attribute, **kwargs):
        node = str(kwargs.get("node") or "")
        if kwargs.get("exists"):
            return attribute in (_ctx().graph.nodes.get(node, {}).get("attributes") or {})
        if kwargs.get("listEnum"):
            return [": ".join((_ctx().graph.nodes.get(node, {}).get("attributes") or {}).get(attribute + "Names") or [])]
        return None

    def _constraint_targets(self, value):
        return list(_ctx().graph.constraints.get(_node_name(value), {}).get("source_ids") or [])

    def orientConstraint(self, value, **kwargs):
        return self._constraint_targets(value) if kwargs.get("q") else []

    parentConstraint = orientConstraint
    pointConstraint = orientConstraint


class TCSetupHikFacade:
    DEFAULT_JOINT_MAP = _body_map()
    DEFAULT_FACE_JOINT_MAP = _face_map()
    DEFAULT_FACE_MAP = DEFAULT_FACE_JOINT_MAP

    def detect_scene_skeleton(self):
        from maya_tools.Rigging import skeleton_detection
        return skeleton_detection.classify_joint_rows(_quadruped_rows())

    def quadruped_module_plan(self):
        from maya_tools.Rigging import skeleton_detection
        return skeleton_detection.quadruped_module_plan(_quadruped_rows())

    def quadruped_mapping(self):
        from maya_tools.Rigging import skeleton_detection
        return skeleton_detection.quadruped_mapping(_quadruped_rows())

    def populate_default_face_map_from_scene(self, value=None):
        return copy.deepcopy(value or self.DEFAULT_FACE_JOINT_MAP)

    def guess_joint_map_from_root(self, root_joint, base_joint_map=None):
        if root_joint and root_joint not in _ctx().graph.joints:
            raise ValueError(f"Unknown Reference joint: {root_joint}")
        definition = auto_map_character(_ctx().adapter.scene_joints(), source_root=str(root_joint or ""))
        result = copy.deepcopy(base_joint_map or self.DEFAULT_JOINT_MAP)
        for slot in result:
            result[slot]["joint"] = definition.slots.get(slot, "")
        return result

    def create_rig_mapping(self, root_joint=None):
        """Return the same body/face mapping contract used by Maya."""
        roots = [node for node, row in _ctx().graph.joints.items() if not row.get("parent_id")]
        if not root_joint and len(roots) > 1:
            raise ValueError("Assign the Reference joint to choose one skeleton.")
        source_root = str(root_joint or (roots[0] if roots else ""))
        if not source_root:
            return None, None
        return self.guess_joint_map_from_root(source_root), self.populate_default_face_map_from_scene()

    def place_joints(self, joint_map, *, preview=False):
        """Refine mapped body pivots against one selected, closed native mesh."""
        context = _ctx()
        graph = context.graph
        definition = _definition_from_maps(
            {key: row for key, row in joint_map.items() if key not in FACE_SLOTS}, {}
        )
        by_node = _checked_joint_slots(definition, graph)

        meshes, selected = [], []
        for node in dict.fromkeys(context.selection()):
            if node in by_node:
                selected.append(by_node[node])
            elif graph.nodes.get(node, {}).get("node_type") in {"dag.mesh", "mesh"}:
                meshes.append(node)
            else:
                raise ValueError(f"Select only the body mesh and mapped body joints. Check {node}.")
        if len(meshes) != 1:
            raise ValueError("Select one closed mesh from the editable rig graph.")
        options = {"definition": definition, "mesh": meshes[0], "solver": "surface",
                   "preview": bool(preview), "selected_slots": selected or None}
        result = context.adapter._op_rig_place_joints(
            options, before_apply=lambda: context.checkpoint("Fit mapped skeleton")
        )
        if not result.ok:
            raise RuntimeError(result.message)
        if not preview:
            if not result.data["verified"] or not result.data["applied"]:
                raise RuntimeError("The native placement could not be verified.")
            context.changed()
        return dict(result.data, mesh=meshes[0])

    def set_t_pose(self, joint_map=None):
        definition = _definition_from_maps(joint_map or {}, {})
        _ctx().checkpoint("Set T-Pose")
        result = _ctx().adapter._op_rig_set_t_pose({"definition": definition})
        if not result.ok:
            raise RuntimeError(result.message)
        _ctx().changed()
        return result.to_dict()

    def set_quadruped_t_pose(self, mapping=None):
        """Apply the explicit HIK characterization pose, never a rig-build pose."""
        mapping = copy.deepcopy(mapping or self.quadruped_mapping())
        if str(mapping.get("skeleton_type") or "") != "quadruped":
            raise RuntimeError("A detected quadruped mapping is required.")
        definition = CharacterDefinition(
            "Quadruped",
            slots={
                str(slot): str(joint)
                for slot, joint in dict(mapping.get("hik_slots") or {}).items()
                if joint
            },
            metadata={"character_type": "quadruped", "pose_purpose": "humanik_characterization"},
        )
        _ctx().checkpoint("Set Quadruped HIK T-Pose")
        # The portable solver already treats HIK arm slots as world-X chains
        # and leg slots as world-Y chains.  Feeding the quadruped-specific map
        # provides the custom front/hind hierarchy route without changing the
        # established biped mapping or its default build behavior.
        result = _ctx().adapter._op_rig_set_t_pose({
            "definition": definition,
            "ground": False,
            "pose_matrices": {},
        })
        if not result.ok:
            raise RuntimeError(result.message)
        result.data.update({
            "skeleton_type": "quadruped",
            "purpose": "humanik_characterization",
            "front_limb_mode": "hik_arm_horizontal",
            "hind_limb_mode": "hik_leg_vertical",
            "applied_during_rig_build": False,
        })
        _ctx().changed()
        return result.to_dict()

    def setup_hik_character(self, character_name, joint_map, fbx_export_path="", namespace=""):
        definition = _definition_from_maps(joint_map, {})
        definition.name = str(character_name or "Character")
        definition.metadata.update({"export_path": str(fbx_export_path or ""), "namespace": str(namespace or "")})
        context = _ctx()
        _checked_joint_slots(definition, context.graph)
        validation = validate_character_definition(definition, context.adapter.scene_joints())
        if not validation.ok:
            raise ValueError(f"Review character assignments: {validation.to_dict()}")
        worlds = context.graph.evaluate_local().world_matrices
        definition.reference_pose = {node: list(worlds[node]) for node in definition.slots.values()}
        definition.source_root = definition.slots["Reference"]
        context.checkpoint("Create HIK character")
        context.current_definition = definition
        context.graph.metadata.setdefault("hik_ui", {})["character_definition"] = definition.to_dict()
        context.changed()
        return definition.to_dict()


def _definition_from_maps(body_map: dict[str, Any], face_map: dict[str, Any]) -> CharacterDefinition:
    slots = {}
    for slot, row in (body_map or {}).items():
        if isinstance(row, dict):
            joint = row.get("joint")
        elif isinstance(row, (list, tuple)):
            joint = row[0] if row else None
        else:
            joint = row
        if joint:
            if not isinstance(joint, str):
                raise ValueError(f"Invalid assignment for {slot}")
            slots[str(slot)] = joint
    for slot, row in (face_map or {}).items():
        if not isinstance(row, dict):
            continue
        if row.get("joint"):
            slots[str(slot)] = str(row["joint"])
        elif row.get("joints"):
            for index, joint in enumerate(row["joints"]):
                slots[f"{slot}{index + 1}"] = str(joint)
    return CharacterDefinition("Character", slots=slots)


_MODULE_KEYS = {
    "Root / Origin": "root", "Pelvis & Hips": "pelvis", "Spine": "spine", "Neck": "neck", "Head": "head",
    "Left Arm": "left_arm", "Right Arm": "right_arm", "Left Leg": "left_leg", "Right Leg": "right_leg",
    "Left Clavicle": "left_clavicle", "Right Clavicle": "right_clavicle",
    "Brows (Left)": "brows", "Brows (Right)": "brows", "Eyes Aim": "eyes",
    "Eyelids (Left)": "eyelids", "Eyelids (Right)": "eyelids", "Mouth & Lips": "mouth",
    "Tongue": "tongue", "Teeth": "teeth", "Other Face Joints": "face",
}


class TCCreateRigFacade:
    def quadruped_module_is_built(self, module_id):
        module_id = str(module_id or "")
        return any(
            str((row.get("attributes") or {}).get("rig_module") or "") == module_id
            for row in _ctx().graph.nodes.values()
        ) or any(
            str((row.get("settings") or {}).get("rig_module") or "") == module_id
            for row in _ctx().graph.constraints.values()
        )

    def build_quadruped_module(self, module, *, replace_existing=True):
        """Build a single module with the same validation as a full build."""
        result = self._build_quadruped_modules([module], replace_existing)
        return {"ok": True, "module": result["built_modules"][0], "created_ids": result["created_ids"]}

    @staticmethod
    def _stage_quadruped_module(adapter, module):
        spec = copy.deepcopy(module or {})
        module_id = str(spec.get("id") or "").strip()
        if not module_id:
            raise ValueError("Quadruped module id is required.")
        joints = [str(value) for value in spec.get("joints") or [] if value]
        missing = [joint for joint in joints if joint not in adapter.graph.joints]
        if missing:
            raise ValueError(f"Unknown quadruped joints for {module_id}: {', '.join(missing)}")
        created = []
        kind = str(spec.get("kind") or "controls")
        if kind == "ik_fk_limb":
            if len(joints) < 4:
                raise ValueError(f"{module_id} requires shoulder/hip, knee, hock/carpus, and paw joints.")
            result = create_quadruped_leg_rig(
                adapter.graph,
                joint_chain=joints[:4],
                module=module_id,
                pole_distance=float(spec.get("pole_distance", 5.0) or 5.0),
            )
            created.extend([result.foot_control, result.pole_control, result.hock_target, *result.solver_ids])
            # Paw digits remain deformation branches of the limb, but each
            # receives its own animator control as in the Maya quadruped rig.
            for chain in spec.get("toe_chains") or []:
                parent = result.foot_control
                for joint in chain:
                    control_id = f"{module_id}_{str(joint).rsplit('|', 1)[-1]}_ctrl"
                    control = adapter._op_rig_create_control({
                        "target": str(joint), "control_id": control_id,
                        "name": control_id, "parent": parent,
                        "shape": "circle", "module": module_id,
                    })
                    if not control.ok:
                        raise RuntimeError(control.message)
                    created.extend(control.created_ids)
                    parent = control_id
        else:
            parent = ""
            for joint in joints:
                control_id = f"{module_id}_{joint.rsplit('|', 1)[-1]}_ctrl"
                result = adapter._op_rig_create_control({
                    "target": joint, "control_id": control_id, "name": control_id,
                    "parent": parent, "shape": "circle", "module": module_id,
                })
                if not result.ok:
                    raise RuntimeError(result.message)
                created.extend(result.created_ids)
                parent = control_id
        return {
            "built": True, "kind": kind, "joints": joints,
            "rfl_joints": list(spec.get("rfl_joints") or []),
            "toe_chains": copy.deepcopy(spec.get("toe_chains") or []),
            "pole_distance": float(spec.get("pole_distance", 5.0) or 5.0),
            "created_ids": created,
        }

    def build_quadruped_rig(self, plan=None, module_ids=None):
        plan = copy.deepcopy(plan or setup_hik.quadruped_module_plan())
        detection = dict(plan.get("detection") or {})
        if detection.get("skeleton_type") != "quadruped":
            raise RuntimeError("The active DCC scene does not contain a complete role-tagged quadruped skeleton.")
        requested = {str(value) for value in (module_ids or []) if value}
        modules = [
            row for row in plan.get("modules") or []
            if not requested or str(row.get("id") or "") in requested
        ]
        if requested - {row["id"] for row in modules}:
            raise ValueError("Unknown quadruped module selection.")
        return self._build_quadruped_modules(modules, True)

    def _build_quadruped_modules(self, modules, replace_existing):
        context = _ctx()
        graph = context.graph
        mapping = setup_hik.quadruped_mapping()
        adapter = self._stage_skeleton(context)
        records, reused = {}, {}
        for spec in modules:
            key = str((spec or {}).get("id") or "").strip()
            if not key or key in records or key in reused:
                raise ValueError("Quadruped module IDs must be present and unique.")
            old = context.metadata.get(key) or {}
            if self.quadruped_module_is_built(key):
                if not replace_existing:
                    raise ValueError(f"Module already exists: {key}")
                if (not old.get("owner") or old.get("joints") != list(spec.get("joints") or [])
                        or old.get("kind") != (spec.get("kind") or "controls")
                        or old.get("toe_chains") != (spec.get("toe_chains") or [])
                        or old.get("pole_distance") != float(spec.get("pole_distance", 5.0) or 5.0)
                        or not self._build_intact(graph, old)):
                    raise ValueError(f"Review or remove the existing module before rebuilding {key}.")
                reused[key] = old
                continue
            records[key] = self._stage_quadruped_module(adapter, spec)
        if not records and not reused:
            raise ValueError("No quadruped modules available for this selection.")
        if records:
            generated, owner, _ = self._verify_build(context, adapter.graph)
            for key, record in records.items():
                record["owner"] = owner
                record["generated"] = {
                    group: [item for item in keys if self._module_tag(getattr(adapter.graph, group)[item]) == key]
                    for group, keys in generated.items()
                }
            self._commit_build(context, adapter.graph, generated, "Build Quadruped Rig")
            context.metadata.update(records)
            hik = graph.metadata["hik_ui"]
            hik["quadruped_mapping"] = copy.deepcopy(mapping)
            hik["character_type"] = "quadruped"
            self._refresh_build_graph(context)
        all_modules = {**reused, **records}
        return {
            "ok": True, "skeleton_type": "quadruped", "built_modules": list(all_modules),
            "created_ids": [item for record in records.values() for item in record["created_ids"]],
            "reused_modules": list(reused),
            "control_count": sum(
                graph.nodes[key].get("node_type") == "dag.control"
                for record in all_modules.values() for key in record["generated"]["nodes"]
            ),
        }

    @staticmethod
    def _module_tag(item):
        return (item.get("attributes") or item.get("settings") or {}).get("rig_module")

    def remove_quadruped_modules(self, module_ids):
        context = _ctx()
        graph = context.graph
        module_ids = tuple(str(key) for key in module_ids or ())
        owned = {name: set() for name in ("nodes", "constraints", "connections")}
        legacy = []
        for module_id in module_ids or []:
            record = context.metadata.get(str(module_id)) or {}
            if not record.get("owner"):
                if record.get("built") and record.get("kind"):
                    legacy.append(str(module_id))
                continue
            for group, keys in self._owned_records(graph, record).items():
                owned[group].update(keys)
        self._check_removal(graph, owned)
        removed = set().union(*owned.values())
        if removed or legacy:
            context.checkpoint("Remove Quadruped Modules")
            for group, keys in owned.items():
                for key in keys:
                    del getattr(graph, group)[key]
            for key in legacy:
                removed.update(context.adapter._remove_module(key))
            for key in module_ids:
                if key in legacy or (context.metadata.get(key) or {}).get("owner"):
                    context.metadata.pop(key, None)
            self._refresh_build_graph(context)
        return {"ok": True, "deleted_count": len(removed), "removed_ids": sorted(removed)}

    @staticmethod
    def _stage_skeleton(context):
        graph = context.graph
        # Stage against the skeleton. Module builders reuse named controls and
        # can change their parents and visibility. Keep live controls and large
        # mesh buffers out of this transaction.
        staged = EditableRigGraph(
            nodes={key: copy.deepcopy(graph.nodes[key]) for key in graph.joints},
            joints=copy.deepcopy(graph.joints),
        )
        staged._rebuild_sibling_order_cache()
        adapter = copy.copy(context.adapter)
        adapter.graph = staged
        return adapter

    @staticmethod
    def _verify_build(context, staged, assignments=None):
        graph = context.graph
        hik = graph.metadata["hik_ui"]
        errors = staged.validate()
        if errors:
            raise ValueError(f"Invalid generated hierarchy: {errors[:3]}")
        generated = {
            # Evaluation consumes constraints in authored dependency order.
            "nodes": [node for node in staged.nodes if node not in staged.joints],
            "constraints": list(staged.constraints),
            "connections": list(staged.connections),
        }
        owner = str(uuid4())
        shapes = hik.get("removed_control_shapes") or {}
        for group, keys in generated.items():
            collisions = set(keys).intersection(getattr(graph, group))
            if collisions:
                raise ValueError(f"Existing {group} would be replaced: {sorted(collisions)[:3]}")
            for key in keys:
                item = getattr(staged, group)[key]
                item["hik_owner"] = owner
                if assignments and group == "nodes" and shapes.get("assignments") == assignments:
                    item["attributes"].update(copy.deepcopy(shapes["controls"].get(key, {})))
        # Structural validation alone cannot detect double transforms. Check
        # the evaluated, fully connected candidate before taking an undo step.
        candidate = EditableRigGraph(
            nodes=dict(graph.nodes), joints=graph.joints, connections=dict(graph.connections),
            constraints=dict(graph.constraints), deformers=graph.deformers, skins=graph.skins,
            animation=graph.animation, metadata=graph.metadata,
        )
        for group, keys in generated.items():
            getattr(candidate, group).update({key: getattr(staged, group)[key] for key in keys})
        current = graph.evaluate_local()
        evaluated = candidate.evaluate_local()
        errors = candidate.validate() + current.errors + evaluated.errors
        if errors:
            raise ValueError(f"Cannot verify the generated rig: {errors[:3]}")
        worst = 0.0
        for node in graph.joints:
            before = current.world_matrices.get(node)
            after = evaluated.world_matrices.get(node)
            if before is None or after is None:
                raise ValueError(f"Cannot verify the bind matrix of {node}.")
            error = math.dist(before, after)
            if not math.isfinite(error) or error > 1e-6:
                raise ValueError(f"Rig would change the bind pose of {node} (matrix error {error:.6g}).")
            worst = max(worst, error)
        return generated, owner, worst

    @staticmethod
    def _commit_build(context, staged, generated, label):
        context.checkpoint(label)
        for group, keys in generated.items():
            getattr(context.graph, group).update({key: getattr(staged, group)[key] for key in keys})

    @staticmethod
    def _build_intact(graph, build):
        return all((getattr(graph, group).get(key) or {}).get("hik_owner") == build["owner"]
                   for group, keys in build["generated"].items() for key in keys)

    @staticmethod
    def _owned_records(graph, build):
        return {
            group: {key for key in build["generated"][group]
                    if (getattr(graph, group).get(key) or {}).get("hik_owner") == build["owner"]}
            for group in ("nodes", "constraints", "connections")
        }

    @staticmethod
    def _check_removal(graph, owned):
        nodes = owned["nodes"]
        if nodes.intersection(graph.joints):
            raise ValueError("A build record points to a skeleton joint. Review the scene.")
        for key, node in graph.nodes.items():
            if key not in nodes and node.get("dag_parent_id") in nodes:
                raise ValueError(f"Reparent {key} before removing this rig.")
        for key, row in graph.constraints.items():
            if key not in owned["constraints"] and (
                row.get("target_id") in nodes or nodes.intersection(row.get("source_ids") or ())
            ):
                raise ValueError(f"Disconnect constraint {key} before removing this rig.")
        for key, row in graph.connections.items():
            if key not in owned["connections"] and (
                row.get("source_node") in nodes or row.get("target_node") in nodes
            ):
                raise ValueError(f"Disconnect {key} before removing this rig.")
        for take in graph.animation.values():
            for layer in (take.get("layers") or {}).values():
                if any(curve.get("node_id") in nodes for curve in (layer.get("curves") or {}).values()):
                    raise ValueError("Rig controls have animation. Preserve the take before removal.")

    def create_rig_from_mapping(self, body_joint_map, face_joint_map):
        """Build a native TC rig from the Maya-compatible mapping contract."""
        definition = _definition_from_maps(body_joint_map or {}, face_joint_map or {})
        # CharacterDefinition validates scalar slots. Ordered facial chains
        # belong to the facial module and must survive the scene round trip.
        details = {slot: joint for slot, joint in definition.slots.items()
                   if slot not in ALL_CHARACTER_SLOTS}
        definition.slots = {slot: joint for slot, joint in definition.slots.items()
                            if slot in ALL_CHARACTER_SLOTS}
        context = _ctx()
        graph = context.graph
        hik = graph.metadata["hik_ui"]
        previous = _ctx().current_definition
        if previous and previous.slots.get("Reference") == definition.slots.get("Reference"):
            definition.name = previous.name
            definition.metadata = copy.deepcopy(previous.metadata)
            definition.reference_pose = {node: matrix for node, matrix in previous.reference_pose.items()
                                         if node in definition.slots.values()}
        definition.source_root = definition.slots.get("Reference", "")
        definition.metadata["face_mapping"] = copy.deepcopy(face_joint_map or {})
        definition.metadata["face_chain_slots"] = {
            slot: node for slot, node in details.items()
            if any(token in slot for token in ("Brow", "Eyelid", "Lip", "Tongue"))
        }
        definition.metadata["extension_slots"] = {
            slot: node for slot, node in details.items()
            if slot not in definition.metadata["face_chain_slots"]
        }
        assignments = {**definition.slots, **details}
        build = hik.get("mapping_build") or {}
        if build.get("owner"):
            if assignments != build["assignments"]:
                raise ValueError("Remove the existing rig before building a different mapping.")
            _checked_joint_slots(definition, graph)
            if not self._build_intact(graph, build):
                raise ValueError("The existing build is incomplete. Remove it before rebuilding.")
            if graph.validate():
                raise ValueError("Repair the scene hierarchy before reusing the rig.")
            return context.adapter._ok(
                "rig.build_full", "Verified existing rig. No controls were replaced.",
                data={"modules": list(build["modules"]), "reused": True},
            ).to_dict()

        adapter = self._stage_skeleton(context)
        staged = adapter.graph
        result = adapter._op_rig_build_full({
            "definition": definition.to_dict(),
            "options": {"set_t_pose": False, "ground": False},
        })
        if not result.ok:
            raise RuntimeError(result.message)
        generated, owner, worst = self._verify_build(context, staged, assignments)
        result.data["max_bind_matrix_error"] = worst
        self._commit_build(context, staged, generated, "Build Full Rig From Mapping")
        context.current_definition = definition
        hik["character_definition"] = definition.to_dict()
        hik["mapping_build"] = {
            "owner": owner, "generated": generated, "assignments": assignments,
            "previous_identity": graph.metadata.get("rig_mapping_identity"),
            "body_mapping_count": len(body_joint_map or {}),
            "face_mapping_count": len(face_joint_map or {}),
            "modules": list(result.data.get("modules") or []),
        }
        if "rig_mapping_identity" in staged.metadata:
            graph.metadata["rig_mapping_identity"] = staged.metadata["rig_mapping_identity"]
        self._refresh_build_graph(context)
        return result.to_dict()

    @staticmethod
    def _refresh_build_graph(context):
        context.graph._rebuild_sibling_order_cache()
        context.graph.invalidate_evaluation_schedule()
        context.graph.invalidate_evaluated_outputs()
        context.changed()

    def hik_map_to_rig_args(self, body_map, face_map):
        definition = _definition_from_maps(body_map, face_map)
        _ctx().current_definition = definition
        _ctx().graph.metadata.setdefault("hik_ui", {})["character_definition"] = definition.to_dict()
        return [definition.to_dict(), copy.deepcopy(face_map)]

    def _build(self, module, body_map, face_map=None, **options):
        definition = _definition_from_maps(body_map, face_map or {})
        result = _ctx().adapter._build_module(_MODULE_KEYS.get(module, module), definition, options)
        if not result.ok:
            raise RuntimeError(result.message)
        _ctx().metadata[module] = {"built": True, "joints": list(definition.slots.values()), **options}
        _ctx().changed()
        return result.to_dict()

    def rig_arm_module(self, side, body_map, parent_ctrl=None):
        return self._build("left_arm" if str(side).lower().startswith("l") else "right_arm", body_map, parent=parent_ctrl)

    def rig_leg_module(self, side, body_map, parent_ctrl=None):
        return self._build("left_leg" if str(side).lower().startswith("l") else "right_leg", body_map, parent=parent_ctrl)

    def rig_clavicle_module(self, side, body_map, parent_ctrl=None):
        module = "left_clavicle" if str(side).lower().startswith("l") else "right_clavicle"
        # TC clavicles use controls on the mapped shoulder joint.
        slot = "LeftShoulder" if module.startswith("left") else "RightShoulder"
        joint = str((body_map.get(slot) or {}).get("joint") or "")
        if not joint:
            return {}
        result = _ctx().adapter._op_rig_create_control({"target": joint, "module": module, "parent": parent_ctrl or ""})
        _ctx().metadata[module] = {"built": result.ok, "joints": [joint], "parent": parent_ctrl or ""}
        _ctx().changed()
        return result.to_dict()

    def rig_root_module(self, body_map, parent_ctrl=None): return self._build("root", body_map, parent=parent_ctrl)
    def rig_pelvis_module(self, body_map, parent_ctrl=None): return self._build("pelvis", body_map, parent=parent_ctrl)
    def rig_spine_module(self, body_map, parent_ctrl=None): return self._build("spine", body_map, parent=parent_ctrl)
    def rig_neck_module(self, body_map, parent_ctrl=None): return self._build("neck", body_map, parent=parent_ctrl)
    def rig_head_module(self, body_map, face_map=None, parent_ctrl=None): return self._build("head", body_map, face_map, parent=parent_ctrl)

    def _face(self, module, face_map, parent=None, side=""):
        definition = _definition_from_maps({}, face_map)
        if side:
            side_name = "Left" if str(side).lower().startswith("l") else "Right"
            definition.slots = {
                slot: joint for slot, joint in definition.slots.items()
                if slot.startswith(side_name)
            }
        module_key = f"{side}_{module}" if side else module
        created = []
        tokens = {
            "brows": ("Brow",), "eyes": ("Eye",), "eyelids": ("Lid",),
            "mouth": ("Lip", "Jaw"), "tongue": ("Tongue",), "teeth": ("Teeth",),
            "face": ("Brow", "Eye", "Lid", "Lip", "Jaw", "Tongue", "Teeth", "Nose"),
        }[module]
        for slot, joint in definition.slots.items():
            if not any(token in slot for token in tokens):
                continue
            control = f"{module_key}_{slot}_ctrl"
            if control in _ctx().graph.nodes:
                continue
            result = _ctx().adapter._op_rig_create_control({
                "target": joint, "control_id": control, "name": control,
                "shape": "circle", "size": 0.25, "module": module_key,
                "parent": parent or "",
            })
            created.extend(result.created_ids)
        _ctx().metadata[module_key] = {
            "built": bool(created), "joints": list(definition.slots.values()), "parent": parent or ""
        }
        _ctx().changed()
        return {"ok": True, "created_ids": created, "module": module_key}

    def rig_brows_module(self, side, face_map, parent_ctrl=None): return self._face("brows", face_map, parent_ctrl, side)
    def rig_eyes_module(self, face_map, parent_ctrl=None): return self._face("eyes", face_map, parent_ctrl)
    def rig_eyelids_module(self, side, face_map, parent_ctrl=None): return self._face("eyelids", face_map, parent_ctrl, side)
    def rig_mouth_module(self, face_map, parent_ctrl=None, jaw_ctrl=None): return self._face("mouth", face_map, parent_ctrl)
    def rig_tongue_module(self, face_map, parent_ctrl=None): return self._face("tongue", face_map, parent_ctrl)
    def rig_teeth_module(self, face_map, parent_ctrl=None, jaw_ctrl=None): return self._face("teeth", face_map, parent_ctrl)
    def rig_other_face_module(self, face_map, parent_ctrl=None, jaw_ctrl=None, jaw_joint=None): return self._face("face", face_map, parent_ctrl)

    def create_joint_controls(self, joint_list=None, control_shape="circle", root_parent=None, **_kwargs):
        _ctx().checkpoint("Create joint controls")
        rows = []
        for joint in joint_list or []:
            result = _ctx().adapter._op_rig_create_control({
                "target": joint, "shape": control_shape, "parent": root_parent or "", "module": "custom",
            })
            if result.ok and result.created_ids:
                rows.append({"ctrl": result.created_ids[0], "joint": joint})
        _ctx().changed()
        return rows

    def create_space_switch(self, driven, targets, attr_name="space", constraint_type="parent", **_kwargs):
        _ctx().checkpoint("Create space switch")
        result = _ctx().adapter._op_rig_create_space_switch({
            "driven": driven, "targets": targets, "names": [str(value) for value in targets], "mode": constraint_type,
        })
        _ctx().changed()
        return result.to_dict()

    def create_joints_along_curve(self, curve, joint_count=5, keep_attached=True, name_prefix=None, **_kwargs):
        _ctx().checkpoint("Create joints along curve")
        result = _ctx().adapter._op_rig_create_curve_joints({
            "curve": curve,
            "joint_count": int(joint_count),
            "keep_attached": bool(keep_attached),
            "name_prefix": name_prefix,
        })
        if not result.ok:
            raise RuntimeError(result.message)
        _ctx().changed()
        return result.data

    def setup_surface_rig_with_drivers(self, joint_list=None, joint_chain=None, **kwargs):
        chain = list(joint_list or joint_chain or [])
        _ctx().checkpoint("Create surface rig")
        payload = {
            "joint_chain": chain,
            "width": max(0.001, abs(float(kwargs.get("offset", 0.5) or 0.5))),
            "control_count": len(kwargs.get("driver_follicle_indices") or []) or len(chain),
            "region": str(kwargs.get("region") or "surface"),
            "side": str(kwargs.get("side") or ""),
            "name": str(kwargs.get("loft_name") or "surface"),
            "parent": str(kwargs.get("root_parent") or ""),
        }
        result = _ctx().adapter._op_rig_create_ribbon(payload)
        if not result.ok:
            raise RuntimeError(result.message)
        _ctx().changed()
        return result.to_dict()

    def dynamic_module_spec(self, joints, parent=None, **settings):
        spec = {"joints": [str(joint) for joint in joints], "parent": str(parent) if parent else None}
        spec.update(settings)
        return spec

    def get_dynamic_rig_modules(self):
        records = _ctx().graph.metadata.setdefault("hik_ui", {}).setdefault("dynamic_modules", [])
        return copy.deepcopy(sorted(records, key=lambda record: int(record.get("order", 0))))

    def register_dynamic_rig_module(self, module_id, module_type, build_spec, build_now=True):
        module_id = str(module_id or "").strip()
        if not module_id:
            raise ValueError("A unique module name is required.")
        if module_type not in {"controls", "surface_rig", "arm", "leg"}:
            raise ValueError(f"Unsupported dynamic rig module type: {module_type}")
        records = _ctx().graph.metadata.setdefault("hik_ui", {}).setdefault("dynamic_modules", [])
        if any(record.get("module_id") == module_id for record in records):
            raise ValueError(f"Dynamic rig module already exists: {module_id}")
        spec = copy.deepcopy(build_spec or {})
        joints = [str(joint) for joint in spec.get("joints") or []]
        missing = [joint for joint in joints if joint not in _ctx().graph.joints]
        if missing:
            raise ValueError(f"Unknown joints for {module_id}: {', '.join(missing)}")
        record = {
            "module_id": module_id, "module_type": module_type, "build_spec": spec,
            "order": len(records) + 1, "generated_nodes": [], "built": False, "enabled": True,
        }
        if build_now:
            record["generated_nodes"] = self._build_dynamic_rig_module(record)
            record["built"] = True
        records.append(record)
        _ctx().changed()
        return copy.deepcopy(record)

    def _build_dynamic_rig_module(self, record):
        spec = record["build_spec"]
        joints = [str(joint) for joint in spec.get("joints") or []]
        module = str(record["module_id"])
        kind = record["module_type"]
        _ctx().checkpoint(f"Build {module}")
        if kind == "surface_rig":
            result = self.setup_surface_rig_with_drivers(
                joint_list=joints, root_parent=spec.get("parent"),
                loft_name=spec.get("loft_name"), offset=spec.get("offset", 0.5),
                driver_follicle_indices=spec.get("driver_follicle_indices"),
                side=spec.get("side"), region=spec.get("region"),
            )
            return list(result.get("created_ids") or [])
        if kind == "controls":
            created = []
            for joint in joints:
                result = _ctx().adapter._op_rig_create_control({
                    "target": joint, "control_id": f"{module}_{joint}_ctrl", "module": module,
                    "shape": spec.get("control_shape", "circle"),
                    "parent": spec.get("parent") or "",
                    "constrain": bool(spec.get("keep_constraint", True)),
                })
                if not result.ok:
                    raise RuntimeError(result.message)
                created.extend(result.created_ids)
            return created
        required = 3 if kind == "arm" else 4
        if len(joints) < required:
            raise ValueError(f"{kind.title()} module requires at least {required} ordered joints.")
        result = _ctx().adapter._op_rig_create_ik_fk_limb({
            "start": joints[0], "mid": joints[1], "end": joints[2],
            "module": module, "parent": spec.get("parent") or "",
        })
        if not result.ok:
            raise RuntimeError(result.message)
        return list(result.created_ids)

    def inspect_dynamic_rig_module(self, record):
        graph = _ctx().graph
        created = set(record.get("generated_nodes") or [])
        return {
            "node_count": sum(node in graph.nodes for node in created),
            "constraints": [key for key in created if key in graph.constraints],
            "connections": [],
        }

    def get_external_rig_systems(self, discover_live=True):
        # A TC graph has no Maya DAG to discover; registered modules are above.
        return []

    def _ensure_space_switch(self, driven, targets, mode, module):
        graph = _ctx().graph
        valid_targets = [target for target in targets if target in graph.nodes]
        if driven not in graph.nodes or not valid_targets:
            return 0
        for item in graph.constraints.values():
            settings = item.get("settings") or {}
            if item.get("target_id") == driven and settings.get("auto_space_switch") == module:
                item["source_ids"] = list(valid_targets)
                settings["space_names"] = list(valid_targets)
                settings["weights"] = [1.0] + [0.0] * (len(valid_targets) - 1)
                return 0
        result = _ctx().adapter._op_rig_create_space_switch({
            "driven": driven, "targets": valid_targets, "names": valid_targets,
            "mode": mode, "module": module,
        })
        if result.created_ids:
            graph.constraints[result.created_ids[0]].setdefault("settings", {})["auto_space_switch"] = module
        return len(result.created_ids)

    def create_arm_space_switches(self, side, body_joint_map=None):
        prefix = "left" if str(side).lower().startswith("l") else "right"
        module = f"{prefix}_arm"
        core = [f"{prefix}_clavicle_LeftShoulder_ctrl" if prefix == "left" else f"{prefix}_clavicle_RightShoulder_ctrl",
                "spine_Spine_ctrl", "pelvis_Hips_ctrl", "root_Reference_ctrl"]
        count = self._ensure_space_switch(f"{module}_pole_ctrl", [f"{module}_ik_ctrl", *core], "parent", module)
        count += self._ensure_space_switch(f"{module}_ik_ctrl", core, "parent", module)
        upper = "l_upperarm" if prefix == "left" else "r_upperarm"
        count += self._ensure_space_switch(f"{module}_{upper}_fk_ctrl", core, "orient", module)
        return count

    def create_leg_space_switches(self, side, body_joint_map=None):
        prefix = "left" if str(side).lower().startswith("l") else "right"
        module = f"{prefix}_leg"
        core = ["pelvis_Hips_ctrl", "root_Reference_ctrl"]
        count = self._ensure_space_switch(f"{module}_pole_ctrl", [f"{module}_ik_ctrl", *core], "parent", module)
        count += self._ensure_space_switch(f"{module}_ik_ctrl", core, "parent", module)
        thigh = "l_thigh" if prefix == "left" else "r_thigh"
        count += self._ensure_space_switch(f"{module}_{thigh}_fk_ctrl", core, "orient", module)
        return count
    def delete_unused_scaffold_nodes(self): return 0
    def store_all_control_cv_positions(self):
        positions = {
            node_id: copy.deepcopy((node.get("attributes") or {}).get("control_cv_positions"))
            for node_id, node in _ctx().graph.nodes.items()
            if (node.get("attributes") or {}).get("control_cv_positions") is not None
        }
        _ctx().graph.metadata.setdefault("hik_ui", {})["control_cv_positions"] = positions
        return copy.deepcopy(positions)

    def restore_all_control_cv_positions(self):
        positions = (_ctx().graph.metadata.get("hik_ui") or {}).get("control_cv_positions") or {}
        restored = 0
        for node_id, values in positions.items():
            if node_id in _ctx().graph.nodes:
                _ctx().graph.nodes[node_id].setdefault("attributes", {})["control_cv_positions"] = copy.deepcopy(values)
                _ctx().graph.mark_node_dirty(node_id)
                restored += 1
        if restored:
            _ctx().changed()
        return restored

    def get_module_controls(self, module):
        key = _MODULE_KEYS.get(module, str(module).lower().replace(" ", "_"))
        return [node_id for node_id, node in _ctx().graph.nodes.items()
                if str((node.get("attributes") or {}).get("rig_module") or "") == key]

    def save_module_metadata(self, module, data):
        _ctx().metadata[str(module)] = copy.deepcopy(data)
        return True

    def load_module_metadata(self, module): return copy.deepcopy(_ctx().metadata.get(str(module), {}))
    def get_all_module_metadata(self): return copy.deepcopy(_ctx().metadata)
    def clear_module_metadata(self, module): _ctx().metadata.pop(str(module), None)

    def store_rig_connections(self, controls, module):
        result = _ctx().adapter._op_rig_store_connections({"module": str(module)})
        _ctx().stored_connections[str(module)] = copy.deepcopy(result.data)
        return result.data

    def restore_rig_connections(self, module):
        data = _ctx().stored_connections.get(str(module), {})
        result = _ctx().adapter._op_rig_restore_connections({"module": str(module), **data})
        return len(result.changed_ids)

    def _remove(self, module):
        result = _ctx().adapter._op_rig_remove_module({"module": _MODULE_KEYS.get(module, module)})
        _ctx().metadata.pop(str(module), None)
        _ctx().changed()
        return len(result.removed_ids)

    def remove_arm_module(self, side, _body): return self._remove("left_arm" if str(side).startswith("l") else "right_arm")
    def remove_leg_module(self, side, _body): return self._remove("left_leg" if str(side).startswith("l") else "right_leg")
    def remove_clavicle_module(self, side, _body): return self._remove("left_clavicle" if str(side).startswith("l") else "right_clavicle")
    def remove_root_module(self, _body): return self._remove("root")
    def remove_pelvis_module(self, _body): return self._remove("pelvis")
    def remove_spine_module(self, _body): return self._remove("spine")
    def remove_neck_module(self, _body): return self._remove("neck")
    def remove_head_module(self, _body): return self._remove("head")
    def remove_brows_module(self, side, _face): return self._remove(("l" if str(side).startswith("l") else "r") + "_brows")
    def remove_eyes_module(self, _face): return self._remove("eyes")
    def remove_eyelids_module(self, side, _face): return self._remove(("l" if str(side).startswith("l") else "r") + "_eyelids")
    def remove_mouth_module(self, _face): return self._remove("mouth")
    def remove_tongue_module(self, _face): return self._remove("tongue")
    def remove_teeth_module(self, _face): return self._remove("teeth")
    def remove_other_face_module(self, _face): return self._remove("face")

    def remove_full_rig(self, _body, _face=None):
        context = _ctx()
        graph = context.graph
        hik = graph.metadata["hik_ui"]
        build = hik.get("mapping_build") or {}
        owner = build.get("owner")
        if owner:
            reference = _definition_from_maps(_body, {}).slots.get("Reference")
            if not reference or build["assignments"].get("Reference") != reference:
                raise ValueError("Select the Reference of the rig you want to remove.")
            owned = self._owned_records(graph, build)
            self._check_removal(graph, owned)
            nodes = owned["nodes"]
            context.checkpoint("Remove Full Rig")
            hik["removed_control_shapes"] = {
                "assignments": build["assignments"],
                "controls": {
                    key: {name: copy.deepcopy(value) for name, value in graph.nodes[key]["attributes"].items()
                          if name in ("control_cv_positions", "control_shape", "control_size")}
                    for key in nodes if graph.nodes[key].get("node_type") == "dag.control"
                },
            }
            for group, keys in owned.items():
                for key in keys:
                    del getattr(graph, group)[key]
            if build["previous_identity"] is None:
                graph.metadata.pop("rig_mapping_identity", None)
            else:
                graph.metadata["rig_mapping_identity"] = build["previous_identity"]
            del hik["mapping_build"]
            self._refresh_build_graph(context)
            return sum(map(len, owned.values()))

        # A second Remove must never fall through to tag-based legacy cleanup
        # after a tracked rig was removed.
        if "removed_control_shapes" in hik and not build:
            return 0
        # Older single-character scenes stored module tags without ownership.
        if sum(not row.get("parent_id") for row in graph.joints.values()) > 1:
            raise ValueError("This legacy scene has multiple skeletons. Remove modules individually.")
        removed = 0
        modules = set(_MODULE_KEYS.values()) | {
            "l_brows", "r_brows", "eyes", "l_eyelids", "r_eyelids",
            "mouth", "tongue", "teeth", "face", "fingers", "nose",
        }
        for module in sorted(modules):
            removed += self._remove(module)
        return removed


class TCRigTemplateFacade:
    DEFAULT_BIPED_RIG_TEMPLATE = default_character_template()
    DEFAULT_QUADRUPED_RIG_TEMPLATE = default_character_template(quadruped=True)

    def load_quadruped_rig_template(self, template_path=None, namespace="", reference=False, **_kwargs):
        if reference:
            raise ValueError("TC skeleton templates are instantiated locally and cannot be referenced.")
        context = _ctx()
        context.checkpoint("Load TC quadruped skeleton template")
        result = instantiate_tc_rig_template(
            context.graph,
            template_path=template_path or self.DEFAULT_QUADRUPED_RIG_TEMPLATE,
            namespace=namespace,
            require_quadruped=True,
        )
        slots = result["joint_map"]
        result.update(ok=True, schema="tech_connector.quadruped_rig.v1", reference=False,
                      joint_count=len(slots), quadruped_roots=[slots["root"]], leg_count=4,
                      sample_joints=result["joint_ids"][:40])
        context.changed()
        return result

    def load_biped_rig_template(self, template_path=None, namespace="", reference=False, **_kwargs):
        if reference:
            raise ValueError("TC skeleton templates are instantiated locally and cannot be referenced.")
        _ctx().checkpoint("Load TC biped skeleton template")
        result = instantiate_tc_rig_template(
            _ctx().graph,
            template_path=template_path or default_character_template(),
            namespace=namespace,
            require_quadruped=False,
        )
        body_map = _body_map()
        for slot, joint in result["joint_map"].items():
            if slot in body_map:
                body_map[slot]["joint"] = joint
        face_map = _face_map()
        for slot, joint in result["face_slots"].items():
            if slot in face_map and isinstance(face_map[slot], dict):
                face_map[slot]["joint"] = joint
        for slot, joint_ids in result["face_chains"].items():
            if slot in face_map and isinstance(face_map[slot], dict):
                face_map[slot]["joints"] = list(joint_ids)
        result["joint_map"] = body_map
        result["face_map"] = face_map
        _ctx().changed()
        return result


class TCSkinningUtilsFacade:
    @staticmethod
    def _safe_name(value):
        return "".join(char if char.isalnum() or char in "-_." else "_" for char in str(value))

    @staticmethod
    def _mesh_identity(node):
        from tech_connector.game_engine.deformation.skinning_tool_service import skin_topology_identity

        attrs = node.get("attributes") or {}
        if attrs.get("vertices") is not None:
            return skin_topology_identity(attrs["vertices"], attrs.get("faces", ()))
        return {"vertex_count": attrs["vertex_count"]} if "vertex_count" in attrs else {}

    def export_skin_weights(self, meshes, export_dir="C:/temp/weights"):
        directory = Path(export_dir)
        directory.mkdir(parents=True, exist_ok=True)
        requested = {str(mesh) for mesh in (meshes or [])}
        graph = _ctx().graph
        exported = []
        for skin_id, skin in graph.skins.items():
            mesh_id = str(skin.get("mesh_id") or "")
            if requested and mesh_id not in requested and skin_id not in requested:
                continue
            path = directory / f"{self._safe_name(mesh_id or skin_id)}_weights.tcskin.json"
            payload = {"schema": "tech-connector-skin-weights/v1", "skin": copy.deepcopy(skin)}
            # Keep the original v1 skin record intact. Older files may have
            # only sparse overrides and no mesh identity.
            identity = self._mesh_identity(graph.nodes.get(mesh_id, {}))
            if identity:
                payload["topology"] = identity
            path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            exported.append(str(path))
        return exported

    @staticmethod
    def _validate_weights(skin, existing, graph, vertex_count):
        """Check sparse overrides before any coercion, pruning or normalization."""
        joints = skin.get("joint_ids")
        if (not isinstance(joints, list) or not joints
                or not all(isinstance(j, str) and j.strip() for j in joints)
                or len(set(joints)) != len(joints)):
            raise ValueError("Expected distinct skin influence IDs.")
        allowed = set(joints)
        missing = allowed.difference(graph.joints)
        if missing:
            raise KeyError("Missing skin influences: " + ", ".join(sorted(missing)[:8]))
        rows = skin.get("weight_overrides")
        if not isinstance(rows, dict) or not rows:
            raise ValueError("No editable weights found. Materialize binary weights before import.")
        limits = [item.get("max_influences_per_vertex", len(joints)) for item in (skin, existing)]
        if any(type(limit) is not int or limit < 1 for limit in limits):
            raise ValueError("Invalid skin influence limit.")
        maximum = min(limits)
        for key, weights in rows.items():
            if (not key.isascii() or not key.isdecimal() or key != str(int(key))
                    or (vertex_count is not None and int(key) >= vertex_count)):
                raise ValueError(f"Invalid skin vertex index {key}.")
            if (not isinstance(weights, dict) or not weights or len(weights) > maximum
                    or not allowed.issuperset(weights)
                    or any(type(w) not in (int, float) or not 0 <= w <= 1 for w in weights.values())
                    or abs(sum(weights.values()) - 1) > 1.e-5):
                raise ValueError(f"Invalid skin weights at vertex {key}.")

    def _prepare_skin(self, graph, skin, topology):
        mesh_id = skin["mesh_id"]
        node = graph.nodes.get(mesh_id)
        if not node or node.get("node_type") not in {"mesh", "dag.mesh", "geometry.mesh"}:
            raise ValueError(f"Missing editable mesh {mesh_id}.")
        skin_id = skin.get("id", f"{mesh_id}_skin")
        if not isinstance(skin_id, str) or not skin_id.strip():
            raise ValueError("Invalid skin ID.")
        existing = graph.skins.get(skin_id, {})
        if existing and existing.get("mesh_id") != mesh_id:
            raise ValueError(f"Skin ID {skin_id} belongs to another mesh.")
        if any(key != skin_id and item.get("mesh_id") == mesh_id for key, item in graph.skins.items()):
            raise ValueError(f"Mesh {mesh_id} has a different binding.")
        if any(item.get("locked") or item.get("edit_policy", "full") != "full"
               for item in (node, existing, skin)):
            raise ValueError(f"Mesh or binding for {mesh_id} is locked or source driven.")
        if not isinstance(topology, dict):
            raise ValueError("Invalid skin topology.")
        target = self._mesh_identity(node)
        counts = [item["vertex_count"] for item in (skin, topology, existing, target) if "vertex_count" in item]
        if (any(type(count) is not int or count <= 0 for count in counts)
                or len(set(counts)) > 1
                or ("fingerprint" in topology and topology["fingerprint"] != target.get("fingerprint"))):
            raise ValueError(f"Skin topology mismatch for {mesh_id}.")
        self._validate_weights(skin, existing, graph, counts[0] if counts else None)
        # V1 stores blob references, not the referenced binary buffers.
        if any(value and existing.get(key) != value for key, value in skin.items() if key.endswith("_blob")):
            raise ValueError(f"Unresolved binary binding for {mesh_id}.")
        if existing and skin["joint_ids"] != existing.get("joint_ids"):
            raise ValueError(f"Influences differ from the current binding on {mesh_id}.")
        for joint in skin["joint_ids"]:
            if graph.joints[joint].get("locked"):
                before = existing.get("weight_overrides", {})
                after = skin["weight_overrides"]
                if any(before.get(i, {}).get(joint, 0) != after.get(i, {}).get(joint, 0)
                       for i in before.keys() | after.keys()):
                    raise ValueError(f"Cannot change locked influence {joint}.")
        # Keep existing bind data, source links and secondary deformers intact.
        return {**(existing or skin), "id": skin_id, "weight_overrides": skin["weight_overrides"]}

    def import_skin_weights(self, meshes=None, export_dir="C:/temp/weights"):
        def unique_fields(pairs):
            # JSON otherwise silently replaces duplicate vertex or influence keys.
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise ValueError("Duplicate skin weight fields.")
            return fields

        directory = Path(export_dir)
        requested = {str(mesh) for mesh in (meshes or [])}
        context = _ctx()
        pending = {}
        seen_meshes = set()
        for path in sorted(directory.glob("*_weights.tcskin.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
            except ValueError as exc:
                raise ValueError(f"Cannot read {path.name}: {exc}") from exc
            if not isinstance(payload, dict) or payload.get("schema") != "tech-connector-skin-weights/v1":
                raise ValueError(f"Unsupported skin format in {path.name}.")
            skin = payload.get("skin")
            mesh_id = skin.get("mesh_id") if isinstance(skin, dict) else None
            if not isinstance(mesh_id, str) or not mesh_id.strip():
                raise ValueError(f"Missing mesh ID in {path.name}.")
            if requested and mesh_id not in requested:
                continue
            prepared = self._prepare_skin(context.graph, skin, payload.get("topology", {}))
            if mesh_id in seen_meshes or prepared["id"] in pending:
                raise ValueError(f"Duplicate mesh or skin ID in {path.name}.")
            pending[prepared["id"]] = prepared
            seen_meshes.add(mesh_id)
        if not pending:
            return []
        if requested - seen_meshes:
            raise ValueError("Missing saved skins for " + ", ".join(sorted(requested - seen_meshes)))
        context.checkpoint("Import skin weights")
        context.graph.skins.update(pending)
        context.changed()
        return list(pending)

    def transfer_skin_weights_from_selection(self):
        selection = _ctx().selection()
        if len(selection) < 2:
            return False
        target = selection[-1]
        if any(str(skin.get("mesh_id") or "") == target for skin in _ctx().graph.skins.values()):
            return False
        source_skin = next((skin for skin in _ctx().graph.skins.values()
                            if str(skin.get("mesh_id") or "") in selection[:-1]), None)
        if source_skin is None:
            return False
        _ctx().checkpoint("Transfer skin weights")
        skin_id = _ctx().graph.add_skin(
            target, list(source_skin.get("joint_ids") or []),
            skin_id=f"{target}_skin",
            inverse_bind_blob=str(source_skin.get("inverse_bind_blob") or ""),
            weights_blob=str(source_skin.get("weights_blob") or ""),
        )
        _ctx().graph.skins[skin_id]["weight_overrides"] = copy.deepcopy(source_skin.get("weight_overrides") or {})
        _ctx().changed()
        return {"skinCluster": skin_id, "influences": list(source_skin.get("joint_ids") or [])}


class TCJointsFacade:
    def find_skinned_or_top_joints(self, namespace=""):
        return [joint_id for joint_id, joint in _ctx().graph.joints.items() if not str(joint.get("parent_id") or "")]


class TCDagFacade:
    def disable_evaluation(self): return None
    def enable_evaluation(self): return None


cmds = TCCmdsFacade()
setup_hik = TCSetupHikFacade()
create_rig = TCCreateRigFacade()
rig_template = TCRigTemplateFacade()
skinning_utils = TCSkinningUtilsFacade()
joints = TCJointsFacade()
dag = TCDagFacade()
omui = SimpleNamespace(MQtUtil=SimpleNamespace(mainWindow=lambda: 0))


__all__ = [
    "bind_tc_hik_host", "cmds", "create_rig", "dag", "joints", "omui",
    "rig_template", "setup_hik", "skinning_utils",
]

