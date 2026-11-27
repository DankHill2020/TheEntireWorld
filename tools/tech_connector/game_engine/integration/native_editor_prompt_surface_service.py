"""Repeatable qualification report for native editor prompt coverage."""

from __future__ import annotations

from typing import Any


NATIVE_EDITOR_PROMPT_SURFACE_SCHEMA = "tech_connector.native_editor_prompt_surface.v1"
NATURAL_NATIVE_CASES = {
    "In our engine, create a material named M_Time": "native.create_material",
    "In our engine, validate this material": "native.validate_material",
    "In our engine, create a control rig named HeroRig": "native.create_control_rig",
    "In our engine, create an IK rig named HeroIK": "native.create_ik_rig",
    "In our engine, create a data table named Items": "native.create_data_table",
    "In our engine, create a sound cue named HitSound": "native.create_sound_cue",
    "In our engine, validate this physics asset": "native.validate_physics",
    "In our engine, preview this UI document": "native.preview_ui_document",
    "In our engine, create a procedural graph named Dungeon": "native.create_procedural_graph",
}


def audit_native_editor_prompt_surface() -> dict[str, Any]:
    from tech_connector.game_engine.integration.engine_prompt_parity_service import NATIVE_EDITOR_PARITY_MAP
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    catalog = native_editor_operation_catalog()
    exact_failures = []
    safety_failures = []
    for key, operation in catalog.items():
        decision = classify_prompt_route(f"In our engine, run {key}")
        if decision.target_identifier != key:
            exact_failures.append({"operation": key, "actual": decision.target_identifier})
        expected_confirmation = bool(operation.mutates_project)
        if decision.requires_confirmation != expected_confirmation:
            safety_failures.append({
                "operation": key,
                "expected_confirmation": expected_confirmation,
                "actual_confirmation": decision.requires_confirmation,
            })
    natural_results = []
    for prompt, expected in NATURAL_NATIVE_CASES.items():
        actual = classify_prompt_route(prompt).target_identifier
        natural_results.append({"prompt": prompt, "expected": expected, "actual": actual, "passed": actual == expected})
    label_results = []
    for key, operation in catalog.items():
        prompt = f"In our engine, {operation.method.replace('_', ' ')}"
        decision = classify_prompt_route(prompt)
        label_results.append({
            "prompt": prompt,
            "expected": key,
            "actual": decision.target_identifier,
            "passed": decision.target_identifier == key,
            "requires_confirmation": decision.requires_confirmation,
        })
    label_failures = [row for row in label_results if not row["passed"]]
    return {
        "schema": NATIVE_EDITOR_PROMPT_SURFACE_SCHEMA,
        "operation_count": len(catalog),
        "read_only_count": sum(1 for operation in catalog.values() if not operation.mutates_project),
        "mutating_count": sum(1 for operation in catalog.values() if operation.mutates_project),
        "exact_route_count": len(catalog) - len(exact_failures),
        "safety_route_count": len(catalog) - len(safety_failures),
        "exact_route_failures": exact_failures,
        "safety_route_failures": safety_failures,
        "natural_language_qualified": sum(1 for row in natural_results if row["passed"]),
        "natural_language_case_count": len(natural_results),
        "natural_language_failures": [row for row in natural_results if not row["passed"]],
        "visible_label_route_count": len(label_results) - len(label_failures),
        "visible_label_case_count": len(label_results),
        "visible_label_failures": label_failures,
        "direct_unreal_parity_pairs": len(NATIVE_EDITOR_PARITY_MAP),
        "complete": not exact_failures and not safety_failures and not label_failures and all(row["passed"] for row in natural_results),
    }


def format_native_editor_prompt_surface_report(report: dict[str, Any]) -> str:
    return "\n".join([
        "Native editor prompt surface audit",
        f"- Registered operations: {report.get('operation_count', 0)}",
        f"- Read-only operations: {report.get('read_only_count', 0)}",
        f"- Mutating operations: {report.get('mutating_count', 0)}",
        f"- Exact routes: {report.get('exact_route_count', 0)}/{report.get('operation_count', 0)}",
        f"- Safety routes: {report.get('safety_route_count', 0)}/{report.get('operation_count', 0)}",
        f"- Natural-language qualification: {report.get('natural_language_qualified', 0)}/{report.get('natural_language_case_count', 0)}",
        f"- Visible User Tools labels as prompts: {report.get('visible_label_route_count', 0)}/{report.get('visible_label_case_count', 0)}",
        f"- Direct Unreal parity pairs: {report.get('direct_unreal_parity_pairs', 0)}",
        f"- Complete: {bool(report.get('complete'))}",
    ])


__all__ = [
    "NATIVE_EDITOR_PROMPT_SURFACE_SCHEMA",
    "NATURAL_NATIVE_CASES",
    "audit_native_editor_prompt_surface",
    "format_native_editor_prompt_surface_report",
]
