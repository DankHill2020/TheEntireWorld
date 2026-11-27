"""Executable qualification for referential and active-context prompts."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.engine.request_engine import RequestEngine
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.dcc_execution_service import build_dcc_execution_request
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.editor_action_context_service import editor_action_context_from_source
from tech_connector.services.prompt.prompt_execution_context_service import gather_prompt_context_candidates


PROMPT_CONTEXT_BENCHMARK_ID = "tech_connector.prompt_context.v1"


_EDITOR_CASES: tuple[tuple[str, str], ...] = (
    ("Explain this file", "that_file"),
    ("Review the current file", "that_file"),
    ("Explain this function", "that_function"),
    ("Who calls this method?", "that_function"),
    ("Explain this class", "that_class"),
    ("Fix the highlighted code", "editor_selection"),
    ("Debug the selected block", "editor_selection"),
    ("What is wrong here?", "cursor_location"),
    ("Fix these errors", "editor_diagnostics"),
    ("Explain this traceback", "runtime_output"),
    ("Clean up these imports", "editor_imports"),
)

_GENERIC_SELECTION_CASES = (
    "Explain this", "Review this", "Fix this", "Debug this", "Analyze this", "Summarize this",
)

_APPLICATION_CASES: tuple[tuple[str, str], ...] = (
    ("maya", "Fix this rig"),
    ("unreal", "Debug this Blueprint"),
    ("blender", "Modify the selected objects"),
    ("houdini", "Explain these nodes"),
)

_SYMBOL_CASES: tuple[tuple[str, str], ...] = (
    ("Explain this function", "Rig.repair"),
    ("How do I use the current function?", "Rig.repair"),
    ("Who calls this function?", "Rig.repair"),
    ("What does this function call?", "Rig.repair"),
    ("Show the implementation of this function", "Rig.repair"),
    ("Explain this class", "Rig"),
)


def qualify_prompt_context_resolution(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Run bounded editor and creative-application context tasks and write a receipt."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    timings: list[float] = []
    facts = _editor_facts()

    def run(case_id: str, operation) -> None:
        started = time.perf_counter()
        failure = ""
        details: dict[str, Any] = {}
        try:
            details = dict(operation() or {})
            passed = bool(details.pop("passed", False))
            if not passed:
                failure = str(details.pop("failure", "Expected context was not resolved."))
        except Exception as exc:  # qualification must report a failed case, not abort the matrix
            passed = False
            failure = f"{type(exc).__name__}: {exc}"
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        timings.append(elapsed_ms)
        results.append({
            "case_id": case_id,
            "status": "passed" if passed else "failed",
            "elapsed_ms": round(elapsed_ms, 4),
            "failure": failure,
            "details": details,
        })

    for index, (prompt, expected) in enumerate(_EDITOR_CASES, 1):
        run(f"editor-{index:02d}", lambda prompt=prompt, expected=expected: _resolve_case(prompt, expected, facts))
    for index, prompt in enumerate(_GENERIC_SELECTION_CASES, 1):
        run(f"generic-{index:02d}", lambda prompt=prompt: _generic_selection_case(prompt, facts))
    for index, (host, prompt) in enumerate(_APPLICATION_CASES, 1):
        run(f"application-{index:02d}", lambda host=host, prompt=prompt: _application_case(host, prompt, facts))
    for index, case in enumerate(_unreal_context_cases(), 1):
        run(f"unreal-{index:02d}", lambda case=case: _unreal_operation_context_case(case))

    source_path = output / "prompt_context_fixture.py"
    source = _symbol_fixture_source()
    source_path.write_text(source, encoding="utf-8")
    editor = editor_action_context_from_source(str(source_path), source, cursor_line=8)
    engine = RequestEngine.__new__(RequestEngine)
    for index, (prompt, expected_symbol) in enumerate(_SYMBOL_CASES, 1):
        run(
            f"symbol-{index:02d}",
            lambda prompt=prompt, expected_symbol=expected_symbol: _symbol_case(
                engine, output, editor, prompt, expected_symbol,
            ),
        )

    passed_count = sum(row["status"] == "passed" for row in results)
    total = len(results)
    report_path = output / "prompt_context_parity.json"
    receipt: dict[str, Any] = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "prompt.context_resolution",
        "status": "passed" if passed_count == total and total > 0 else "failed",
        "unreal_reference": str(unreal_reference),
        "benchmark_id": PROMPT_CONTEXT_BENCHMARK_ID,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "metrics": {
            "total_cases": total,
            "passed_cases": passed_count,
            "failed_cases": total - passed_count,
            "success_rate": (passed_count / total) if total else 0.0,
            "p95_ms": _percentile(timings, 0.95),
            "maximum_ms": round(max(timings), 4) if timings else 0.0,
        },
        "artifacts": [str(report_path), str(source_path)],
        "cases": results,
    }
    temporary = report_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(report_path)
    return receipt | {"report": str(report_path)}


def _resolve_case(prompt: str, expected: str, facts: dict[str, Any]) -> dict[str, Any]:
    _candidates, resolved = gather_prompt_context_candidates(prompt, {"primary_route": "project_search"}, facts)
    row = dict(resolved.get(expected) or {})
    return {
        "passed": expected in resolved and float(row.get("confidence") or 0.0) == 1.0,
        "prompt": prompt,
        "expected_reference": expected,
        "resolved_references": sorted(resolved),
    }


def _generic_selection_case(prompt: str, facts: dict[str, Any]) -> dict[str, Any]:
    _candidates, resolved = gather_prompt_context_candidates(prompt, {"primary_route": "project_search"}, facts)
    return {
        "passed": dict(resolved.get("editor_selection") or {}).get("value") == "broken_call()"
        and dict(resolved.get("that_file") or {}).get("value") == "C:/project/rig.py",
        "prompt": prompt,
        "resolved_references": sorted(resolved),
    }


def _application_case(host: str, prompt: str, facts: dict[str, Any]) -> dict[str, Any]:
    application_facts = dict(facts) | {
        "application_context": {"id": host, "name": host.title(), "category": "DCC"},
        "application_selection": {
            "application": host,
            "provider": host,
            "selected_objects": [{"name": f"{host}_selected", "object_type": "selection"}],
            "selection_count": 1,
        },
    }
    _candidates, resolved = gather_prompt_context_candidates(
        prompt, {"primary_route": "dcc_operation"}, application_facts,
    )
    selected = list(dict(resolved.get("selected_objects") or {}).get("value") or ())
    return {
        "passed": bool(selected) and selected[0].get("name") == f"{host}_selected"
        and "editor_selection" not in resolved,
        "prompt": prompt,
        "host": host,
        "resolved_references": sorted(resolved),
    }


def _unreal_operation_context_case(case: dict[str, Any]) -> dict[str, Any]:
    prompt = str(case["prompt"])
    decision = classify_prompt_route(prompt)
    request = build_dcc_execution_request(
        {
            "execution_environment": decision.execution_environment,
            "operation_mode": decision.operation_mode,
            "target_type": decision.target_type,
            "target_identifier": decision.target_identifier,
            "callable_name": decision.callable_name,
            "mutation_scope": decision.mutation_scope,
            "missing_info": list(decision.missing_info),
            "keyword_args": dict(decision.keyword_args),
        },
        RequestContext(text=prompt, extras=dict(case.get("extras") or {})),
    )
    expected_args = dict(case.get("expected_args") or {})
    absent_args = set(case.get("absent_args") or ())
    expected_missing = set(case.get("expected_missing") or ())
    passed = (
        request.target_identifier == case["target"]
        and all(request.keyword_args.get(key) == value for key, value in expected_args.items())
        and all(key not in request.keyword_args for key in absent_args)
        and set(request.missing_slots) == expected_missing
    )
    return {
        "passed": passed, "prompt": prompt, "expected_target": case["target"],
        "actual_target": request.target_identifier, "keyword_args": request.keyword_args,
        "missing_slots": request.missing_slots,
    }


def _unreal_context_cases() -> tuple[dict[str, Any], ...]:
    blueprint = "/Game/Characters/BP_Hero"
    mesh = "/Game/Characters/SK_Hero"
    sequence = "/Game/Cinematics/LS_Trailer"
    return (
        {"prompt": "In Unreal, compile this Blueprint", "target": "blueprint.compile",
         "extras": {"app_context": {"selected_assets": [blueprint]}},
         "expected_args": {"asset_path": blueprint}, "expected_missing": ()},
        {"prompt": "In Unreal, inspect sockets on this Skeletal Mesh", "target": "skeletal.inspect_sockets",
         "extras": {"app_context": {"active_asset_path": mesh}},
         "expected_args": {"skeletal_mesh_path": mesh}, "expected_missing": ()},
        {"prompt": "In Unreal, connect these Blueprint pins", "target": "blueprint.connect_node_pins",
         "extras": {"app_context": {"active_asset_path": blueprint, "active_graph_name": "EventGraph",
                                      "selected_graph_nodes": ["Source", "Target"],
                                      "selected_graph_pins": ["then", "execute"]}},
         "expected_args": {"blueprint_path": blueprint, "graph_name": "EventGraph", "source_node": "Source",
                           "target_node": "Target", "source_pin": "then", "target_pin": "execute"},
         "expected_missing": ()},
        {"prompt": "In Unreal, preflight this sequence JSON before importing it",
         "target": "sequencer.preflight_import_json", "extras": {"attached_files": ["C:/shots/sequence.json"]},
         "expected_args": {"anim_dict_path": "C:/shots/sequence.json"}, "expected_missing": ()},
        {"prompt": "In Unreal, create a cinematic sequence from this JSON",
         "target": "sequencer.create_cinematic_from_json", "extras": {"selected_files": ["C:/shots/cinematic.json"]},
         "expected_args": {"anim_dict_path": "C:/shots/cinematic.json"}, "expected_missing": ()},
        {"prompt": "In Unreal, render this Level Sequence", "target": "sequencer.render",
         "extras": {"app_context": {"active_asset_path": sequence}},
         "expected_args": {"level_sequence_path": sequence}, "expected_missing": ("output_directory",)},
        {"prompt": "In Unreal, delete this selected asset", "target": "asset.delete",
         "extras": {"app_context": {"selected_assets": [blueprint, mesh]}},
         "expected_args": {"asset_paths": [blueprint, mesh]}, "expected_missing": ()},
        {"prompt": "In Unreal, rename this asset to BP_Hero2", "target": "asset.rename",
         "extras": {"app_context": {"selected_assets": [blueprint]}},
         "expected_args": {"asset_path": blueprint, "new_name": "BP_Hero2"}, "expected_missing": ()},
        {"prompt": "In Unreal, resolve the selected actor", "target": "level.resolve_actor",
         "extras": {"app_context": {"active_actor": "LesterPhoenix"}},
         "expected_args": {}, "expected_missing": ()},
        {"prompt": "In Unreal, compile this Blueprint", "target": "blueprint.compile",
         "extras": {"app_context": {"selected_assets": [blueprint, "/Game/Characters/BP_Enemy"]}},
         "expected_args": {}, "absent_args": ("asset_path",), "expected_missing": ("asset_path",)},
        {"prompt": "In Unreal, preflight this sequence JSON before importing it",
         "target": "sequencer.preflight_import_json",
         "extras": {"attached_files": ["C:/shots/one.json", "C:/shots/two.json"]},
         "expected_args": {}, "absent_args": ("anim_dict_path",), "expected_missing": ("anim_dict_path",)},
    )
def _symbol_case(
    engine: RequestEngine,
    output: Path,
    editor: dict[str, Any],
    prompt: str,
    expected_symbol: str,
) -> dict[str, Any]:
    context = RequestContext(
        text=prompt,
        current_file_path=str(output / "prompt_context_fixture.py"),
        project_roots=(str(output),),
        extras={"active_editor": editor},
    )
    result = engine._fast_contextual_symbol_inspection(context)
    selected = str((result.metadata if result else {}).get("selected_callable") or "")
    return {
        "passed": result is not None and selected == expected_symbol,
        "prompt": prompt,
        "expected_symbol": expected_symbol,
        "selected_symbol": selected,
    }


def _editor_facts() -> dict[str, Any]:
    return {
        "active_path": "C:/project/rig.py",
        "active_editor": {
            "path": "C:/project/rig.py",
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


def _symbol_fixture_source() -> str:
    return '''class Rig:
    """Small qualification rig."""

    def helper(self, value):
        return value + 1

    def repair(self, value=1):
        """Repair the rig."""
        return self.helper(value)


def run_repair():
    return Rig().repair()
'''


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round((len(ordered) - 1) * fraction)))
    return round(ordered[index], 4)


__all__ = ["PROMPT_CONTEXT_BENCHMARK_ID", "qualify_prompt_context_resolution"]
