from __future__ import annotations

"""Classify the public ``unreal_tools`` source surface against prompt operations."""

import ast
from pathlib import Path
from typing import Any


SCHEMA = "tech_connector.unreal_source_prompt_coverage.v1"
ROOT = Path(__file__).resolve().parents[3]
INTEGRATION_MODULES = {
    "unreal_tools.asset_transfer_adapter",
    "unreal_tools.gameplay_import_func",
    "unreal_tools.get_skeletons",
    "unreal_tools.http_server",
    "unreal_tools.sequence_func",
    "unreal_tools.sequence_import_contract",
    "unreal_tools.sequence_preflight_func",
    "unreal_tools.unreal_subprocess",
}
DESKTOP_USER_WORKFLOWS = {
    # The generated export dialog reads the selection in the running editor.
    "unreal_tools.animation_interchange_exporter.export_selected_animation_fbx",
    "unreal_tools.sequence_publish_adapter.manifest_from_workspace",
    "unreal_tools.sequence_publish_adapter.preflight_sequence_workspace",
    "unreal_tools.sequence_publish_adapter.publish_sequence_workspace",
    "unreal_tools.unreal_project_data.add_unreal_startup_script",
    "unreal_tools.unreal_project_data.build_ai_studio_bridge_plugin",
    "unreal_tools.unreal_project_data.ensure_unreal_python_plugin_enabled",
    "unreal_tools.unreal_project_data.get_engine_association",
    "unreal_tools.unreal_project_data.get_latest_unreal_log",
    "unreal_tools.unreal_project_data.get_unreal_cmd_exe",
    "unreal_tools.unreal_project_data.get_unreal_install_path",
    "unreal_tools.unreal_project_data.install_ai_studio_bridge_plugin",
}
PUBLIC_IMPLEMENTATION_HELPERS = {
    "unreal_tools.animation.compile_and_save_anim_blueprint",
    "unreal_tools.assets.find_asset_path_by_name",
    "unreal_tools.assets.load_blueprint_class",
    "unreal_tools.assets.resolve_asset",
    "unreal_tools.blueprint.scan_blueprint",
    "unreal_tools.blueprint_events.get_blueprint_graphs",
    "unreal_tools.blueprint_events.get_valid_events_from_import",
    "unreal_tools.blueprint_variables.detect_new_custom_attrs_from_animation",
    "unreal_tools.control_rig.add_parent_constraint_node",
    "unreal_tools.control_rig.assign_origin_to_root",
    "unreal_tools.control_rig.build_arm_modules",
    "unreal_tools.control_rig.build_feet_modules",
    "unreal_tools.control_rig.build_finger_modules",
    "unreal_tools.control_rig.build_leg_modules",
    "unreal_tools.control_rig.build_neck_module",
    "unreal_tools.control_rig.build_shoulder_modules",
    "unreal_tools.control_rig.build_spine_module",
    "unreal_tools.control_rig.connect_to_forward_solve",
    "unreal_tools.control_rig.get_finger_joints",
    "unreal_tools.reverse_foot.install_reverse_feet",
    "unreal_tools.reverse_foot.verify_reverse_feet",
    "unreal_tools.reverse_foot.verify_toe_ik",
    "unreal_tools.sequence_importer.build_import_options",
    "unreal_tools.sequence_importer.extract_shot_number_from_path",
    "unreal_tools.sequence_importer.get_blueprint_class_from_binding",
    "unreal_tools.sequence_importer.get_blueprints_using_skeleton_cmd",
    "unreal_tools.sequence_importer.get_level_sequence_actor",
    "unreal_tools.sequence_importer.get_section_range",
    "unreal_tools.sequence_importer.get_skeleton_from_skeletal_mesh_using_metadata",
    "unreal_tools.sequence_importer.get_skeleton_path_by_name",
    "unreal_tools.sequence_importer.write_dict_to_file",
    "unreal_tools.texture_import_adapter.rollback_imported_textures",
}


def audit_unreal_source_prompt_coverage() -> dict[str, Any]:
    """Return source-derived prompt coverage without counting helpers as user tools."""
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

    functions, calls = _source_graph()
    registered = {str(operation.function or "") for operation in UNREAL_OPERATIONS.values()}
    direct = set(functions) & registered
    dependencies = _reachable_dependencies(direct, calls) - direct
    rows = []
    for name in sorted(functions):
        module = name.rsplit(".", 1)[0]
        if name in direct:
            classification = "registered_user_operation"
            reason = "The callable is the execution target of a registered prompt operation."
        elif name in dependencies:
            classification = "registered_implementation_helper"
            reason = "A registered user operation reaches this callable through the source call graph."
        elif name in PUBLIC_IMPLEMENTATION_HELPERS:
            classification = "declared_implementation_helper"
            reason = "The callable consumes live host objects or provides a lower-level compatibility/helper contract."
        elif name in DESKTOP_USER_WORKFLOWS:
            classification = "desktop_user_workflow"
            reason = "The callable is a user-facing desktop setup or cross-application publishing workflow."
        elif module in INTEGRATION_MODULES:
            classification = "integration_entrypoint"
            reason = "The callable belongs to a transport, command, compatibility, or contract module."
        else:
            classification = "unclassified_public_candidate"
            reason = "The public callable is neither registered nor proven to be a dependency or integration entrypoint."
        row = dict(functions[name])
        row.update({"classification": classification, "reason": reason})
        rows.append(row)
    counts = {
        key: sum(row["classification"] == key for row in rows)
        for key in (
            "registered_user_operation", "registered_implementation_helper",
            "declared_implementation_helper", "desktop_user_workflow",
            "integration_entrypoint", "unclassified_public_candidate",
        )
    }
    return {
        "schema": SCHEMA,
        "source_callable_count": len(rows),
        "counts": counts,
        "unclassified_candidates": [
            row for row in rows if row["classification"] == "unclassified_public_candidate"
        ],
        "operations": rows,
    }


def _source_graph() -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    root = ROOT / "unreal_tools"
    functions: dict[str, dict[str, Any]] = {}
    trees: dict[str, ast.Module] = {}
    imports: dict[str, dict[str, str]] = {}
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("_") or path.stem.endswith(("_head", "_tail")):
            continue
        module = f"unreal_tools.{path.stem}"
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"), filename=str(path))
        except SyntaxError:
            continue
        trees[module] = tree
        aliases: dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    aliases[alias.asname or alias.name.rsplit(".", 1)[-1]] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                base = ("unreal_tools." + node.module.lstrip(".")) if node.level else node.module
                for alias in node.names:
                    aliases[alias.asname or alias.name] = f"{base}.{alias.name}"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                qualified = f"{module}.{node.name}"
                functions[qualified] = {
                    "function": qualified,
                    "module": module,
                    "source": str(path),
                    "line": int(node.lineno),
                    "docstring": ast.get_docstring(node) or "",
                }
        imports[module] = aliases

    calls: dict[str, set[str]] = {name: set() for name in functions}
    for module, tree in trees.items():
        local_names = {name.rsplit(".", 1)[-1]: name for name in functions if name.rsplit(".", 1)[0] == module}
        aliases = imports[module]
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_"):
                continue
            owner = f"{module}.{node.name}"
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                target = ""
                if isinstance(child.func, ast.Name):
                    target = local_names.get(child.func.id) or aliases.get(child.func.id, "")
                elif isinstance(child.func, ast.Attribute) and isinstance(child.func.value, ast.Name):
                    base = aliases.get(child.func.value.id, "")
                    if base:
                        target = f"{base}.{child.func.attr}"
                if target in functions and target != owner:
                    calls[owner].add(target)
    return functions, calls


def _reachable_dependencies(roots: set[str], calls: dict[str, set[str]]) -> set[str]:
    reached = set(roots)
    pending = list(roots)
    while pending:
        owner = pending.pop()
        for target in calls.get(owner, ()):
            if target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


__all__ = ["SCHEMA", "audit_unreal_source_prompt_coverage"]
