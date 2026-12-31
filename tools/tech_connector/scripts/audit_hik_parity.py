"""Extract HIK controls, callbacks and adapter evidence without loading Qt or a DCC."""

from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from tech_connector.game_engine.authoring.rigging_workspace_service import RIGGING_CAPABILITIES
from tech_connector.game_engine.integration.dcc_capability_audit_service import (
    _RIGGING_ADAPTER_PATHS,
    _rigging_handler_locations,
    _workspace_root,
)

ROOT = _workspace_root()
REPORT = ROOT / "tech_connector/docs/HIK_FEATURE_PARITY.md"
MOCAP = ROOT / "maya_tools/Rigging/mocap"
FACADE = ROOT / "tech_connector/game_engine/integration/tc_hik_ui_host.py"
HOSTS = ("tech_connector", "maya", "blender", "3dsmax")
CONTROLS = {
    "QAction", "QMenu", "QCheckBox", "QComboBox", "QDialogButtonBox", "QDoubleSpinBox",
    "QGroupBox", "QLineEdit", "QListWidget", "QPlainTextEdit", "QProgressBar", "QPushButton",
    "QRadioButton", "QSlider", "QSpinBox", "QTabWidget", "QToolButton", "QTreeWidget",
    "addTab", "addAction", "addMenu", "addButton", "setContextMenuPolicy",
}
READS = {
    "text", "value", "currentText", "currentData", "isChecked", "selectedItems",
    "currentIndex", "item", "count", "topLevelItem", "checkedButton", "toPlainText",
}
SERVICES = {
    "cmds", "setup_hik", "joint_placer", "joint_placement_regression", "joint_placement_ml",
    "joint_placement_reference_builder", "joint_placement_topology", "quadruped_joint_placer",
    "quadruped_rig", "rig_template", "create_rig", "create_rig_modules", "skinning_utils",
    "vehicle_rig", "unreal_skeletal_export", "skeleton_detection", "mapping_utils", "usp",
    "upd", "joints", "dag", "p4_utils", "adjustment", "facs_facial_rig_service",
    "pose_space_deformer_service", "ribbon_rig_service",
}

# Semantic crosswalk only. A related capability does not prove identical UI,
# inputs, host execution, or scene effects.
RELATED = {
    "create_single_control": "rig.create_control",
    "create_space_switch": "rig.create_space_switch",
    "create_joints_from_selected_curve": "rig.create_curve_joints",
    "create_surface_rig_with_drivers": "rig.create_ribbon",
    "create_additional_limb_module": "rig.create_ik_fk_limb",
    "activate_spatial_skin_smooth_brush": "skin.surface_spatial_smooth_brush",
    "fit_quadruped_joints_to_selected_mesh": "rig.place_joints",
    "preview_selected_joint_placement": "rig.place_joints",
    "fit_template_to_selected_mesh": "rig.place_joints",
    "set_t_pose_from_mapping": "rig.set_t_pose",
    "create_body_module_setup": "rig.build_module",
    "create_face_module_setup": "rig.create_face_module",
    "remove_body_module_setup": "rig.remove_module",
    "remove_face_module_setup": "rig.remove_module",
    "build_full_rig": "rig.build_full",
    "create_rig_mapping": "definition.auto_map",
    "auto_detect": "definition.auto_map",
    "pick_selected_joint": "definition.assign_slot",
    "_assign_joint_to_slot": "definition.assign_slot",
    "save_definition": "definition.export",
    "load_definition": "definition.import",
    "store_all_face_connections": "rig.store_connections",
}


def parse(path):
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def link(text, path, line):
    target = path.relative_to(ROOT).as_posix()
    return f"[{text}](../../{target}#L{line})"


def calls(node):
    return sorted((n for n in ast.walk(node) if isinstance(n, ast.Call)),
                  key=lambda n: (n.lineno, n.col_offset))


def literal(node, default=None):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return default


def definitions(path, tree):
    for item in tree.body:
        scope = item.body if isinstance(item, ast.ClassDef) else [item]
        for fn in scope:
            if isinstance(fn, ast.FunctionDef):
                yield Function(path, item.name if item is not fn else "", fn)


@dataclass
class Function:
    path: Path
    owner: str
    node: ast.FunctionDef

    def ref(self, label=None):
        return link(label or self.node.name, self.path, self.node.lineno)


@dataclass
class Control:
    source: Function
    line: int
    kind: str
    target: str
    label: str
    variants: list[str]
    signals: list[tuple[str, int, list[str]]] = field(default_factory=list)
    gates: list[str] = field(default_factory=list)
    tc: str = ""


def _sided_names(node, variable, sides):
    if isinstance(node, ast.JoinedStr):
        template = "".join(str(v.value) if isinstance(v, ast.Constant)
                           else "{" + ast.unparse(v.value) + "}" for v in node.values)
        return [template.format(**{variable: side}) for side in sides]
    return [literal(node, ast.unparse(node))]


def _assignments(tree):
    return {n.targets[0].id: n.value for n in ast.walk(tree)
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}


def _templates(tree):
    """Resolve the finite lists passed into widget factories, never eval project code."""
    result = defaultdict(list)
    values = {}
    for n in sorted(ast.walk(tree), key=lambda x: getattr(x, "lineno", 0)):
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            values[n.targets[0].id] = n.value
        if not isinstance(n, ast.Call) or not isinstance(n.func, ast.Attribute):
            continue
        name = n.func.attr
        if name == "_create_face_list_block":
            result[name].append(literal(n.args[0]))
        elif name == "_create_space_switch_edit_row":
            result[name].extend(_sided_names(n.args[0], "side", ("l", "r")))
        elif name == "_create_joint_slots_group":
            slots = n.args[1]
            if isinstance(slots, ast.Name):
                slots = values[slots.id]
            for pair in slots.elts:
                result[name].extend(_sided_names(pair.elts[1], "sp", ("Left", "Right")))
    return result


def _variants(fn, ancestors, values, templates, adjustment):
    if fn.node.name in templates:
        return templates[fn.node.name]
    for outer in ancestors:
        if isinstance(outer, ast.FunctionDef) and outer.name == "visibility_box":
            variants = list(adjustment["REGIONS"])
            for loop in ast.walk(fn.node):
                if isinstance(loop, ast.For) and any(ast.unparse(c.func) == "visibility_box" for c in calls(loop)):
                    if isinstance(loop.iter, ast.Call) and ast.unparse(loop.iter.func) == "enumerate":
                        variants.extend(label for _, label in literal(loop.iter.args[0]))
            return variants
        if isinstance(outer, ast.FunctionDef) and outer.name == "button":
            return [*adjustment["DIRECTIONS"], *(literal(c.args[0]) for c in calls(fn.node)
                    if ast.unparse(c.func) == "button" and literal(c.args[0]))]
        if isinstance(outer, ast.For):
            expr = outer.iter
            if isinstance(expr, ast.Call) and ast.unparse(expr.func) == "enumerate":
                expr = expr.args[0]
            name = ast.unparse(expr)
            if name == "positions.items()":
                return [*literal(values["positions"]), *(v[0] for v in literal(values["right_side_slots"]))]
            if name == "body_list":
                return ["Body / " + row[0] for row in literal(values[name])]
            if name == "modules":
                return ["Face / " + label for label in literal(values[name])]
            if name == "catalog":
                return templates["quadruped"]
            if isinstance(expr, (ast.Tuple, ast.List)) and literal(expr):
                return [row[0 if fn.path.name == "hik_ui_vehicle.py" else 1] for row in literal(expr)]
            return [f"per {name}"]
    return [""]


def _callbacks(expr):
    if isinstance(expr, (ast.Name, ast.Attribute)):
        return [ast.unparse(expr).removeprefix("self.")]
    names = [ast.unparse(n.func).removeprefix("self.") for n in calls(expr)]
    return list(dict.fromkeys(names)) or [ast.unparse(expr)]


def _callback_link(control, name, lookup):
    for node in ast.walk(control.source.node):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return link(name, control.source.path, node.lineno)
    return lookup[name].ref() if name in lookup else name


def controls(fn, templates, adjustment):
    parents = {child: node for node in ast.walk(fn.node) for child in ast.iter_child_nodes(node)}
    values = _assignments(fn.node)
    assigned = {}
    result = []
    for c in calls(fn.node):
        if not isinstance(c.func, ast.Attribute):
            continue
        method = c.func.attr
        receiver = ast.unparse(c.func.value)
        if method in CONTROLS:
            parent = parents[c]
            ancestors = []
            while parent is not fn.node:
                ancestors.append(parent)
                parent = parents[parent]
            dest = parents[c]
            target = ast.unparse(dest.targets[0]) if isinstance(dest, ast.Assign) else receiver
            label = literal(c.args[-1 if method == "addTab" else 0]) if c.args else ""
            if not isinstance(label, str) or label in {"—", "⌖", "▶"} or method in {"QLineEdit", "QPlainTextEdit"}:
                label = ""
            if method == "addButton" and not label:
                label = ast.unparse(c.args[0]).split(".")[-1]
            variants = _variants(fn, ancestors, values, templates, adjustment)
            control = Control(fn, c.lineno, method.removeprefix("Q"), target, label, variants)
            result.append(control)
            if isinstance(dest, ast.Assign):
                assigned[target] = control
            for outer in ancestors:
                if isinstance(outer, ast.If):
                    gate = ast.unparse(outer.test)
                    control.gates.append(gate if any(x in outer.body for x in ancestors) else "else " + gate)
                    break
        elif method == "connect" and c.args and isinstance(c.func.value, ast.Attribute):
            target = ast.unparse(c.func.value.value)
            control = assigned.get(target)
            if not control:
                control = Control(fn, c.lineno, "Event", target, "", [""])
                result.append(control)
                assigned[target] = control
            control.signals.append((c.func.value.attr, c.lineno, _callbacks(c.args[0])))
        elif receiver in assigned and method in {"setEnabled", "hide", "setVisible", "setReadOnly", "setText",
                                                 "addItems", "addItem", "setChecked", "setRange", "setValue"}:
            control = assigned[receiver]
            arg = ast.unparse(c.args[0]) if c.args else ""
            if method in {"addItems", "addItem", "setChecked", "setRange", "setValue"}:
                if arg.startswith("adjustment."):
                    arg = repr(adjustment.get(arg.split(".")[-1], arg))
                elif method == "setRange":
                    arg = ", ".join(map(ast.unparse, c.args))
                control.gates.append(f"{method}({arg})")
                continue
            parent = parents[c]
            while parent is not fn.node and not isinstance(parent, ast.If):
                parent = parents[parent]
            guard = ast.unparse(parent.test) if isinstance(parent, ast.If) else ""
            tc_only = guard == "self.host_mode != 'maya'"
            if tc_only and method == "hide":
                control.tc = "Hidden"
            elif method == "setEnabled" and (arg == "self.host_mode == 'maya'" or (tc_only and arg == "False")):
                control.tc = "Disabled"
            elif method == "setText" and tc_only:
                control.label += " · TC " + str(literal(c.args[0]))
            elif method == "setText" and isinstance(c.args[0], ast.Call):
                setter = c.args[0].func
                if isinstance(setter, ast.Attribute) and isinstance(setter.value, ast.Dict):
                    control.variants = list(literal(setter.value).values())
            elif method != "setText":
                control.gates.append((guard + " → " if guard else "") + f"{method}({arg})")
    return result


def _readers(functions):
    readers = defaultdict(list)
    for fn in functions:
        for c in calls(fn.node):
            if isinstance(c.func, ast.Attribute) and c.func.attr in READS:
                target = c.func.value
                key = ast.unparse(target).replace("dialog.", "self.", 1)
                if isinstance(target, ast.Subscript):
                    key = literal(target.slice) or ""
                if (key.startswith("self.") or key.endswith("_edit")) and fn not in readers[key]:
                    readers[key].append(fn)
    return readers


def _services(fn, lookup):
    targets = set()
    for n in ast.walk(fn.node):
        if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in SERVICES
                and n.attr not in {"__file__", "get"}):
            targets.add(ast.unparse(n))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            name = ast.unparse(n.func)
            if (name.startswith("self.session.") and name.count(".") == 2) or name == "self._run":
                targets.add(name.removeprefix("self."))
            elif name.startswith("self.") and n.func.attr in lookup:
                targets.add(n.func.attr)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in lookup:
            targets.add(n.func.id)
    return sorted(targets)


def _facade():
    tree = parse(FACADE)
    objects = {n.value.func.id: n.targets[0].id for n in tree.body
               if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
               and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name)}
    result = {}
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef) and cls.name in objects:
            for item in cls.body:
                if isinstance(item, ast.FunctionDef):
                    name = item.name
                elif isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
                    name = item.targets[0].id
                else:
                    continue
                result[objects[cls.name] + "." + name] = item
    return result


def _maya_only_call(call, parents):
    """Skip simple explicit host gates and early returns from the TC branch."""
    maya = {"MAYA_HOST", "self.host_mode == 'maya'"}
    tc = {"not MAYA_HOST", "self.host_mode != 'maya'", "self.host_mode == 'tech_connector'"}
    child = call
    while child in parents:
        parent = parents[child]
        if isinstance(parent, ast.If):
            test = ast.unparse(parent.test)
            if (test in maya and child in parent.body) or (test in tc and child in parent.orelse):
                return True
        for field in ("body", "orelse"):
            block = getattr(parent, field, None)
            if isinstance(block, list) and child in block:
                for stmt in block[:block.index(child)]:
                    if (isinstance(stmt, ast.If) and ast.unparse(stmt.test) in tc
                            and isinstance(stmt.body[-1], (ast.Return, ast.Raise))):
                        return True
        child = parent
    return False


def _keyword_mismatches(fn, facade):
    """Review only literal keywords that cannot bind to the TC member."""
    parents = {child: node for node in ast.walk(fn.node) for child in ast.iter_child_nodes(node)}
    for c in calls(fn.node):
        if not c.keywords:
            continue
        name = ast.unparse(c.func)
        member = facade.get(name)
        if not isinstance(member, ast.FunctionDef) or member.args.kwarg:
            continue
        accepted = {arg.arg for arg in member.args.args + member.args.kwonlyargs}
        unexpected = {kw.arg for kw in c.keywords if kw.arg} - accepted
        if unexpected and not _maya_only_call(c, parents):
            yield [fn.ref(), link(name, fn.path, c.lineno), link(name, FACADE, member.lineno),
                   ", ".join(sorted(unexpected))]


def _service_rows(targets, facade):
    """Follow named re-exports such as create_rig → create_rig_core → rig_space_switches."""
    module_paths = {
        "setup_hik": MOCAP / "setup_hik.py",
        "joints": ROOT / "maya_tools/Utilities/joints.py",
        "dag": ROOT / "maya_tools/Utilities/dag.py",
        "adjustment": MOCAP.parent / "joint_adjustment.py",
        "usp": ROOT / "unreal_tools/unreal_subprocess.py",
        "upd": ROOT / "unreal_tools/unreal_project_data.py",
        "p4_utils": ROOT / "utilities/p4_utils.py",
    }
    modules = {}

    def resolve(path, name, seen):
        if path in seen or not path.is_file():
            return "Unresolved"
        seen.add(path)
        if path not in modules:
            modules[path] = parse(path)
        for obj in modules[path].body:
            if isinstance(obj, ast.ImportFrom) and obj.module:
                for symbol in obj.names:
                    if (symbol.asname or symbol.name) == name:
                        source = ROOT.joinpath(*obj.module.split(".")).with_suffix(".py")
                        return resolve(source, symbol.name, seen)
            elif isinstance(obj, (ast.FunctionDef, ast.ClassDef)) and obj.name == name:
                return link(name, path, obj.lineno)
            elif isinstance(obj, ast.Assign) and any(ast.unparse(t) == name for t in obj.targets):
                return link(name, path, obj.lineno)
        return "Unresolved"

    for target in sorted(targets):
        module, name = target.split(".", 1)
        if module.endswith("_service"):
            module_paths[module] = ROOT / "tech_connector/game_engine/authoring" / (module + ".py")
        if module == "cmds":
            maya = "Maya API"
        elif module == "session":
            path = module_paths["adjustment"]
            if path not in modules:
                modules[path] = parse(path)
            maya = next((fn.ref() for fn in definitions(path, modules[path]) if fn.node.name == name), "Unresolved")
        else:
            maya = resolve(module_paths.get(module, MOCAP.parent / (module + ".py")), name, set())
        tc = link(name, FACADE, facade[target].lineno) if target in facade else "Unresolved"
        if module in {"usp", "upd", "p4_utils", "mapping_utils"} or module.endswith("_service"):
            tc = "Shared dependency"
        yield [target, tc, maya]


def _ui_status(control, callbacks, readers, facade):
    name = control.source.path.name
    kind = control.kind
    if kind in {"PushButton", "ToolButton", "Action"} and not callbacks:
        status = "Untraced"
    elif callbacks:
        status = "Bound"
    elif readers:
        status = "Read"
    elif (kind in {"addTab", "GroupBox", "ProgressBar", "addButton", "TreeWidget"}
          or "setReadOnly(True)" in control.gates or control.target == "self.selector_field"):
        status = "UI"
    else:
        status = "Untraced"
    maya = tc = status
    if name == "joint_adjustment_ui.py":
        tc = "Missing"
    if name == "hik_ui_vehicle.py":
        tc = "Maya only"
    if control.source.owner == "UnrealSkeletalExportDialog":
        tc = maya = "No caller found"
    if control.source.node.name == "_confirm_skin_influence_renames":
        tc = "Maya only"
    if control.target in {"self._initial_refresh", "hik_ui_instance"}:
        maya = "TC only"
    if control.target in {"self._vehicle_live_timer", "self._atlas_progress_bar", "self._atlas_progress_log"}:
        tc = "Inactive"
    if control.source.node.name in {"update_reference_atlas", "run_joint_placement_regression_suite"}:
        tc = "Disabled"
    if "_set_additional_system_active" in callbacks and not {
        "create_rig.set_dynamic_rig_module_active", "create_rig.set_external_rig_system_active"
    }.issubset(facade):
        tc = "Partial / lifecycle"
    if {"refresh_mesh_export_scene_meshes", "use_selected_meshes_for_export"}.intersection(callbacks):
        tc = "Blocked / Maya scene"
    if "fit_quadruped_joints_to_selected_mesh" in callbacks:
        tc = "Mapped body"
    for method, command in (("_create_standard_facs_controls", "cmds.addAttr"),
                            ("_connect_facs_blend_shapes", "cmds.connectAttr"),
                            ("_build_facial_corrective_joint_rig", "cmds.setDrivenKeyframe")):
        if method in callbacks and command not in facade:
            tc = "Partial / " + command
    if {"import_skin_weights", "export_skin_weights"}.intersection(callbacks):
        tc = "TC skin JSON" if all("skinning_utils." + n in facade for n in callbacks) else "Missing"
    if "create_hik_character" in callbacks:
        tc = "Definition metadata"
    if {"create_control_rig", "refresh_mesh_export_unreal_assets"}.intersection(callbacks):
        maya = tc = "External / Unreal"
    if "send_skeletal_mesh_to_unreal" in callbacks:
        maya = "External / Unreal"
    return control.tc or tc, maya


def _control_row(control, lookup, readers, facade):
    routes = []
    callbacks = []
    for signal, line, names in control.signals:
        route = link(signal, control.source.path, line)
        labels = [_callback_link(control, n, lookup) for n in names]
        routes.append(route + " → " + ", ".join(labels))
        callbacks.extend(names)
    if (control.source.node.name == "_make_module_detail_widget"
            and control.target in {"parent_btn", "jaw_ctrl_btn", "jaw_jnt_btn"}):
        callbacks.extend(["_refresh_parent_button" if control.target == "parent_btn" else "_set_scene_node_button",
                          "_safe_reconnect_button", "_select_node"])
        routes.append("Conditional → " + " → ".join(lookup[n].ref() for n in callbacks))
    reads = readers.get(control.target, [])
    radio_partner = {"self.new_skeleton": "self.existing_skeleton",
                     "self.space_switch_parent_rb": "self.space_switch_orient_rb"}.get(control.target)
    if radio_partner:
        reads = readers.get(radio_partner, [])
        routes.append("Inverse of " + radio_partner.removeprefix("self."))
    if reads:
        routes.append("Read by " + ", ".join(fn.ref() for fn in reads))
    tc, maya = _ui_status(control, callbacks, reads, facade)
    if tc in {"Bound", "TC skin JSON"} and any(
            n in lookup and any(_keyword_mismatches(lookup[n], facade)) for n in callbacks):
        tc = "Review keywords"
    if control.source.node.name == "_create_face_list_block" and control.target == "lst":
        routes.append("Filled by " + ", ".join(lookup[n].ref() for n in
                                              ("assign_face_from_selection", "auto_detect_face_joints")))
        tc = maya = "UI"
    if control.kind == "addButton":
        routes.append("Button box → " + ("dialog.reject" if control.label == "Cancel" else "dialog.accept"))
    if control.kind in {"GroupBox", "addTab"}:
        routes.append("Built by " + control.source.ref())
    related = next((RELATED[n] for n in callbacks if n in RELATED), "")
    other = "API only" if related else "No UI"
    reads_selection = any(n in lookup and _selection_query(lookup[n].node) for n in callbacks)
    for variant in control.variants:
        name = control.label or control.target.removeprefix("self.")
        conditions = list(control.gates)
        actions = list(routes)
        if variant:
            name = variant + (" / " + name if name not in {"slot", "label", "widget", "box", "spin"} else "")
            if "build_full_rig" in callbacks:
                name = variant
            if variant.startswith(("Face /", "Body /", "Quadruped /")):
                conditions.append("Quadruped" if variant.startswith("Quadruped /") else "Biped")
                if control.target in {"c_btn", "r_btn"}:
                    conditions.append(lookup["_refresh_create_remove_buttons"].ref("Module state"))
        if control.target in {"self.selector_field", "self.selector_button"}:
            conditions.append("After slot selection")
        if reads_selection:
            conditions.append("Reads selection")
        if control.source.path.name == "joint_adjustment_ui.py":
            if control.target == "widget":
                actions.append({"Discard All Adjustments": lookup["_discard"].ref(),
                                "Reset Selected Adjustment": "session.reset_selected"}.get(variant, "session.mirror"))
            if control.target in {"self.angle", "rotate"}:
                conditions.append("Manual plane")
            if control.target == "self.spine_slider":
                conditions.append("Active spine span")
        yield [link(name, control.source.path, control.line), control.kind, " · ".join(actions),
               ", ".join(conditions), tc, maya, other, other, related]


def _selection_query(fn):
    return any(ast.unparse(c.func) == "cmds.ls" and any(
        kw.arg in {"sl", "selection"} and literal(kw.value) for kw in c.keywords
    ) for c in calls(fn))


def _entry_rows():
    entries = (
        ("Maya", ROOT / "maya_tools/maya_menu.py", "_show_hik_ui", "Human IK UI"),
        ("TC", ROOT / "tech_connector/ui/dcc_viewer/mesh_painter/viewport_mixin_01.py",
         "open_rigging_workspace", "Open Rigging Workspace"),
    )
    for host, path, callback, label in entries:
        tree = parse(path)
        fn = next((f for f in definitions(path, tree) if f.node.name == callback), None)
        menu = next((c for c in calls(tree) if isinstance(c.func, ast.Attribute)
                     and c.func.attr in {"menuItem", "addAction"}
                     and any(isinstance(n, ast.Constant) and n.value == label for n in ast.walk(c))), None)
        if not fn or not menu:
            yield [host, label, "Missing menu or handler"]
            continue
        launch = next((c for c in calls(fn.node) if ast.unparse(c.func).endswith("launch_hik_ui")), None)
        yield [host, link(label, path, menu.lineno), fn.ref() + " → " + (
            link("launch_hik_ui", path, launch.lineno) if launch else "Untraced")]


def _event_rows(functions):
    for fn in functions:
        if fn.node.name.endswith("Event") or fn.node.name == "eventFilter":
            yield [fn.path.stem, "Qt override", fn.ref()]
        for call in calls(fn.node):
            if isinstance(call.func, ast.Attribute) and call.func.attr in {"singleShot", "installEventFilter"}:
                yield [fn.path.stem, link(call.func.attr, fn.path, call.lineno), ast.unparse(call.args[-1])]


def _script_routes():
    path = ROOT / "tech_connector/rigging_cmds.py"
    for fn in definitions(path, parse(path)):
        route = next((literal(c.args[1]) for c in calls(fn.node)
                      if ast.unparse(c.func) == "run" and len(c.args) > 1), None)
        if route:
            yield route, fn.ref()
        elif fn.node.name == "run":
            yield "*", fn.ref()


def _contract_gaps(host, handlers):
    """Flag payload subscripts outside the required field set for branch review."""
    if not handlers:
        return {}
    path = ROOT / _RIGGING_ADAPTER_PATHS[host]
    tree = parse(path)
    nodes = {fn.node.lineno: fn.node for fn in definitions(path, tree)}
    gaps = {}
    for key, cap in RIGGING_CAPABILITIES.items():
        node = nodes.get(handlers.get("_op_" + key.replace(".", "_")))
        if not node:
            continue
        fields = {literal(item.slice) for stmt in node.body if isinstance(stmt, (ast.Assign, ast.Expr, ast.Return))
                  for item in ast.walk(stmt) if isinstance(item, ast.Subscript)
                  and isinstance(item.value, ast.Name) and item.value.id == "payload"}
        extra = sorted(fields - set(cap.required_inputs) - {None})
        if extra:
            gaps[key] = ", ".join(extra)
    return gaps


def _operation_rows():
    handlers = {host: _rigging_handler_locations(host) for host in HOSTS}
    gaps = {host: _contract_gaps(host, handlers[host]) for host in HOSTS}
    scripts = dict(_script_routes())
    for key, cap in RIGGING_CAPABILITIES.items():
        row = [key, scripts.get(key, scripts["*"]), ", ".join(cap.required_inputs), ", ".join(cap.optional_inputs)]
        for host in HOSTS:
            line = handlers[host].get("_op_" + key.replace(".", "_"))
            if not line:
                row.append("Missing")
                continue
            status = "Native" if host == "tech_connector" else "Adapter"
            if key == "definition.export":
                status = "Data only"
            elif key == "retarget.transfer_take":
                status = "Take data"
            elif key == "retarget.preview":
                status = "Writes pose"
            elif key == "retarget.bake" and host == "maya":
                status = "Existing motion"
            elif key == "rig.place_joints" and host in {"3dsmax", "blender"}:
                status = "Mapped fit"
            if key in gaps[host]:
                status = ("Blocked" if key.startswith("retarget.") else status) + " / reads " + gaps[host][key]
            row.append(link(status, ROOT / _RIGGING_ADAPTER_PATHS[host], line))
        yield row


def table(headers, rows):
    def format_row(row):
        return "| " + " | ".join(str(s).replace("|", "\\|").replace("\n", " ") or "–" for s in row) + " |"
    return "\n".join([format_row(headers), format_row(["---"] * len(headers)), *map(format_row, rows)])


def _tests():
    folder = ROOT / "tech_connector"
    for path in (ROOT / "tests/test_native_hik_skin_io.py",
                 folder / "tests/test_hik_parity.py", folder / "tests/test_dcc_capability_audit_service.py",
                 folder / "tests/test_native_joint_placement.py", folder / "tests/test_cross_dcc_quadruped_hik.py",
                 folder / "examples/tests/test_tc_hik_ui_host.py",
                 folder / "examples/tests/test_rigging_workspace_service.py",
                 folder / "tests/test_quadruped_leg_rig_service.py", folder / "tests/test_native_skin_poses.py",
                 ROOT / "tests/test_blender_rigging_placement.py", ROOT / "tests/test_maya_placement_geometry.py",
                 ROOT / "tests/test_maya_adjustment_provenance.py", ROOT / "tests/test_maya_adjustment_face.py",
                 ROOT / "tests/test_maya_adjustment_session.py", ROOT / "tests/test_maya_joint_placement.py",
                 ROOT / "tests/test_maya_hik_face_modules.py", ROOT / "tests/test_maya_skin_import.py"):
        for fn in definitions(path, parse(path)):
            if fn.node.name.startswith("test_"):
                host = "Python"
                if fn.owner in {"StandaloneTests", "FacialGeometryTests", "FaceAdjustmentTests",
                                "AdjustmentSessionTests", "HIKFaceModuleTests", "MayaSkinImportTests"}:
                    host = "mayapy"
                elif path.name == "test_blender_rigging_placement.py":
                    host = "Blender background"
                yield [path.stem, host, fn.ref()]


def inventory():
    paths = sorted(MOCAP.glob("hik_ui*.py")) + [MOCAP / "joint_adjustment_ui.py"]
    trees = {path: parse(path) for path in paths}
    functions = [fn for path, tree in trees.items() for fn in definitions(path, tree)]
    templates = _templates(trees[MOCAP / "hik_ui_module_details.py"])
    catalog = next(fn for fn in functions if fn.node.name == "_default_quadruped_module_catalog")
    templates["quadruped"] = ["Quadruped / " + item["label"] for item in literal(catalog.node.body[-1].value)]
    adjustment = {key: literal(node) for key, node in
                  _assignments(parse(MOCAP.parent / "joint_adjustment.py")).items()}
    widgets = [c for fn in functions for c in controls(fn, templates, adjustment)]
    return functions, widgets


def render():
    functions, widgets = inventory()
    lookup = {fn.node.name: fn for fn in functions}
    readers = _readers(functions)
    facade = _facade()
    groups = defaultdict(list)
    for control in widgets:
        groups[control.source.path.stem].extend(_control_row(control, lookup, readers, facade))
    rows = sum(map(len, groups.values()))
    signals = sum(len(control.signals) for control in widgets)
    menu_count = sum(control.kind in {"Menu", "Action", "addMenu", "addAction", "setContextMenuPolicy"}
                     for control in widgets)
    body = [
        "# Human IK feature parity",
        "Generated by `python -m tech_connector.scripts.audit_hik_parity --write`. "
        "Use `--check` after UI or adapter changes. Edit findings and the semantic crosswalk in the generator.",
        f"The current sources contain **{rows} control and event rows**, **{signals} signal connections**, "
        f"**{len(functions)} UI functions and methods** and **{len(RIGGING_CAPABILITIES)} workspace operations**. "
        "This is source evidence. Each host still needs live execution, scene readback, undo and save/reopen checks.",
        "## Launchers",
        table(["Host", "Menu", "Handler"], _entry_rows()),
        f"The HIK modules contain {menu_count} explicit menu, action or context menu registrations. "
        "Host navigation outside the HIK workspace is outside this inventory.",
        table(["UI source", "Other event hook", "Handler or receiver"], _event_rows(functions)),
        "## Behavioral checks",
        "See the [placement and rigging log](../../maya_tools/Rigging/JOINT_PLACEMENT_PIPELINE.md#rigging-implementation-log) "
        "for fixtures, numerical results, exceptions and the next acceptance tests. Each entry covers the stated example only.",
        table(["Workflow", "TC native", "Maya", "Blender", "3ds Max"], [
            ["Map and fit", "Closed mesh and selected body tested", "Two mapped bipeds tested",
             "Scoped edit and surface tested", "Needs runtime"],
            ["Eyes, brows and lids", "Geometry helpers tested", "Synthetic geometry and protected channels tested",
             "Needs integrated test", "Needs runtime"],
            ["Build and evaluate biped", "11 modules and rotated bind tested", "Full production build pending",
             "9 modules, FK deformation and IK tested", "Needs runtime"],
            ["Build quadruped", "Four limb pairs of IK solvers, paw targets and removal tested",
             "Needs runtime", "Needs runtime", "Needs runtime"],
            ["Save, reopen and remove", "Biped graph JSON, ownership and shape restoration tested",
             "Needs production scene", "Repeated build tested, reopen pending", "Needs runtime"],
            ["Weights", "Sparse v1 import and rollback tested", "XML interoperability pending",
             "Synthetic triangle tested", "Needs runtime"],
            ["Retarget and bake", "Playback verification pending", "Definition payload mismatch",
             "Playback verification pending", "Needs runtime"],
            ["Interchange", "All three destinations pending", "All three destinations pending",
             "All three destinations pending", "All three destinations pending"],
        ]),
        "## Verification priorities",
        "- **Native TC.** Preview and Fit dispatch through setup_hik.place_joints. Check the selected mapped "
        "body on a closed mesh. Check quadruped surface placement, tail and torso separately from leg controls. "
        "Manual adjustment is constructed under Maya. The vehicle tab requires Maya and the vehicle module.\n"
        "- **Additional systems.** The native graph lists dynamic systems. Check the Add and Remove actions "
        "against both lifecycle methods in the service table before relying on reactivation.\n"
        "- **Mesh export.** TC can request Unreal assets, but the UI scene list and selection callbacks "
        "depend on Maya. The older UnrealSkeletalExportDialog has no direct HIK construction site.\n"
        "- **Facial controls.** Reproduce Create, Connect and Correctives on a clean TC graph. "
        "Check missing facade commands such as cmds.createNode, cmds.connectAttr and cmds.setDrivenKeyframe "
        "in the service table. Some other unresolved references occur only on Maya branches.\n"
        "- **Definition and skin.** Round-trip body and face data. Load a partial map and inspect unrelated slots. "
        "Check for a saved FBX separately from the TC definition metadata. TC uses v1 sparse skin JSON and "
        "requires matching joint IDs and mesh topology. Older files without topology only allow partial validation. "
        "Maya XML conversion and the mismatch override are unavailable on this TC path.\n"
        "- **Retarget definitions.** Through RiggingWorkspaceController.run, pass only `mapping` to "
        "`retarget.create_definition` and only `definition` to `retarget.validate_definition`. "
        "The Maya and MotionBuilder aliases read the opposite keys and return definition.* operation names. "
        "The controller rejects the opposite field alone before dispatch. The bridge serializes the original payload. "
        "Use dedicated handlers that translate inputs and preserve result keys. "
        "Test malformed definitions and round-trip a complete definition on each host.\n"
        "- **Retarget output.** Preview calls the solver and can change the target. Capture and compare transforms "
        "before and after cancelling. Maya bake samples the target scene without applying the supplied source here. "
        "Inspect animation curves and timecode after transfer. A take payload alone cannot establish playback parity.",
        "## Workspace operation matrix",
        "The [rigging script API](../rigging_cmds.py) exposes session and capabilities. The Script column shows "
        "a named wrapper where available and generic run otherwise. Dispatch continues through "
        "[RiggingWorkspaceController](../game_engine/authoring/rigging_workspace_service.py) and "
        "[PythonHostRiggingAdapter](../game_engine/integration/rigging_host_adapter_service.py). "
        "Links point to concrete handlers, including resolved aliases. Native and Adapter mean an entry point "
        "was found. The latter requires the DCC in process or through its bridge. "
        "A reads annotation flags payload subscripts beyond required fields for manual review. "
        "Data only returns a serialized definition without writing the optional path. "
        "Mapped fit requires an existing definition. Individual placement options still need verification.",
        table(["Operation", "Script", "Required", "Optional", "TC", "Maya", "Blender", "3ds Max"], _operation_rows()),
        "## UI matrix",
        "The [HIK launcher](../../maya_tools/Rigging/mocap/hik_ui.py) selects Maya or the "
        "[TC facade](../game_engine/integration/tc_hik_ui_host.py). No Blender or Max entry to this Qt window "
        "was found. API only indicates a related workspace operation, with no claim of equivalent behavior. "
        "No UI means this window has no corresponding route established on that host.",
        "Bound indicates a connected signal, Read identifies a setting consumer, UI identifies a container "
        "or display, and Untraced needs inspection for indirect or missing use. Disabled and Hidden refer to "
        "construction time. Conditions reflect the nearest source branch, widget state change or available options. "
        "Reads selection marks a direct selection query in a connected handler. Indirect selection can occur "
        "in services. Named slot, module, face and adjustment rows expand finite templates. Scene-driven rows represent "
        "one action per item. Links jump to each declaration, signal and known handler. Follow helper names "
        "in the function index for subsequent calls. Quoted Qt methods and dynamic callbacks can resolve at runtime.",
    ]
    for name, section in groups.items():
        body.extend(["### " + name, table(["Control", "Type", "Signal and handler or consumer", "Condition",
                                        "TC", "Maya", "Blender", "3ds Max", "Related operation"], section)])
    targets = set()
    index = []
    for fn in functions:
        edges = _services(fn, lookup)
        targets.update(item for item in edges if "." in item)
        index.append([fn.path.stem, fn.owner, fn.ref(), ", ".join(edges)])
    body.extend([
        "## Function index",
        "Includes public actions, internal helpers, event handlers and programmatic entry points. "
        "Nested callbacks are indexed under their enclosing method. Direct references include service "
        "attributes selected for deferred execution. Branches may be mutually exclusive.",
        table(["Source", "Owner", "Function", "Local calls and service references"], index),
        "## Service implementations",
        "Links follow local named imports. Unresolved references need a branch check in the UI. "
        "A matching name alone does not verify arguments, return values or behavior.",
        table(["UI service reference", "TC member", "Maya or shared implementation"], _service_rows(targets, facade)),
        "## TC keyword checks",
        "The audit checks literal keywords against named TC facade signatures and skips simple Maya-only branches. "
        "Check conditional guards before treating a mismatch as a reachable failure. Dynamic arguments, positional "
        "values and the internal shape of mappings need separate contract tests.",
        table(["Caller", "Call site", "Facade target", "Unexpected keywords"],
              [row for fn in functions for row in _keyword_mismatches(fn, facade)]
              or [["No direct mismatch detected", "", "", ""]]),
        "## Test inventory",
        "These links identify available checks. They do not record run results. The TC UI tests can exercise "
        "Qt against an in-memory rig graph. Wire tests inspect the serialized request without starting a bridge. "
        "Use a disposable scene for live host tests and compare transforms, slot mappings and animation curves "
        "after undo and reopen.",
        table(["Suite", "Interpreter", "Test"], _tests()),
    ])
    return "\n\n".join(body) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Fail on stale inventory.")
    mode.add_argument("--write", action="store_true", help="Update the project-local matrix.")
    args = parser.parse_args()
    report = render()
    if args.write:
        REPORT.write_text(report, encoding="utf-8")
    elif args.check:
        if not REPORT.exists() or REPORT.read_text(encoding="utf-8") != report:
            parser.error("HIK matrix is stale. Regenerate it with --write.")
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
