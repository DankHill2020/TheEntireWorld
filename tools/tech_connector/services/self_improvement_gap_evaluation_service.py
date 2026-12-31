"""Broad capability-gap evaluation wired into approval-gated maintenance.

The suite separates a defect (something broke) from a capability gap (the
system behaved consistently but could not meet a production expectation).
Failures become persistent, redacted maintenance findings. Passing a later
evaluation resolves the same stable finding, providing measurable learning
without silently authorizing source changes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys
import time
from typing import Any, Callable, Mapping, Sequence

from tech_connector.models.constants import APP_VERSION
from tech_connector.game_engine.integration.code_edit_prompt_qualification_service import (
    qualify_code_edit_prompts,
)
from tech_connector.game_engine.integration.prompt_context_qualification_service import (
    qualify_prompt_context_resolution,
)
from tech_connector.game_engine.integration.dcc_prompt_surface_qualification_service import (
    qualify_dcc_prompt_surfaces,
)
from tech_connector.services.code_operation_service import validate_expected_code
from tech_connector.services.maintenance_service import MaintenanceService
from tech_connector.services.prompt.pipeline_prompt_flow_service import (
    resolve_pipeline_prompt_flow,
)
from tech_connector.services.prompt.prompt_execution_context_service import (
    gather_prompt_context_candidates,
)


SELF_IMPROVEMENT_GAP_SCHEMA = "tech_connector.self_improvement_gap_evaluation.v1"


@dataclass(frozen=True)
class GapEvaluationCase:
    case_id: str
    domain: str
    capability: str
    expected: Any
    severity: str = "medium"
    code_completable: bool = True
    owner_candidates: tuple[str, ...] = ()
    validation_targets: tuple[str, ...] = ()


@dataclass
class _Outcome:
    case: GapEvaluationCase
    passed: bool
    observed: Any
    evidence: dict[str, Any]
    elapsed_ms: float


_CONTEXT_CASES: tuple[tuple[str, str], ...] = (
    ("explain this file", "that_file"),
    ("walk me through the open module", "that_file"),
    ("what does this script do?", "that_file"),
    ("explain this function", "that_function"),
    ("what is this method responsible for?", "that_function"),
    ("show me the callable under the cursor", "that_function"),
    ("explain this class", "that_class"),
    ("review the active type", "that_class"),
    ("fix the highlighted code", "editor_selection"),
    ("why is the selected block wrong?", "editor_selection"),
    ("refactor these selected lines", "editor_selection"),
    ("what is wrong here?", "cursor_location"),
    ("inspect the current line", "cursor_location"),
    ("fix these errors", "editor_diagnostics"),
    ("why are the current diagnostics appearing?", "editor_diagnostics"),
    ("debug the last exception", "runtime_output"),
    ("explain this traceback", "runtime_output"),
    ("clean up these imports", "editor_imports"),
    ("which current imports are unused?", "editor_imports"),
    ("analyze this", "editor_selection"),
    ("fix this", "editor_selection"),
    ("review this", "editor_selection"),
    ("debug this", "editor_selection"),
    ("summarize this", "editor_selection"),
)


_PIPELINE_CASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Build a pipeline to export the selected Maya mesh to C:/tmp/a.fbx and import it into Unreal at /Game/Test.", ("maya", "unreal")),
    ("Create a Blender to Unreal workflow: bevel the selected prop, export FBX, import it into /Game/Props, then validate it.", ("blender", "unreal")),
    ("Build a pipeline to export the selected Maya character skeleton and skinned meshes, import them into Blender, and build a control rig.", ("maya", "blender")),
    ("Create a MotionBuilder to Unreal animation pipeline using /Game/Characters/Hero/Hero_Skeleton and verify the imported take.", ("motionbuilder", "unreal")),
    ("Build a Maya to Blender to Unreal validation pipeline with FBX transfer, applied transforms, one LOD, import, and validation.", ("maya", "blender", "unreal")),
    ("Make a Houdini to Unreal pipeline that bakes the selected procedural mesh, exports FBX, imports into /Game/Environment, and validates collision.", ("houdini", "unreal")),
    ("Create a Substance Painter to Unreal workflow that exports the current texture set and imports the maps into /Game/Materials.", ("substance_painter", "unreal")),
    ("Build a Blender to Maya animation handoff pipeline with FBX export, import, frame-range preservation, and skeleton validation.", ("blender", "maya")),
    ("Create a Maya rig publishing pipeline that validates naming, exports the selected skinned character, and verifies the FBX artifact.", ("maya",)),
    ("Build a Houdini cache handoff workflow that exports the selected simulation and imports it into Unreal for validation.", ("houdini", "unreal")),
)


def _environment() -> dict[str, str]:
    return {
        "application": "Tech Connector",
        "application_version": APP_VERSION.lstrip("v"),
        "platform": platform.system().casefold(),
        "python": sys.version.split()[0],
    }


def _facts() -> dict[str, Any]:
    return {
        "active_path": "C:/qualification/rig.py",
        "active_editor": {
            "path": "C:/qualification/rig.py",
            "cursor_line": 12,
            "cursor_column": 9,
            "selection_start_line": 11,
            "selection_end_line": 13,
            "selection_text": "broken_call()",
            "current_function": "repair",
            "current_class": "Rig",
            "imports": ["maya.cmds", "pathlib.Path"],
            "diagnostics": [{"line": 12, "message": "undefined name"}],
            "runtime_output": "Traceback: NameError: broken_call",
        },
    }


def _context_outcomes() -> list[_Outcome]:
    outcomes: list[_Outcome] = []
    facts = _facts()
    for index, (prompt, expected) in enumerate(_CONTEXT_CASES, 1):
        started = time.perf_counter()
        _candidates, resolved = gather_prompt_context_candidates(
            prompt, {"primary_route": "project_search"}, facts,
        )
        selected = dict(resolved.get(expected) or {})
        passed = expected in resolved and float(selected.get("confidence") or 0.0) == 1.0
        outcomes.append(_Outcome(
            GapEvaluationCase(
                f"semantic.context.{index:03d}", "semantic_comprehension",
                f"Resolve {prompt!r} to {expected}", expected, "high", True,
                ("tech_connector.services.prompt.prompt_execution_context_service.gather_prompt_context_candidates",),
                ("tech_connector/tests/test_context_prompt_reliability.py",),
            ),
            passed, sorted(resolved), {"prompt": prompt, "resolved": resolved},
            (time.perf_counter() - started) * 1000.0,
        ))
    return outcomes


def _receipt_outcomes(receipt: Mapping[str, Any], *, prefix: str, domain: str) -> list[_Outcome]:
    outcomes: list[_Outcome] = []
    for index, raw in enumerate(receipt.get("cases") or (), 1):
        row = dict(raw)
        passed = bool(row.get("ok")) if "ok" in row else row.get("status") == "passed"
        case_id = str(row.get("case_id") or f"{index:03d}")
        failure = row.get("failures") or row.get("failure") or []
        outcomes.append(_Outcome(
            GapEvaluationCase(
                f"{prefix}.{case_id}", domain,
                str(row.get("prompt") or case_id), "pass", "high", True,
                ((
                    "tech_connector.services.prompt.prompt_execution_context_service.gather_prompt_context_candidates"
                    if domain == "semantic_comprehension"
                    else "tech_connector.services.prompt.prompt_route_service.classify_prompt_route"
                ),),
                ((
                    "tech_connector/tests/test_prompt_context_qualification.py"
                    if domain == "semantic_comprehension"
                    else "tech_connector/tests/test_code_edit_prompt_qualification.py"
                ),),
            ),
            passed,
            "pass" if passed else failure,
            {key: value for key, value in row.items() if key not in {"prompt"}},
            float(row.get("elapsed_ms") or 0.0),
        ))
    return outcomes


def _pipeline_outcomes(source_root: Path) -> list[_Outcome]:
    outcomes: list[_Outcome] = []
    for index, (prompt, expected_hosts) in enumerate(_PIPELINE_CASES, 1):
        started = time.perf_counter()
        try:
            flow = resolve_pipeline_prompt_flow(prompt, [str(source_root)])
            graph = dict(flow.get("action_graph") or {})
            actual_hosts = tuple(
                str(stage.get("host") or "").casefold()
                for stage in graph.get("stages") or ()
                if stage.get("host")
            )
            cursor = 0
            for host in actual_hosts:
                if cursor < len(expected_hosts) and host == expected_hosts[cursor]:
                    cursor += 1
            actionable_inputs = all(
                item.get("question") and item.get("argument")
                for item in graph.get("required_inputs") or ()
            )
            passed = (
                (flow.get("route_decision") or {}).get("route") == "pipeline_graph"
                and cursor == len(expected_hosts)
                and not (graph.get("gaps") or graph.get("capability_gaps"))
                and (bool(graph.get("success")) or actionable_inputs)
            )
            evidence = {
                "prompt": prompt,
                "actual_hosts": actual_hosts,
                "operations": [stage.get("operation") for stage in graph.get("stages") or ()],
                "gaps": graph.get("gaps") or graph.get("capability_gaps") or [],
                "required_inputs": graph.get("required_inputs") or [],
            }
        except Exception as exc:
            passed = False
            actual_hosts = ()
            evidence = {"prompt": prompt, "error": f"{type(exc).__name__}: {exc}"}
        outcomes.append(_Outcome(
            GapEvaluationCase(
                f"art_pipeline.flow.{index:03d}", "art_pipeline_understanding",
                "Create a grounded, executable cross-application graph in the requested host order",
                list(expected_hosts), "high", True,
                ("tech_connector.services.prompt.pipeline_prompt_flow_service.resolve_pipeline_prompt_flow",),
                ("tech_connector/benchmarks/tests/test_pipeline_cross_dcc_prompt_variants.py",),
            ),
            passed, list(actual_hosts), evidence,
            (time.perf_counter() - started) * 1000.0,
        ))
    return outcomes


def _generation_specs() -> tuple[dict[str, Any], ...]:
    common = {
        "method_contracts": [{"name": "transform", "signature": "transform(value)"}],
        "quality_gates": [{"id": "syntax"}],
        "acceptance_tests": [{"id": "behavior"}],
    }
    return (
        {"id": "valid_function", "code": "def transform(value):\n    return value * 2\n", "accept": True},
        {"id": "valid_class", "code": "class Processor:\n    def transform(self, value):\n        return value * 2\n", "classes": [{"name": "Processor"}], "accept": True},
        {"id": "syntax_error", "code": "def transform(:\n    return 1\n", "accept": False},
        {"id": "missing_class", "code": "def transform(value):\n    return value\n", "classes": [{"name": "Processor"}], "accept": False},
        {"id": "placeholder_colon_ellipsis", "code": "class Processor:\n    def transform(self, value): ...\n", "classes": [{"name": "Processor"}], "accept": False},
        {"id": "missing_contracts", "code": "def transform(value):\n    return value\n", "accept": False, "omit": "method_contracts"},
        {"id": "missing_gates", "code": "def transform(value):\n    return value\n", "accept": False, "omit": "quality_gates"},
        {"id": "missing_tests", "code": "def transform(value):\n    return value\n", "accept": False, "omit": "acceptance_tests"},
        {"id": "pass_only_body", "code": "def transform(value):\n    pass\n", "accept": False},
        {"id": "ast_ellipsis_body", "code": "def transform(value):\n    ...\n", "accept": False},
        {"id": "wrong_required_symbol", "code": "def unrelated(value):\n    return value\n", "accept": False},
        {"id": "todo_placeholder", "code": "def transform(value):\n    # TODO: implement later\n    return None\n", "accept": False},
        {"id": "top_level_side_effect", "code": "def transform(value):\n    return value\n\ntransform(1)\n", "accept": False},
        {"id": "empty_source", "code": "", "accept": False},
        {"id": "expected_class_and_function", "code": "class Processor:\n    def transform(self, value):\n        return value\n\ndef transform(value):\n    return Processor().transform(value)\n", "classes": [{"name": "Processor"}], "accept": True},
    )


def _generation_outcomes() -> list[_Outcome]:
    outcomes: list[_Outcome] = []
    for spec in _generation_specs():
        started = time.perf_counter()
        arguments = {
            "representative_code": spec["code"],
            "expected_classes": spec.get("classes") or [],
            "method_contracts": [{"name": "transform", "signature": "transform(value)"}],
            "quality_gates": [{"id": "syntax"}],
            "acceptance_tests": [{"id": "behavior"}],
        }
        arguments.pop(str(spec.get("omit") or ""), None)
        result = validate_expected_code(**arguments)
        accepted = bool(result.get("ok"))
        expected_accept = bool(spec["accept"])
        outcomes.append(_Outcome(
            GapEvaluationCase(
                f"code_generation.guard.{spec['id']}", "code_generation",
                f"Generation guard must {'accept' if expected_accept else 'reject'} {spec['id']}",
                expected_accept, "critical" if not expected_accept else "high", True,
                ("tech_connector.services.code_operation_service.validate_expected_code",),
                ("tech_connector/tests/test_self_improvement_gap_evaluation.py",),
            ),
            accepted == expected_accept,
            accepted,
            {"validator": result, "source_excerpt": spec["code"][:1200]},
            (time.perf_counter() - started) * 1000.0,
        ))
    return outcomes


def _dcc_prompt_surface_outcomes() -> list[_Outcome]:
    """Turn the entire non-Unreal registered DCC surface into stable gap cases."""
    report = qualify_dcc_prompt_surfaces()
    outcomes: list[_Outcome] = []
    for host in report.get("hosts") or ():
        for row in host.get("operations") or ():
            key = str(row.get("operation") or "unknown")
            passed = bool(
                row.get("label_grounded")
                and row.get("key_grounded")
                and row.get("polite_label_grounded")
                and row.get("contract_qualified")
            )
            outcomes.append(_Outcome(
                GapEvaluationCase(
                    f"dcc_prompt_surface.{host.get('host')}.{key}",
                    "dcc_api_understanding",
                    "Understand and contract-qualify the registered operation without a live scene",
                    key,
                    "high",
                    True,
                    (
                        "tech_connector.game_engine.integration.dcc_operation_service.dcc_prompt_to_operation",
                        "tech_connector.game_engine.integration.dcc_operation_service.dcc_operation_registry",
                    ),
                    ("tech_connector/tests/test_dcc_prompt_surface_qualification.py",),
                ),
                passed,
                list(row.get("resolved_operations") or ()),
                dict(row),
                0.0,
            ))
    return outcomes


def run_self_improvement_gap_evaluation(
    output_directory: str | Path, *, source_root: str | Path,
    maintenance: MaintenanceService | None = None,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Run the broad deterministic suite and persist learnable gap findings."""

    suite_started = time.perf_counter()
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    root = Path(source_root).expanduser().resolve()
    service = maintenance or MaintenanceService(state_directory or output / "maintenance")
    previous_path = output / "self-improvement-gap-evaluation.json"
    previous = {}
    if previous_path.is_file():
        try:
            previous = json.loads(previous_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}

    prompt_dir = output / "prompt-context"
    code_dir = output / "code-edit"
    context_receipt = qualify_prompt_context_resolution(prompt_dir)
    active = code_dir / "fixture.py"
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_text("def transform(value):\n    return value\n", encoding="utf-8")
    code_receipt = qualify_code_edit_prompts(code_dir, active_path=active)

    outcomes = [
        *_receipt_outcomes(context_receipt, prefix="prompt_context", domain="semantic_comprehension"),
        *_receipt_outcomes(code_receipt, prefix="code_edit", domain="code_generation"),
        *_context_outcomes(),
        *_pipeline_outcomes(root),
        *_generation_outcomes(),
        *_dcc_prompt_surface_outcomes(),
    ]
    old_failed = {
        str(row.get("case_id")) for row in previous.get("cases") or ()
        if row.get("status") == "failed"
    }
    cases: list[dict[str, Any]] = []
    for outcome in outcomes:
        case = outcome.case
        incident = None
        diagnosis = None
        if outcome.passed:
            service.resolve_capability_gap(case.case_id)
        else:
            incident = service.capture_capability_gap(
                gap_id=case.case_id, domain=case.domain,
                capability=case.capability, expected=case.expected,
                observed=outcome.observed, evidence=outcome.evidence,
                environment=_environment(), severity=case.severity,
                code_completable=case.code_completable,
                improvement_plan={
                    "owner_candidates": list(case.owner_candidates),
                    "validation_targets": list(case.validation_targets),
                    "implementation_hint": (
                        "Strengthen the existing owner to satisfy the failed expectation; "
                        "add the exact evaluation case as a regression before changing behavior."
                    ),
                    "approval_required": True,
                },
            )
            diagnosis = service.diagnose(str(incident["incident_id"]))
        cases.append({
            **asdict(case),
            "status": "passed" if outcome.passed else "failed",
            "observed": outcome.observed,
            "evidence": outcome.evidence,
            "elapsed_ms": round(outcome.elapsed_ms, 4),
            "trend": (
                "resolved" if outcome.passed and case.case_id in old_failed
                else "persistent" if not outcome.passed and case.case_id in old_failed
                else "new_gap" if not outcome.passed
                else "stable_pass"
            ),
            "maintenance_incident_id": (incident or {}).get("incident_id", ""),
            "improvement": {
                "requires_approval": not outcome.passed,
                "local_candidates": len((diagnosis or {}).get("candidates") or ()),
                "local_plan_available": bool(
                    ((diagnosis or {}).get("capability_gap") or {}).get("local_plan_available")
                ),
                "recommended_next_step": str(
                    ((diagnosis or {}).get("capability_gap") or {}).get("recommended_next_step")
                    or "none"
                ),
                "research_recommended": bool(
                    ((diagnosis or {}).get("web_research") or {}).get("recommended")
                ),
                "automatic_source_changes": False,
            },
        })

    passed = sum(row["status"] == "passed" for row in cases)
    by_domain: dict[str, dict[str, Any]] = {}
    for row in cases:
        bucket = by_domain.setdefault(row["domain"], {"passed": 0, "failed": 0, "total": 0})
        bucket[row["status"]] += 1
        bucket["total"] += 1
    for bucket in by_domain.values():
        bucket["success_rate"] = bucket["passed"] / bucket["total"] if bucket["total"] else 0.0

    report = {
        "schema": SELF_IMPROVEMENT_GAP_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(root),
        "total": len(cases),
        "passed": passed,
        "failed": len(cases) - passed,
        "success_rate": passed / len(cases) if cases else 0.0,
        "elapsed_seconds": round(time.perf_counter() - suite_started, 4),
        "domains": dict(sorted(by_domain.items())),
        "new_gaps": sum(row["trend"] == "new_gap" for row in cases),
        "persistent_gaps": sum(row["trend"] == "persistent" for row in cases),
        "resolved_gaps": sum(row["trend"] == "resolved" for row in cases),
        "approval_policy": service.policy.to_dict(),
        "maintenance_status": service.status(),
        "cases": cases,
    }
    temporary = previous_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(previous_path)
    report["report_path"] = str(previous_path)
    return report


__all__ = [
    "GapEvaluationCase",
    "SELF_IMPROVEMENT_GAP_SCHEMA",
    "run_self_improvement_gap_evaluation",
]
