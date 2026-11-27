"""One truthful, user-facing view of Unreal parity evidence and next actions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    build_unreal_parity_scorecard,
    load_latest_playable_project_qualification,
    load_parity_evidence,
)


_EXTERNAL_GATE_ACTIONS: dict[str, dict[str, Any]] = {
    "prompt.cloud_models": {
        "preview_operation": "native.preview_cloud_model_parity",
        "qualification_operation": "native.qualify_cloud_model_parity",
        "required_inputs": [
            "A connected official cloud-model account",
            "Explicit approval for the displayed bounded payloads to leave this machine",
        ],
        "user_prompt": "Preview the cloud model parity payloads before sending anything.",
    },
    "templates.device_matrix": {
        "qualification_operation": "native.qualify_device_template_matrix",
        "required_inputs": [
            "A physical OpenXR headset qualification report",
            "A physical handheld AR phone qualification report",
            "Rendered captures, runtime logs, and distinct device fingerprints",
        ],
        "user_prompt": "Qualify the VR and AR templates on my connected physical devices.",
    },
    "runtime.networking": {
        "prepare_operation": "native.create_distributed_network_plan",
        "host_operation": "native.execute_distributed_network_host_plan",
        "qualification_operation": "native.qualify_distributed_network_receipts",
        "required_inputs": [
            "At least two distinct physical machines",
            "The same signed plan and session token on every host",
            "Signed host receipts and complete runtime logs",
        ],
        "user_prompt": "Prepare the cross-machine multiplayer qualification plan.",
    },
    "runtime.platforms": {
        "qualification_operation": "native.assess_runtime_platform_matrix",
        "required_inputs": [
            "Qualification reports from every claimed desktop, mobile, console, web, and XR target",
            "Physical target hardware where the platform contract requires it",
        ],
        "user_prompt": "Assess the runtime platform matrix and show every missing target report.",
    },
    "production.network_scale": {
        "prepare_operation": "native.create_distributed_network_plan",
        "host_operation": "native.execute_distributed_network_host_plan",
        "qualification_operation": "native.qualify_distributed_network_receipts",
        "required_inputs": [
            "At least two distinct physical machines",
            "Eight authenticated packaged clients",
            "A sustained dedicated-server soak with security and recovery evidence",
        ],
        "user_prompt": "Prepare the physical multi-machine eight-client network-scale qualification.",
    },
    "production.shipping": {
        "qualification_operation": "native.qualify_production_shipping_parity",
        "required_inputs": [
            "Installed and candidate shipping packages signed by a trusted production certificate",
            "Trusted signer thumbprint and trusted timestamp",
            "Any required target-store or platform certification evidence",
        ],
        "user_prompt": "Qualify the signed production package, staged update, and rollback.",
    },
}


def assess_unreal_parity_readiness(
    source_root: str | Path,
    *,
    evidence_directory: str | Path | None = None,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Discover current evidence and return exact prompt-accessible closure steps."""

    root = Path(source_root).expanduser().resolve()
    evidence = (
        Path(evidence_directory).expanduser().resolve()
        if evidence_directory is not None
        else root / ".tech_connector" / "qualification"
    )
    receipts = load_parity_evidence(evidence)
    playable = load_latest_playable_project_qualification(root, evidence)
    scorecard = build_unreal_parity_scorecard(
        root,
        unreal_reference=unreal_reference,
        receipts=receipts,
        playable_project_receipt=playable or None,
    )
    blocked: list[dict[str, Any]] = []
    for dimension in scorecard["dimensions"]:
        for gate in dimension["gates"]:
            if gate["status"] == "passed":
                continue
            action = dict(_EXTERNAL_GATE_ACTIONS.get(gate["gate_id"]) or {})
            blocked.append({
                "gate_id": gate["gate_id"],
                "dimension_id": dimension["dimension_id"],
                "label": gate["label"],
                "weight": gate["weight"],
                "reason": gate["blocker"],
                "closure": action or {
                    "required_inputs": [],
                    "user_prompt": gate["blocker"],
                },
            })
    return {
        "schema": "tech_connector.unreal_parity_readiness.v1",
        "source_root": str(root),
        "evidence_directory": str(evidence),
        "evidence_receipt_count": len(receipts),
        "playable_matrix_discovered": bool(playable),
        "scorecard": scorecard,
        "blocked_gate_count": len(blocked),
        "blocked_gates": blocked,
        "external_action_count": sum(
            row["gate_id"] in _EXTERNAL_GATE_ACTIONS for row in blocked
        ),
        "complete": scorecard["all_dimensions_at_100"],
    }


__all__ = ["assess_unreal_parity_readiness"]
