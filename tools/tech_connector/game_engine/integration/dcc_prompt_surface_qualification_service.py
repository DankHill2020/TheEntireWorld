"""Scene-independent prompt and operation-contract qualification for DCC hosts.

This receipt proves that a request can be grounded to an exact registered
operation, that its safety policy is known, and that the adapter contract is
structurally executable.  It deliberately keeps live-host evidence separate.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from tech_connector.game_engine.integration.dcc_host_qualification_service import (
    HOST_ROLE_PROFILES,
)
from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
    dcc_prompt_to_operation,
)


DCC_PROMPT_SURFACE_SCHEMA = "tech_connector.dcc_prompt_surface_qualification.v1"


def _host_label(host: str) -> str:
    return {
        "3dsmax": "3ds Max",
        "motionbuilder": "MotionBuilder",
        "substance_painter": "Substance Painter",
    }.get(host, host.replace("_", " ").title())


def operation_prompt_examples(host: str, operation_key: str) -> list[str]:
    operation = dcc_operation_registry(host)[operation_key]
    label = str(operation.label or operation_key).strip()
    structured = ""
    if operation.required:
        structured = " with {" + ", ".join(
            f'\"{name}\": \"<{name}>\"' for name in operation.required
        ) + "}"
    host_label = _host_label(host)
    return [
        f"In {host_label}, {label}{structured}",
        f"In {host_label}, run {operation_key}{structured}",
        f"Using {host_label}, please {label.lower()}{structured}",
    ]


def qualify_dcc_prompt_surfaces() -> dict[str, Any]:
    hosts: list[dict[str, Any]] = []
    all_rows: list[dict[str, Any]] = []
    for host in sorted(HOST_ROLE_PROFILES):
        if host == "unreal":
            continue
        registry = dcc_operation_registry(host)
        rows: list[dict[str, Any]] = []
        for key, operation in sorted(registry.items()):
            examples = operation_prompt_examples(host, key)
            resolved = [dcc_prompt_to_operation(host, prompt) for prompt in examples]
            required = tuple(operation.required or ())
            optional = dict(operation.optional or {})
            callable_path = str(operation.function or "").strip()
            contract_errors: list[str] = []
            if not callable_path or not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+",
                callable_path,
            ):
                contract_errors.append("invalid_callable_path")
            if set(required) & set(optional):
                contract_errors.append("required_optional_overlap")
            if len(required) != len(set(required)):
                contract_errors.append("duplicate_required_slot")
            if not str(operation.label or "").strip():
                contract_errors.append("missing_label")
            if not str(operation.description or "").strip():
                contract_errors.append("missing_description")
            from tech_connector.services.dcc_argument_schema_service import wrapper_contract_status
            wrapper = wrapper_contract_status(operation)
            contract_errors.extend(wrapper["findings"])
            row = {
                "wrapper_binding": wrapper["status"],
                "host": host,
                "operation": key,
                "function": callable_path,
                "mutates_project": bool(operation.mutates_project),
                "required_slots": list(required),
                "optional_slots": sorted(optional),
                "prompt_examples": examples,
                "resolved_operations": resolved,
                "label_grounded": resolved[0] == key,
                "key_grounded": resolved[1] == key,
                "polite_label_grounded": resolved[2] == key,
                "safety_contract": (
                    "confirmation_required" if operation.mutates_project else "read_only"
                ),
                "contract_errors": contract_errors,
                "contract_qualified": not contract_errors,
                "evidence_class": "scene_independent_prompt_and_adapter_contract",
                "live_host_verified": False,
            }
            rows.append(row)
            all_rows.append(row)
        complete = all(
            row["label_grounded"]
            and row["key_grounded"]
            and row["polite_label_grounded"]
            and row["contract_qualified"]
            for row in rows
        )
        hosts.append({
            "host": host,
            "operation_count": len(rows),
            "qualified_operation_count": sum(
                row["label_grounded"]
                and row["key_grounded"]
                and row["polite_label_grounded"]
                and row["contract_qualified"]
                for row in rows
            ),
            "scene_independent_qualified": complete,
            "live_host_verified": False,
            "operations": rows,
        })
    qualified = sum(
        row["label_grounded"]
        and row["key_grounded"]
        and row["polite_label_grounded"]
        and row["contract_qualified"]
        for row in all_rows
    )
    return {
        "schema": DCC_PROMPT_SURFACE_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evidence_class": "scene_independent_prompt_and_adapter_contract",
        "live_host_claim": False,
        "operation_count": len(all_rows),
        "qualified_operation_count": qualified,
        "success_rate": qualified / len(all_rows) if all_rows else 1.0,
        "prompt_grounding_complete": qualified == len(all_rows),
        "hosts": hosts,
        "failures": [
            row for row in all_rows
            if not (
                row["label_grounded"] and row["key_grounded"]
                and row["polite_label_grounded"] and row["contract_qualified"]
            )
        ],
        "limitations": [
            "No vendor application or production scene was required or launched.",
            "The receipt proves request grounding, safety metadata, and adapter contracts.",
            "Native execution, visual fidelity, performance, and undo recovery require separate live-host evidence.",
        ],
    }


__all__ = [
    "DCC_PROMPT_SURFACE_SCHEMA",
    "operation_prompt_examples",
    "qualify_dcc_prompt_surfaces",
]
