"""Catalog-wide prompt qualification for registered Unreal operations."""

from __future__ import annotations

from typing import Any


UNREAL_PROMPT_SURFACE_SCHEMA = "tech_connector.unreal_prompt_surface.v1"

UNREAL_NATURAL_LANGUAGE_QUALIFICATION_CASES = {
    "In Unreal, add a node to this Blueprint": "blueprint.add_node",
    "In Unreal, connect these Blueprint pins": "blueprint.connect_node_pins",
    "In Unreal, compile this Blueprint": "blueprint.compile",
    "In Unreal, show me compile errors for this Blueprint": "blueprint.get_compile_errors",
    "In Unreal, add a variable to this Blueprint": "blueprint.create_variable",
    "In Unreal, open this Blueprint graph": "navigation.open_asset",
    "In Unreal, delete this selected asset": "asset.delete",
    "In Unreal, rename this asset": "asset.rename",
    "In Unreal, find everything that references this asset": "project.find_references",
    "In Unreal, add an animation notify here": "animation.add_anim_notify",
    "In Unreal, connect these Control Rig nodes": "control_rig.connect_rig_nodes",
    "In Unreal, start play in editor": "runtime.pie_begin",
    "In Unreal, stop play in editor": "runtime.pie_end",
    "In Unreal, save this level": "level.save",
    "In Unreal, undo the last Unreal change": "rollback.latest",
}


def unreal_operation_prompt_examples(operation_key: str) -> list[str]:
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

    operation = UNREAL_OPERATIONS[operation_key]
    label = str(operation.label or operation_key)
    slots = [*operation.required]
    structured = ""
    if slots:
        structured = " with {" + ", ".join(f'\"{name}\": \"<{name}>\"' for name in slots) + "}"
    return [
        f"In Unreal, {label}{structured}",
        f"In Unreal, run {operation_key}{structured}",
        f"In Unreal, {str(operation.description or label).strip()}",
    ]


def audit_unreal_prompt_surface() -> dict[str, Any]:
    from tech_connector.game_engine.integration.engine_prompt_parity_service import (
        unreal_native_parity_classification,
    )
    from tech_connector.services.prompt.prompt_route_rules import _known_unreal_operation_from_text
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
    from tech_connector.services.unreal.unreal_capability_inventory_service import (
        build_unreal_capability_inventory,
    )

    inventory = build_unreal_capability_inventory()
    source_functions = set(inventory.get("unreal_tools_functions") or {})
    registered_functions = {
        str(operation.function or "") for operation in UNREAL_OPERATIONS.values()
    }
    directly_registered_source_functions = sorted(source_functions & registered_functions)
    unregistered_source_functions = sorted(source_functions - registered_functions)

    rows = []
    grounding_gaps = []
    natural_language_results = []
    for prompt, expected in UNREAL_NATURAL_LANGUAGE_QUALIFICATION_CASES.items():
        decision = classify_prompt_route(prompt)
        actual = str(decision.target_identifier or "")
        natural_language_results.append({
            "prompt": prompt,
            "expected": expected,
            "actual": actual,
            "passed": actual == expected,
        })
    for key, operation in sorted(UNREAL_OPERATIONS.items()):
        native_parity = unreal_native_parity_classification(key)
        examples = unreal_operation_prompt_examples(key)
        label_prompt = f"In Unreal, {operation.label}"
        natural_label = str(operation.label or key)
        if natural_label.lower().startswith("unreal "):
            natural_label = natural_label[7:]
        paraphrase_prompt = f"Can you {natural_label.lower()} in Unreal?"
        key_prompt = examples[1]
        description_prompt = examples[2]
        label_result = _known_unreal_operation_from_text(label_prompt)
        key_result = _known_unreal_operation_from_text(key_prompt)
        label_grounded = str(label_result.get("operation_key") or "") == key
        paraphrase_result = _known_unreal_operation_from_text(paraphrase_prompt)
        paraphrase_grounded = str(paraphrase_result.get("operation_key") or "") == key
        key_grounded = str(key_result.get("operation_key") or "") == key
        description_result = _known_unreal_operation_from_text(description_prompt)
        description_grounded = str(description_result.get("operation_key") or "") == key
        structured_args_grounded = all(
            name in dict(key_result.get("keyword_args") or {})
            for name in operation.required or ()
        )
        decision = classify_prompt_route(label_prompt)
        routed = decision.target_identifier == key
        safety_routed = (
            decision.requires_confirmation
            and decision.mutation_scope != "read_only"
            and decision.operation_mode == "execute"
        ) if operation.mutates_project else (
            not decision.requires_confirmation
            and decision.mutation_scope == "read_only"
            and decision.operation_mode == "query"
        )
        required = list(operation.required or ())
        row = {
            "operation": key,
            "label": operation.label,
            "function": operation.function,
            "mutates_project": bool(operation.mutates_project),
            "required_slots": required,
            "optional_slots": list(dict(operation.optional or {}).keys()),
            "label_grounded": label_grounded,
            "paraphrase_grounded": paraphrase_grounded,
            "key_grounded": key_grounded,
            "description_grounded": description_grounded,
            "route_target_grounded": routed,
            "safety_routed": safety_routed,
            "structured_args_grounded": structured_args_grounded,
            "prompt_examples": examples,
            "confirmation_contract": "required" if operation.mutates_project else "not_required",
            "execution_contract": "registered_operation_adapter",
            "verification_contract": "operation_result_and_host_readback",
            "recovery_contract": "missing_slot_clarification_or_bridge_diagnostic",
            "native_parity_status": native_parity["status"],
            "native_parity_capability": native_parity["target"],
            "native_parity_reason": native_parity["reason"],
        }
        rows.append(row)
        if not label_grounded or not paraphrase_grounded or not key_grounded or not description_grounded or not routed or not safety_routed or not structured_args_grounded:
            grounding_gaps.append({
                "operation": key,
                "label_grounded": label_grounded,
                "paraphrase_grounded": paraphrase_grounded,
                "key_grounded": key_grounded,
                "description_grounded": description_grounded,
                "route_target_grounded": routed,
                "safety_routed": safety_routed,
                "structured_args_grounded": structured_args_grounded,
            })
    return {
        "schema": UNREAL_PROMPT_SURFACE_SCHEMA,
        "operation_count": len(rows),
        "label_grounded": sum(1 for row in rows if row["label_grounded"]),
        "paraphrase_grounded": sum(1 for row in rows if row["paraphrase_grounded"]),
        "key_grounded": sum(1 for row in rows if row["key_grounded"]),
        "description_grounded": sum(1 for row in rows if row["description_grounded"]),
        "route_target_grounded": sum(1 for row in rows if row["route_target_grounded"]),
        "safety_routed": sum(1 for row in rows if row["safety_routed"]),
        "structured_args_grounded": sum(1 for row in rows if row["structured_args_grounded"]),
        "native_explicitly_paired": sum(1 for row in rows if row["native_parity_status"] in {"implemented", "implemented_via_native_editor_api"}),
        "native_shared_platform": sum(1 for row in rows if row["native_parity_status"] == "implemented_via_shared_platform"),
        "native_semantics_inherent": sum(1 for row in rows if row["native_parity_status"] == "native_semantics_inherent"),
        "native_parity_gaps": sum(1 for row in rows if row["native_parity_status"] == "native_gap"),
        "native_parity_unclassified": sum(1 for row in rows if row["native_parity_status"] == "unclassified"),
        "grounding_gaps": grounding_gaps,
        "prompt_grounding_complete": not grounding_gaps,
        "natural_language_qualified": sum(1 for row in natural_language_results if row["passed"]),
        "natural_language_case_count": len(natural_language_results),
        "natural_language_failures": [row for row in natural_language_results if not row["passed"]],
        "source_callable_count": len(source_functions),
        "source_directly_registered": len(directly_registered_source_functions),
        "source_unregistered_count": len(unregistered_source_functions),
        "source_unregistered_functions": unregistered_source_functions,
        "operations": rows,
    }


def format_unreal_prompt_surface_report(report: dict[str, Any]) -> str:
    lines = [
        "Unreal prompt surface audit",
        f"- Registered operations: {report.get('operation_count', 0)}",
        f"- Grounded by label: {report.get('label_grounded', 0)}",
        f"- Grounded by conversational label paraphrase: {report.get('paraphrase_grounded', 0)}",
        f"- Grounded by operation key: {report.get('key_grounded', 0)}",
        f"- Grounded by capability description: {report.get('description_grounded', 0)}",
        f"- Routed to exact target: {report.get('route_target_grounded', 0)}",
        f"- Safety-routed correctly: {report.get('safety_routed', 0)}",
        f"- Structured arguments grounded: {report.get('structured_args_grounded', 0)}",
        f"- Explicit TC-native parity pairs: {report.get('native_explicitly_paired', 0)}",
        f"- Shared platform equivalents: {report.get('native_shared_platform', 0)}",
        f"- Native semantics inherent: {report.get('native_semantics_inherent', 0)}",
        f"- Verified native gaps: {report.get('native_parity_gaps', 0)}",
        f"- Native parity still unclassified: {report.get('native_parity_unclassified', 0)}",
        f"- Prompt grounding complete: {bool(report.get('prompt_grounding_complete'))}",
        f"- Natural-language qualification: {report.get('natural_language_qualified', 0)}/{report.get('natural_language_case_count', 0)}",
        f"- Unreal Tools public source callables: {report.get('source_callable_count', 0)}",
        f"- Directly registered source callables: {report.get('source_directly_registered', 0)}",
        f"- Public source callables not directly registered: {report.get('source_unregistered_count', 0)}",
    ]
    for gap in report.get("grounding_gaps") or []:
        lines.append(f"- Gap: `{gap.get('operation')}`")
    return "\n".join(lines)


__all__ = [
    "UNREAL_PROMPT_SURFACE_SCHEMA",
    "UNREAL_NATURAL_LANGUAGE_QUALIFICATION_CASES",
    "audit_unreal_prompt_surface",
    "format_unreal_prompt_surface_report",
    "unreal_operation_prompt_examples",
]
