"""Deterministic execution and planning for build-pipeline products."""

from __future__ import annotations

from copy import deepcopy
import fnmatch
from typing import Any, Mapping


def execute_pipeline_product(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); resolved = str(type_id).casefold()
    handlers = {"tc.platform_profile": _profile, "tc.device_profile": _profile, "tc.quality_profile": _profile,
                "tc.asset_bundle": _bundle, "tc.asset_label": _label, "tc.cook_manifest": _cook,
                "tc.packaging_manifest": _package, "tc.patch_definition": _patch,
                "tc.localization_build_target": _localization, "tc.automated_test": _test,
                "tc.performance_budget": _budget, "tc.import_preset": _import,
                "tc.export_preset": _export, "tc.validation_rule_set": _validation,
                "tc.plugin_manifest": _plugin}
    handler = handlers.get(resolved)
    if handler is None: raise ValueError(f"No pipeline runtime is registered for {type_id}.")
    return {"schema": "tech_connector.pipeline_product_execution.v1", "type_id": resolved,
            "status": "succeeded", "runtime_state": runtime, **handler(values, runtime)}


def _profile(values, runtime):
    inherited = deepcopy(dict(runtime.get("inherited") or {})); inherited.update(deepcopy(dict(values.get("overrides") or {})))
    return {"resolved_settings": inherited, "platform": values.get("platform"), "device_class": values.get("device_class"), "quality_level": values.get("quality_level"), "features": deepcopy(dict(values.get("features") or {})), "rendering": deepcopy(dict(values.get("rendering") or {})), "simulation": deepcopy(dict(values.get("simulation") or {})), "streaming": deepcopy(dict(values.get("streaming") or {}))}


def _bundle(values, runtime):
    roots = list(map(str, values.get("root_asset_ids") or ())); closure = list(map(str, runtime.get("dependency_closure") or roots)); return {"asset_ids": list(dict.fromkeys(closure)), "delivery": str(values.get("delivery") or "install"), "priority": int(values.get("priority") or 0), "compression": str(values.get("compression") or "default")}


def _label(values, runtime):
    explicit = list(map(str, values.get("asset_ids") or ())); matches = list(map(str, runtime.get("query_matches") or ())); return {"label": str(values.get("label") or ""), "asset_ids": list(dict.fromkeys(explicit + matches)), "query": str(values.get("query") or "")}


def _cook(values, runtime):
    roots = list(map(str, values.get("root_asset_ids") or ())); closure = list(map(str, runtime.get("dependency_closure") or roots)); return {"cook_order": list(dict.fromkeys(closure)), "incremental": bool(values.get("incremental")), "platform_profile_asset_id": str(values.get("platform_profile_asset_id") or ""), "quality_profile_asset_id": str(values.get("quality_profile_asset_id") or "")}


def _package(values, runtime):
    bundles = [str(row.get("asset_id") or row) if isinstance(row, Mapping) else str(row) for row in values.get("bundles") or ()]; return {"cook_manifest_asset_id": str(values.get("cook_manifest_asset_id") or ""), "bundle_order": bundles, "output_directory": str(values.get("output_directory") or "Build"), "signing_required": bool(dict(values.get("signing") or {}).get("required", False))}


def _patch(values, runtime):
    changed = list(map(str, values.get("asset_ids") or ())); closure = list(map(str, runtime.get("dependency_closure") or changed)); return {"base_version": str(values.get("base_version") or ""), "target_version": str(values.get("target_version") or ""), "asset_ids": list(dict.fromkeys(closure)), "base_manifest_asset_id": str(values.get("base_manifest_asset_id") or "")}


def _localization(values, runtime):
    available = set(map(str, runtime.get("available_cultures") or values.get("cultures") or ())); cultures = list(map(str, values.get("cultures") or ())); fallback = str(values.get("fallback_culture") or "en-US"); return {"cultures": [{"culture": c, "available": c in available, "fallback": fallback if c not in available else ""} for c in cultures], "source_asset_ids": list(map(str, values.get("source_asset_ids") or ()))}


def _test(values, runtime):
    outcomes = list(runtime.get("step_outcomes") or ()); steps = [deepcopy(dict(row)) for row in values.get("steps") or () if isinstance(row, Mapping)]; results = [{"index": i, "action": row.get("action"), "passed": bool(outcomes[i]) if i < len(outcomes) else True} for i, row in enumerate(steps)]; return {"test_kind": str(values.get("test_kind") or "functional"), "steps": results, "passed": all(row["passed"] for row in results), "assertion_count": len(values.get("assertions") or ())}


def _budget(values, runtime):
    budgets = {str(k): float(v) for k, v in dict(values.get("budgets") or {}).items()}; measurements = {str(k): float(v) for k, v in dict(runtime.get("measurements") or {}).items()}; rows = {key: {"budget": limit, "measured": measurements.get(key), "passed": measurements.get(key, 0.0) <= limit} for key, limit in budgets.items()}; return {"budgets": rows, "passed": all(row["passed"] for row in rows.values()), "warning_ratio": float(values.get("warning_ratio") or 0.9)}


def _import(values, runtime):
    path = str(runtime.get("source_path") or ""); patterns = list(map(str, values.get("source_patterns") or ("*",))); return {"matched": any(fnmatch.fnmatch(path, pattern) for pattern in patterns), "asset_type": str(values.get("asset_type") or ""), "settings": deepcopy(dict(values.get("settings") or {}))}


def _export(values, runtime):
    type_id = str(runtime.get("asset_type") or ""); supported = list(map(str, values.get("asset_types") or ())); return {"target": str(values.get("target") or ""), "supported": not supported or type_id in supported, "settings": deepcopy(dict(values.get("settings") or {}))}


def _validation(values, runtime):
    subject = dict(runtime.get("subject") or {}); rows = []
    for rule in values.get("rules") or ():
        if not isinstance(rule, Mapping): continue
        check = str(rule.get("check") or ""); passed = bool(subject.get(check)) if check else True; rows.append({"id": str(rule.get("id") or check), "severity": str(rule.get("severity") or "error"), "passed": passed})
    return {"results": rows, "passed": not any(not row["passed"] and row["severity"] == "error" for row in rows), "auto_fix": bool(values.get("auto_fix"))}


def _plugin(values, runtime):
    modules = [deepcopy(dict(row)) for row in values.get("modules") or () if isinstance(row, Mapping)]; available = set(map(str, runtime.get("available_dependencies") or ())); dependencies = [deepcopy(dict(row)) if isinstance(row, Mapping) else {"plugin_id": str(row)} for row in values.get("dependencies") or ()]; missing = [str(row.get("plugin_id") or row.get("id") or "") for row in dependencies if str(row.get("plugin_id") or row.get("id") or "") not in available]
    return {"plugin_id": str(values.get("plugin_id") or ""), "version": str(values.get("version") or ""), "modules": modules, "missing_dependencies": missing, "loadable": bool(modules) and not missing, "entry_points": deepcopy(dict(values.get("entry_points") or {}))}


__all__ = ["execute_pipeline_product"]
