"""User-facing readiness contract for adopting Tech Connector in production.

This deliberately describes complete user jobs rather than equating registered
asset types or callable methods with product parity.
"""

from __future__ import annotations

from typing import Any, Mapping


COMPETITIVE_READINESS_SCHEMA = "tech_connector.competitive_readiness.v1"


def _workflow(
    workflow_id: str,
    label: str,
    status: str,
    summary: str,
    *,
    available: tuple[str, ...],
    missing: tuple[str, ...],
    external_tools: tuple[str, ...] = (),
    api_operations: tuple[str, ...] = (),
    ui_action: str,
    next_action: str,
) -> dict[str, Any]:
    return {
        "id": workflow_id,
        "label": label,
        "status": status,
        "summary": summary,
        "available": list(available),
        "missing_for_competitive_work": list(missing),
        "external_tools_recommended": list(external_tools),
        "api_operations": list(api_operations),
        "ui_action": ui_action,
        "next_action": next_action,
    }


def build_competitive_readiness_report(
    capability_report: Mapping[str, Any],
) -> dict[str, Any]:
    """Translate capability inventory into honest, user-job readiness guidance."""

    maturity = dict(capability_report.get("maturity_counts") or {})
    production_ready = int(maturity.get("production_ready") or 0)
    runtime_ready = int(maturity.get("runtime_ready") or 0)
    asset_type_count = int(capability_report.get("asset_type_count") or 0)
    operation_count = int(capability_report.get("editor_operation_count") or 0)
    unavailable = list(capability_report.get("unavailable_declared_operations") or ())

    workflows = [
        _workflow(
            "create_and_prototype",
            "Create and prototype",
            "usable",
            "Start from editable templates, author assets, open a level, and Play in Editor.",
            available=(
                "Playable starter templates",
                "Level and actor authoring",
                "Asset editors and project operations",
                "Play, simulation, build, and validation surfaces",
            ),
            missing=(
                "Production-polished template content",
                "Large-project performance qualification",
                "Complete guided onboarding and sample projects",
            ),
            api_operations=(
                "available_game_templates",
                "create_game_project_from_template",
                "validate_playable_project",
            ),
            ui_action="open_game_home",
            next_action="Create a template, open its level, and complete a measured Play in Editor validation.",
        ),
        _workflow(
            "produce_dcc_content",
            "Produce DCC content",
            "external_host_required",
            "Tech Connector coordinates and automates DCC work, but specialist creation still runs in installed hosts.",
            available=(
                "Cross-application context and bridges",
                "Typed DCC operations and official API discovery",
                "Import, conversion, validation, and source provenance",
                "Prompt-driven rigging, animation, scene, and material workflows",
            ),
            missing=(
                "Standalone production modeling, sculpting, UV, and retopology depth",
                "Native-quality curve, layer, graph, simulation, and render workflows",
                "Live-host qualification across supported application versions",
            ),
            external_tools=("Maya or Blender", "Houdini", "Substance 3D Painter/Designer"),
            api_operations=("capability_report", "qualify_dcc_release", "qualify_content_production"),
            ui_action="open_dcc_authoring",
            next_action="Connect the target DCC, run its live qualification, and keep host-native editing available.",
        ),
        _workflow(
            "build_gameplay",
            "Build gameplay",
            "partial",
            "Gameplay, animation, physics, AI, UI, audio, and debugging surfaces exist but are not uniformly production-qualified.",
            available=(
                "Gameplay classes and graphs",
                "Animation controllers and motion assets",
                "Physics, AI, UI, audio, save, input, and runtime tools",
                "First-, third-person, fighting, platformer, vehicle, and top-down templates",
                "Bounded temporal timeline, rewind reconstruction, causality, and subsystem inspectors",
                "Prediction, fighting rollback, host migration, travel, and reconnect foundations",
            ),
            missing=(
                "Fresh production evidence for every core vertical slice",
                "GPU capture and production-scale profiling evidence across supported hardware",
                "Cross-machine network scale plus accessibility and localization evidence",
            ),
            external_tools=("Unreal Engine or Unity for production fallback"),
            api_operations=("qualify_animation_gameplay_ai", "qualify_playable_project"),
            ui_action="open_engine_authoring",
            next_action="Finish and qualify third-person, fighting, and first-person projects end to end.",
        ),
        _workflow(
            "ship_and_support",
            "Ship and support",
            "qualified" if production_ready > 0 and not unavailable else "not_qualified",
            "Shipping readiness is evidence-gated; registered features never count as a release claim.",
            available=(
                "Windows packaging and launch-readiness auditing",
                "Build manifests, update staging, verification, and rollback operations",
                "Deterministic release channels and staged-rollout eligibility",
                "Redacted local crash reports, temporal breadcrumbs, and symbol inventories",
                "Recovery, profiling, source-control, and collaboration surfaces",
            ),
            missing=(
                "Production-qualified asset types" if production_ready == 0 else "Qualification across every used asset family",
                "Console, mobile, Vulkan, and Metal shipping paths",
                "Certification, operated crash ingestion, symbol storage, and sustained production-scale evidence",
            ),
            external_tools=("Established CI/CD, crash ingestion/storage, and platform SDK toolchains",),
            api_operations=(
                "audit_launch_readiness", "create_shipping_package_manifest",
                "verify_shipping_package", "create_release_channel_manifest",
                "capture_local_crash_report", "create_symbol_manifest",
            ),
            ui_action="open_build_and_deploy",
            next_action="Run Launch Readiness and resolve every blocking gate before making a shipping claim.",
        ),
    ]

    return {
        "schema": COMPETITIVE_READINESS_SCHEMA,
        "product_position": "production_assistant_and_prototyping_engine",
        "standalone_replacement_ready": False,
        "summary": (
            "Tech Connector is usable as a unified production assistant and prototyping engine. "
            "Competitive standalone DCC and commercial-engine replacement claims remain blocked "
            "until specialist depth, live-host behavior, and shipping workflows are qualified."
        ),
        "evidence": {
            "asset_type_count": asset_type_count,
            "editor_operation_count": operation_count,
            "runtime_ready_asset_type_count": runtime_ready,
            "production_ready_asset_type_count": production_ready,
            "unavailable_declared_operations": unavailable,
        },
        "status_legend": {
            "usable": "A user can complete the core job, with documented limitations.",
            "partial": "Substantial workflow exists, but competitive depth or evidence is incomplete.",
            "external_host_required": "Tech Connector coordinates the job; a specialist host remains required.",
            "not_qualified": "Do not rely on this workflow for a shipping claim yet.",
            "qualified": "The selected evidence gates passed for the declared scope.",
        },
        "workflows": workflows,
        "recommended_sequence": [
            "create_and_prototype",
            "produce_dcc_content",
            "build_gameplay",
            "ship_and_support",
        ],
    }


def format_competitive_readiness_report(report: Mapping[str, Any]) -> str:
    """Format the API contract as a useful prompt response, not a raw receipt."""

    evidence = dict(report.get("evidence") or {})
    lines = [
        "## Competitive readiness",
        str(report.get("summary") or "Readiness evidence is unavailable."),
        "",
        (
            f"Asset types: {int(evidence.get('asset_type_count') or 0)} · "
            f"Editor operations: {int(evidence.get('editor_operation_count') or 0)} · "
            f"Runtime-ready: {int(evidence.get('runtime_ready_asset_type_count') or 0)} · "
            f"Production-ready: {int(evidence.get('production_ready_asset_type_count') or 0)}"
        ),
    ]
    for workflow in report.get("workflows") or ():
        row = dict(workflow or {})
        lines.extend([
            "",
            f"### {row.get('label') or row.get('id')} — {str(row.get('status') or 'unknown').replace('_', ' ')}",
            str(row.get("summary") or ""),
        ])
        external = list(row.get("external_tools_recommended") or ())
        if external:
            lines.append("Still recommended today: " + ", ".join(str(item) for item in external))
        lines.append("Next: " + str(row.get("next_action") or "Review the workflow evidence."))
    return "\n".join(lines)


__all__ = ["COMPETITIVE_READINESS_SCHEMA", "build_competitive_readiness_report", "format_competitive_readiness_report"]
