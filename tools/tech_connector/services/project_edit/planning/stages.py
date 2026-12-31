"""Select a model per planning stage and validate the planned output."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPlan, ProjectEditPromptStage


def project_edit_plan_fingerprint(plan: ProjectEditPlan) -> str:
    """Fingerprint the grounded target so an approved plan cannot resume stale code."""

    discovery = dict(plan.discovery or {})
    best_target = dict(discovery.get("best_target") or {})
    path = Path(str(best_target.get("path") or plan.active_path or ""))
    digest = hashlib.sha256()
    digest.update(str(path).encode("utf-8", errors="replace"))
    index_revision = str(
        best_target.get("index_revision")
        or discovery.get("index_revision")
        or ""
    )
    if index_revision:
        digest.update(index_revision.encode("ascii", errors="replace"))
        return digest.hexdigest()
    try:
        digest.update(path.read_bytes())
    except OSError:
        digest.update(b"<missing>")
    return digest.hexdigest()


def model_for_project_edit_stage(
    stage: ProjectEditPromptStage,
    settings: dict[str, Any] | None = None,
    *,
    selected_model: str | None = None,
) -> str:
    """Return the configured model for a project-edit stage.

    Reuses the existing router model tier settings instead of defining another
    model-routing table. Context-heavy planning stages can use a smaller plan
    model while patch/code generation can reserve the coder model.
    """

    settings = dict(settings or {})
    manager_model = str(settings.get("project_edit_manager_model") or "").strip()
    if manager_model and stage.model_tier in {
        "local_plan", "local_reasoning", "local_semantic_verify",
    }:
        # Opt-in routing: planning/review can use a stronger provider while
        # code generation and focused repairs keep the selected worker model.
        return manager_model.removeprefix("ollama:")
    if selected_model:
        return str(selected_model).removeprefix("ollama:").strip()
    tier = (stage.model_tier or "").strip()
    if tier == "local_plan":
        model = settings.get("router_local_plan") or settings.get("plan_model") or settings.get("general_model")
    elif tier == "local_semantic":
        model = settings.get("semantic_intent_model") or "qwen3.5:4b"
    elif tier == "local_semantic_verify":
        model = settings.get("semantic_verifier_model") or "qwen3.5:4b"
    elif tier == "local_deep":
        model = settings.get("router_local_deep") or settings.get("model") or selected_model
    elif tier == "local_fast":
        model = settings.get("router_fast_llm_model") or settings.get("router_local_plan") or settings.get("general_model")
    elif tier == "local_code":
        from tech_connector.services.ollama_service import code_model_for_profile
        import re

        profile = str(stage.coder_preference or "small").strip().lower()
        base_code_model = settings.get("router_local_code") or settings.get("code_model")

        model = (
            settings.get(f"router_local_code_{profile}")
            or settings.get(f"code_model_{profile}")
        )
        if not model:
            default_profile_model = code_model_for_profile(profile)
            if base_code_model:
                def model_size(name: str) -> float:
                    match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)b\b", str(name or "").lower())
                    return float(match.group(1)) if match else 0.0

                if model_size(default_profile_model) > model_size(base_code_model):
                    model = base_code_model
                else:
                    model = default_profile_model
            else:
                model = default_profile_model
    else:
        model = None
    selected = str(model or selected_model or settings.get("model") or "qwen3.5:4b")
    # Preserve the configured tier for telemetry, approval fingerprints, and
    # deterministic tests. The Ollama transport resolves installed aliases at
    # call time; doing it here silently changed the user's routing policy.
    return selected.removeprefix("ollama:").strip()


def _compact_indexed_import_context(imports: list[dict[str, Any]], *, max_chars: int = 900) -> str:
    """Render useful import evidence already captured by the project index."""

    lines: list[str] = []
    for item in imports:
        raw = str(item.get("import_name") or "").strip()
        if not raw:
            module = str(item.get("module") or "").strip()
            name = str(item.get("name") or "").strip()
            alias = str(item.get("alias") or "").strip()
            if module and name:
                raw = f"from {'.' * int(item.get('level') or 0)}{module} import {name}"
            elif module:
                raw = f"import {module}"
            if alias:
                raw += f" as {alias}"
        if raw in lines:
            continue
        if lines and len("\n".join(lines + [raw])) > max_chars:
            lines.append("# Additional existing imports omitted from this compact context.")
            break
        lines.append(raw)
    return "\n".join(lines)


def _project_edit_requires_patch(prompt: str) -> bool:
    lower = (prompt or "").lower()
    if re.search(r"\b(do not edit|do not change|do not make changes|don't edit|no edits|without editing|explain how|plan only)\b", lower):
        return False
    if re.search(r"\b(what functions|which functions|where is|where are|list|show|explain|summarize|inspect|identify|determine|report what you find)\b", lower) and not re.search(
        r"\b(then|after that|and add|and create|implement|patch|modify|change|update|fix|wire|connect|build it|make it)\b",
        lower,
    ):
        return False
    return bool(
        re.search(
            r"\b(add|create|write|generate|implement|insert|improve|refactor|fix|update|patch|wire|connect|repair|make|build)\b",
            lower,
        )
    )


def validate_project_edit_plan_output(plan: ProjectEditPlan, output: str) -> list[str]:
    """Return evidence failures that make a model-authored plan unsafe to hand off."""

    text = str(output or "").strip()
    if len(text) < 120:
        return ["Planning output was empty or too short to establish a grounded handoff."]

    errors: list[str] = []
    lowered = text.lower()
    patch_markers = ("<modify_file", "<create_file", "<<<< original", "```")
    if any(marker in lowered for marker in patch_markers) or re.search(
        r"(?m)^\s*(?:async\s+def|def|class)\s+[A-Za-z_]\w*", text
    ):
        errors.append("Planning output contained implementation code instead of a target plan.")

    discovery = dict(plan.discovery or {})
    candidates: list[dict[str, Any]] = []
    best_target = discovery.get("best_target")
    if isinstance(best_target, dict) and best_target:
        candidates.append(best_target)
    for key in ("candidates", "targets"):
        candidates.extend(item for item in discovery.get(key) or [] if isinstance(item, dict))

    known_paths: list[str] = []
    for item in candidates:
        path = str(item.get("path") or "").strip()
        if path and path.lower() not in {known.lower() for known in known_paths}:
            known_paths.append(path)
    if plan.active_path and plan.active_path.lower() not in {path.lower() for path in known_paths}:
        known_paths.append(plan.active_path)
    expanded_paths = list(known_paths)
    for path_text in known_paths:
        path = Path(path_text)
        if not path.is_file():
            continue
        split_prefixes = {path.stem, path.stem.removesuffix("_service")}
        expanded_paths.extend(
            str(candidate)
            for prefix in split_prefixes
            for candidate in sorted(path.parent.glob(f"{prefix}_part_*.py"))
        )
    known_paths = list(dict.fromkeys(expanded_paths))

    if known_paths and not any(
        path.lower() in lowered or Path(path).name.lower() in lowered
        for path in known_paths
    ):
        errors.append("Planning output did not identify any evidence-backed target file.")
    known_symbols: list[str] = []
    known_symbol_keys: set[str] = set()
    for item in candidates:
        for symbol in item.get("symbols") or []:
            name = str(symbol.get("name") if isinstance(symbol, dict) else symbol).strip()
            if name and name.lower() not in known_symbol_keys:
                known_symbols.append(name)
                known_symbol_keys.add(name.lower())
    if known_paths:
        try:
            from tech_connector.services.file_index_service import file_index_service

            for path in known_paths:
                snapshot = file_index_service.get_file_snapshot(path, symbol_limit=500)
                if snapshot is None or not list(snapshot.get("symbols") or []):
                    snapshot = file_index_service.get_bounded_python_snapshot(
                        path,
                        project_roots=list(discovery.get("project_roots") or []),
                        symbol_limit=500,
                    )
                for symbol in (snapshot or {}).get("symbols") or []:
                    name = str(symbol.get("qualname") or symbol.get("name") or "").strip()
                    bare_name = name.rsplit(".", 1)[-1]
                    for candidate_name in (name, bare_name):
                        if candidate_name and candidate_name.lower() not in known_symbol_keys:
                            known_symbols.append(candidate_name)
                            known_symbol_keys.add(candidate_name.lower())
        except Exception:
            pass
    if known_symbols and not any(
        re.search(rf"\b{re.escape(name.lower())}\b", lowered)
        for name in known_symbols
    ):
        errors.append("Planning output did not name any indexed existing symbol to inspect or reuse.")
    if _project_edit_requires_patch(plan.prompt) and any(
        phrase in lowered for phrase in ("search-only", "search only", "analysis-only", "analysis only")
    ):
        errors.append("Planning output selected a non-mutation stage for an implementation request.")
    if not any(term in lowered for term in ("reuse", "existing", "helper", "function", "class", "service")):
        errors.append("Planning output did not identify existing project behavior to reuse or inspect.")
    if not any(term in lowered for term in ("test", "verify", "validation", "compile", "import")):
        errors.append("Planning output omitted concrete implementation verification gates.")
    if "plan self-check" not in lowered:
        errors.append("Planning output omitted its evidence and scope self-check.")
    mentioned_python_files = {
        match.lower()
        for match in re.findall(r"[A-Za-z0-9_./\\-]+\.py", text, flags=re.IGNORECASE)
    }
    if "no other files" in lowered and len(mentioned_python_files) > 1:
        errors.append("Planning output contradicted its own multi-file change scope.")
    return errors
