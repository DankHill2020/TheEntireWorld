"""Discover project context and select evidence for the active file and symbols."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.source.symbols import _dotted_name
from tech_connector.models.constants import TOOLS_ROOT


def _generated_artifact_project_discovery(
    prompt: str,
    *,
    active_path: str | None,
) -> dict[str, Any]:
    """Return project-scope evidence for a new artifact without inventing an owner file."""

    candidate_root = Path(str(active_path or Path.cwd())).resolve()
    if candidate_root.suffix or (candidate_root.exists() and candidate_root.is_file()):
        candidate_root = candidate_root.parent
    target = {
        "path": str(candidate_root),
        "score": 1000,
        "symbols": [],
        "chunks": [],
        "candidate_source": "generated_artifact_scope",
        "purpose": "Project scope for a new disposable generated artifact.",
    }
    return {
        "question": prompt,
        "terms": re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", prompt or "")[:20],
        "scope": "project",
        "project_roots": [str(candidate_root)],
        "active_path": "",
        "best_target": target,
        "candidates": [target],
        "confidence": "high",
        "evidence_mode": "generated_artifact_scope",
    }


def _project_edit_needs_deep_intelligence(prompt: str, discovery: dict[str, Any]) -> bool:
    confidence = str(discovery.get("confidence") or "none")
    if confidence not in {"high", "medium"}:
        return True
    return bool(re.search(
        r"\b(entire tool|whole tool|new tool|fresh tool|from scratch|large restructure|major refactor|"
        r"architecture rewrite|cross[- ]module|multi[- ]file|across .* files|new application|new app)\b",
        str(prompt or "").lower(),
    ))


def _lightweight_project_edit_intelligence_packet(
    prompt: str,
    discovery: dict[str, Any],
) -> dict[str, Any]:
    best = dict(discovery.get("best_target") or {})
    confidence = str(discovery.get("confidence") or "unknown")
    return {
        "objective": prompt or "",
        "active_path": discovery.get("active_path") or best.get("path") or "",
        "mode": "reuse_target_discovery",
        "scope": discovery.get("scope") or "project",
        "terms": list(discovery.get("terms") or [])[:12],
        "repo_map": {},
        "symbols": list(best.get("symbols") or [])[:12],
        "usages": {},
        "project_context": "",
        "sufficiency": {
            "answerable": confidence in {"high", "medium"},
            "confidence": 0.9 if confidence == "high" else 0.7 if confidence == "medium" else 0.4,
            "reasons": ["Reusing canonical target-discovery evidence."],
            "recommended_next_stage": "implementation_plan",
        },
        "validation_plan": [
            {"command": "ast.parse + compile", "reason": "Validate changed Python in memory."},
            {"command": "focused unittest", "reason": "Verify requested behavior before completion."},
        ],
        "deterministic_answer": "",
        "can_answer_without_model": False,
    }


def _build_project_edit_intelligence_packet(
    prompt: str,
    *,
    active_path: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    try:
        from tech_connector.services.code_intelligence_service import build_code_intelligence_packet

        return build_code_intelligence_packet(
            prompt,
            active_path=active_path,
            limit=max(8, min(int(limit or 8) * 3, 30)),
            include_repo_map=True,
        )
    except Exception as exc:
        return {
            "objective": prompt or "",
            "active_path": active_path or "",
            "mode": "unknown",
            "scope": "project",
            "terms": [],
            "repo_map": {},
            "symbols": [],
            "usages": {},
            "project_context": "",
            "sufficiency": {
                "answerable": False,
                "confidence": 0.0,
                "reasons": ["code_intelligence_failed"],
                "missing_requirements": [str(exc)],
            },
            "validation_plan": [],
            "deterministic_answer": "",
            "can_answer_without_model": False,
        }


def _render_project_edit_intelligence_packet(packet: dict[str, Any]) -> str:
    try:
        from tech_connector.services.code_intelligence_service import render_code_intelligence_packet

        return render_code_intelligence_packet(packet, max_context_chars=4500)
    except Exception:
        return ""


def _fallback_project_edit_discovery(
    prompt: str,
    *,
    active_path: str | None = None,
    error: Exception | None = None,
) -> dict[str, Any]:
    """Build minimal target evidence when the project index is unavailable."""

    target = {
        "path": active_path or "",
        "score": 1 if active_path else 0,
        "symbols": [],
        "chunks": [],
    }
    return {
        "question": prompt,
        "terms": re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", prompt or "")[:12],
        "scope": "project",
        "project_roots": [],
        "best_target": target if active_path else {},
        "targets": [target] if active_path else [],
        "confidence": "low" if active_path else "none",
        "warnings": [
            "Project index target discovery was unavailable; using active file fallback.",
            str(error or ""),
        ],
    }


def build_code_agent_adaptive_plan(
    prompt: str,
    *,
    discovery: dict[str, Any] | None = None,
    active_path: str | None = None,
    intelligence_packet: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic, adaptive code-agent plan for an objective."""

    discovery = dict(discovery or {})
    intelligence_packet = dict(intelligence_packet or {})
    confidence = str(discovery.get("confidence") or "unknown")
    best_target = dict(discovery.get("best_target") or {})
    target_path = str(best_target.get("path") or active_path or "")
    requires_confirmation = confidence not in {"high", "medium"}
    target_available = bool(target_path)
    decision = {
        "route": "project_edit",
        "provider": "project_index",
        "confidence": 0.9 if confidence == "high" else 0.7 if confidence == "medium" else 0.45,
        "intent_category": "code_edit",
        "mutation_scope": "code_change",
        "risk_level": "medium" if confidence in {"high", "medium"} else "high",
        "requires_plan": True,
        "requires_confirmation": requires_confirmation,
        "can_execute_directly": target_available and not requires_confirmation,
        "context_resolvers": [
            "code_intelligence_packet",
            "repo_map",
            "symbol_lookup",
            "references_usages",
            "active_file_context",
            "validation_planner",
        ],
        "deterministic_steps": [
            "build_code_intelligence_packet",
            "build_repo_map",
            "search_symbols_docstrings_and_signatures",
            "search_references_usages_imports_and_calls",
            "discover_edit_targets",
            "format_edit_target_context",
            "parse_multi_file_changes",
            "replace_content_resilient",
            "save_change_session",
            "plan_validation_for_paths",
            "py_compile_or_targeted_tests",
        ],
        "capability_gaps": [] if target_available else ["verified edit target"],
    }
    if target_available and confidence == "high":
        gap_plan = {"framework": "goal_gap_plan_v1", "missing_links": []}
        reasoning = {
            "framework": "multi_stage_reasoning_v1",
            "stages": [
                {
                    "title": "Implement approved scope",
                    "responsibility": "Generate only evidence-backed bounded changes.",
                    "verification_gate": ["requested behavior represented", "no unsupported API"],
                },
                {
                    "title": "Validate candidate",
                    "responsibility": "Compose deterministically and run syntax, import, and test gates.",
                    "verification_gate": ["parse and compile", "imports resolve", "focused tests included"],
                },
            ],
        }
    else:
        try:
            from tech_connector.services.reasoning.goal_gap_planning_service import build_goal_gap_plan
            from tech_connector.services.reasoning.multi_stage_reasoning_service import build_reasoning_pipeline

            gap_plan = build_goal_gap_plan(prompt, decision)
            reasoning = build_reasoning_pipeline(prompt, decision)
        except Exception:
            gap_plan = {}
            reasoning = {}

    return {
        "framework": "adaptive_code_agent_v1",
        "objective": (prompt or "").strip() or "Complete requested code objective",
        "target_confidence": confidence,
        "best_target": target_path,
        "requires_confirmation": requires_confirmation,
        "deterministic_steps": list(decision.get("deterministic_steps") or []),
        "code_intelligence": {
            "mode": intelligence_packet.get("mode"),
            "scope": intelligence_packet.get("scope"),
            "can_answer_without_model": intelligence_packet.get("can_answer_without_model"),
            "terms": list(intelligence_packet.get("terms") or [])[:12],
            "validation_plan": list(intelligence_packet.get("validation_plan") or [])[:8],
        },
        "reasoning_pipeline": reasoning,
        "capability_gap_plan": gap_plan,
        "success_contract": [
            "Produce a successful output for the user objective, not just a detached snippet.",
            "Run deterministic code intelligence before model synthesis: repo map, symbol lookup, references, usages, tests, structured patching, and validation.",
            "Reuse existing project functions, classes, services, and helpers when indexed evidence shows they fit.",
            "Decompose vague or multi-step objectives into inspect, plan, edit, validate, repair, and report stages.",
            "If a direct edit is unsafe, ask for the smallest missing decision and provide the best evidenced default.",
            "For every changed file, provide XML patch tags that can be previewed and applied by the diff system.",
            "After edits, define concrete validation and fallback or rollback steps.",
            "If validation fails, diagnose and repair only from evidence; otherwise report partial completion clearly.",
            "New public callables use clear domain names, explicit interfaces, and substantive docstrings with a behavioral summary, one :param name: field per public parameter, and :return: when a value is returned.",
            "Every changed Python file must parse and compile, and every newly introduced import must resolve or be identified as a host-provided runtime dependency.",
            "Behavior changes include focused automated tests; DCC or UI runtime checks supplement rather than replace static tests.",
        ],
        "completion_loop": [
            "implement_work_supported_by_current_evidence",
            "identify_remaining_behavior_context_or_capability_gaps",
            "resolve_gaps_from_project_patterns_and_authoritative_apis",
            "bridge_each_gap_with_real_importable_code",
            "run_syntax_import_behavior_and_runtime_validation",
            "repeat_from_remaining_failures_until_complete_or_explicitly_blocked",
        ],
        "required_outputs": [
            "project facts used",
            "target decision with confidence",
            "implementation stages",
            "reused functions/classes/helpers",
            "exact patch tags or an explicit blocker",
            "validation commands/results",
            "rollback or recovery path",
            "final outcome status",
        ],
        "fallback_policy": [
            "Do not fabricate missing APIs or paths.",
            "If the target is ambiguous, return a clarification request plus the likely target and why.",
            "If no internal function fits, identify the gap and suggest creating a reusable helper in an appropriate project folder.",
            "If an edit cannot be safely completed, stop before mutation and report what evidence is missing.",
        ],
    }


def render_code_agent_expert_context(experts: list[dict[str, Any]] | None) -> str:
    """Render a compact advisory packet for code-generation prompts."""

    experts = list(experts or [])
    if not experts:
        return ""
    lines = [
        "Code/domain expert advisory context:",
        "Experts advise only; existing deterministic services still own execution.",
    ]
    for expert in experts[:5]:
        lines.append(
            f"- {expert.get('label') or expert.get('domain')} "
            f"[{expert.get('domain')}; mode={expert.get('mode')}; confidence={expert.get('confidence')}]"
        )
        responsibilities = list(expert.get("responsibilities") or [])[:2]
        required_context = list(expert.get("required_context") or [])[:3]
        validation = list(expert.get("validation_steps") or [])[:3]
        brief = list(expert.get("expert_brief") or [])[:2]
        if responsibilities:
            lines.append("  responsibilities: " + " | ".join(str(item) for item in responsibilities))
        if required_context:
            lines.append("  required context: " + ", ".join(str(item) for item in required_context))
        if validation:
            lines.append("  validation: " + " | ".join(str(item) for item in validation))
        if brief:
            lines.append("  senior brief: " + " | ".join(str(item) for item in brief))
    return "\n".join(lines)


def render_code_agent_adaptive_plan(plan: dict[str, Any] | None) -> str:
    """Render adaptive code-agent rules for the coding-model prompt."""

    if not plan:
        return ""
    lines = [
        "Adaptive code agent execution plan:",
        f"- Framework: {plan.get('framework', '')}",
        f"- Objective: {plan.get('objective', '')}",
        f"- Best target: {plan.get('best_target') or '(none)'}",
        f"- Target confidence: {plan.get('target_confidence', '')}",
        f"- Requires confirmation before mutation: {bool(plan.get('requires_confirmation'))}",
        "",
        "Success contract:",
    ]
    lines.extend(f"- {item}" for item in list(plan.get("success_contract") or []))
    completion_loop = list(plan.get("completion_loop") or [])
    if completion_loop:
        lines.append("")
        lines.append("Repeat-until-done implementation loop:")
        lines.extend(f"- {item}" for item in completion_loop)
    deterministic_steps = list(plan.get("deterministic_steps") or [])
    if deterministic_steps:
        lines.append("")
        lines.append("Deterministic IDE-agent steps before model synthesis:")
        lines.extend(f"- {item}" for item in deterministic_steps)
    lines.append("")
    lines.append("Required output sections:")
    lines.extend(f"- {item}" for item in list(plan.get("required_outputs") or []))
    lines.append("")
    lines.append("Fallback policy:")
    lines.extend(f"- {item}" for item in list(plan.get("fallback_policy") or []))
    reasoning = dict(plan.get("reasoning_pipeline") or {})
    stages = list(reasoning.get("stages") or [])
    if stages:
        lines.append("")
        lines.append("Adaptive stages to follow:")
        for stage in stages[:8]:
            gates = "; ".join(stage.get("verification_gate") or [])
            lines.append(f"- {stage.get('title')}: {stage.get('responsibility')}")
            if gates:
                lines.append(f"  Gate: {gates}")
    gap = dict(plan.get("capability_gap_plan") or {})
    missing = list(gap.get("missing_links") or [])
    if missing:
        lines.append("")
        lines.append("Capability gaps to resolve before claiming success:")
        for item in missing[:5]:
            if isinstance(item, dict):
                lines.append(f"- {item.get('label') or item.get('to') or item}")
            else:
                lines.append(f"- {item}")
    return "\n".join(lines)


def _path_is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _build_explicit_active_edit_discovery(
    prompt: str,
    *,
    active_path: str | None,
    limit: int,
) -> dict[str, Any] | None:
    """Resolve an explicitly named active Python file from indexed facts only."""

    path = Path(str(active_path or ""))
    if path.suffix.lower() != ".py":
        return None
    lowered = str(prompt or "").lower().replace("\\", "/")
    explicit_file = path.name.lower() in lowered or str(path).lower().replace("\\", "/") in lowered
    active_reference = bool(re.search(r"\b(this|current|active)\s+file\b", lowered))
    if not (explicit_file or active_reference):
        return None

    from tech_connector.services.file_index_service import file_index_service

    snapshot = file_index_service.get_file_snapshot(
        str(path),
        symbol_limit=max(24, int(limit or 8) * 4),
    )
    if snapshot is None:
        return None
    terms = {
        term.lower()
        for term in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", prompt or "")
        if term.lower() not in {"add", "and", "file", "function", "method", "only", "the", "this", "with"}
    }
    roots = [str(snapshot.get("root") or "").strip()]
    roots = [root for root in roots if root]
    project_root = Path(roots[0]).resolve() if roots else path.parent.resolve()

    def candidate_from_snapshot(indexed_snapshot: dict[str, Any], score: int) -> dict[str, Any]:
        indexed_path = str(indexed_snapshot.get("path") or "")
        symbols: list[dict[str, Any]] = []
        for indexed_symbol in indexed_snapshot.get("symbols") or []:
            symbol = dict(indexed_symbol)
            qualname = str(symbol.get("qualname") or symbol.get("name") or "")
            source = str(symbol.get("source") or "")
            relevance = sum(12 for term in terms if term in qualname.lower())
            relevance += sum(min(source.lower().count(term), 3) for term in terms)
            symbol.update({"path": indexed_path, "relevance": relevance})
            symbols.append(symbol)
        symbols.sort(key=lambda item: (-int(item.get("relevance") or 0), int(item.get("start_line") or 1)))
        return {
            "path": indexed_path,
            "score": score,
            "symbols": symbols[: max(8, int(limit or 8) * 2)],
            "chunks": [],
            "index_revision": str(indexed_snapshot.get("sha1") or ""),
        }

    candidate = candidate_from_snapshot(snapshot, 100)
    candidates = [candidate]
    named_files = list(dict.fromkeys(
        match.group(0).lower()
        for match in re.finditer(r"(?<![\w.-])[\w.-]+\.py\b", lowered)
    ))
    for filename in named_files:
        if filename == path.name.lower():
            continue
        matches = [
            Path(candidate_path)
            for candidate_path in file_index_service.find_indexed_paths_by_name(filename)
            if _path_is_within(Path(candidate_path), project_root)
            and not any(part.startswith(".") for part in Path(candidate_path).relative_to(project_root).parts)
        ]
        if len(matches) != 1:
            continue
        sibling_snapshot = file_index_service.get_file_snapshot(
            str(matches[0]),
            symbol_limit=max(24, int(limit or 8) * 4),
        )
        if sibling_snapshot is not None:
            candidates.append(candidate_from_snapshot(sibling_snapshot, 95 - len(candidates)))
    return {
        "question": prompt,
        "terms": sorted(terms)[:20],
        "scope": "active_file",
        "project_roots": roots,
        "active_path": candidate["path"],
        "best_target": candidate,
        "candidates": candidates,
        "confidence": "high",
        "evidence_mode": "explicit_index_snapshot",
        "index_revision": str(snapshot.get("sha1") or ""),
    }


def _python_symbol_source_entries(path: Path) -> list[tuple[str, str]]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, UnicodeError):
        return []
    entries: list[tuple[str, str]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            entries.append((node.name, ast.get_source_segment(source, node) or ""))
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    entries.append((f"{node.name}.{child.name}", ast.get_source_segment(source, child) or ""))
    return [(name, segment) for name, segment in entries if segment.strip()]


def _indexed_symbol_source_entries(snapshot: dict[str, Any]) -> list[tuple[str, str]]:
    """Return callable boundaries already captured by the project index."""

    entries: list[tuple[str, str]] = []
    for item in snapshot.get("symbols") or []:
        kind = str(item.get("kind") or "").lower()
        if kind not in {"function", "async_function", "method", "async_method"}:
            continue
        name = str(item.get("qualname") or item.get("name") or "").strip()
        source = str(item.get("source") or "").strip()
        if name and source:
            entries.append((name, source))
    return entries


def _federated_symbol_evidence_context(
    text: str,
    *,
    project_root: str,
    generated_files: list[tuple[str, str, str]] | None = None,
) -> str:
    """Render existing project/package/host evidence for a coding worker."""

    try:
        from tech_connector.services.symbol_evidence_service import (
            build_symbol_evidence_packet,
            render_symbol_evidence_packet,
        )

        packet = build_symbol_evidence_packet(
            text,
            project_root=project_root,
            generated_overlay=generated_files or [],
            allow_official_research=bool(
                re.search(
                    r"Capability gap:|lack .*official API evidence|"
                    r"unresolved_host_api",
                    text,
                    flags=re.IGNORECASE,
                )
            ),
        )
        rendered = render_symbol_evidence_packet(packet)
    except Exception as exc:
        return (
            "\n\nSYMBOL EVIDENCE PROVIDER UNAVAILABLE:\n"
            f"- {exc}\n"
            "- Do not invent unresolved imports or APIs. Preserve the evidence gap "
            "for an indexed, host, or official lookup."
        )
    return "\n\n" + rendered if rendered else ""


def _verified_external_boundary_targets(
    generated_files: list[tuple[str, str, str]],
    project_root: str,
) -> list[str]:
    """Return real imported production call targets suitable for mocking."""

    root = Path(project_root).resolve()
    boundaries: list[str] = []
    for path, _original, source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        try:
            relative = Path(path).resolve().relative_to(root).with_suffix("")
            module_parts = list(relative.parts)
            if module_parts and module_parts[-1] == "__init__":
                module_parts.pop()
            module_name = ".".join(module_parts)
            tree = ast.parse(source, filename=path)
        except (SyntaxError, ValueError):
            continue
        imported_modules = {
            alias.asname or alias.name.split(".")[0]: alias.name
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            for member in class_node.body:
                if (
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and re.search(
                        r"(?:^|_)(?:execute|request|send|connect|spawn|launch|"
                        r"open|read|write|load|save)(?:_|$)",
                        member.name,
                        flags=re.IGNORECASE,
                    )
                ):
                    boundaries.append(
                        f"{module_name}.{class_node.name}.{member.name}"
                    )
        for call in [
            node for node in ast.walk(tree) if isinstance(node, ast.Call)
        ]:
            chain = _dotted_name(call.func)
            chain_parts = chain.split(".")
            if (
                len(chain_parts) >= 2
                and chain_parts[0] in imported_modules
                and re.search(
                    r"(?:create_subprocess(?:_shell|_exec)?|popen|urlopen|"
                    r"request|send|connect|execute|spawn|launch|system|run)$",
                    chain_parts[-1],
                    flags=re.IGNORECASE,
                )
            ):
                boundaries.append(f"{module_name}.{chain}")
    return list(dict.fromkeys(boundaries))


def _indexed_requested_base_owner_records(
    prompt: str,
    project_root: str,
) -> list[dict[str, Any]]:
    """Resolve explicitly requested base classes as structured indexed evidence."""

    base_names = list(dict.fromkeys(
        re.findall(
            r"\binherit(?:ing)?\s+from\s+([A-Z][A-Za-z0-9_]*)",
            str(prompt or ""),
            flags=re.IGNORECASE,
        )
    ))
    if not base_names:
        return []
    try:
        from tech_connector.knowledge.search import search_index_classes
    except Exception:
        return []

    roots = list(dict.fromkeys([
        Path(project_root).resolve(),
        Path(TOOLS_ROOT).resolve(),
    ]))
    evidence: list[dict[str, Any]] = []
    for base_name in base_names:
        try:
            rows = search_index_classes(
                terms=[base_name],
                active_path=str(roots[0]),
                project_roots=[str(root) for root in roots],
                project_root=str(Path(TOOLS_ROOT).resolve()),
                limit=20,
            )
        except Exception:
            continue
        candidates: list[
            tuple[int, Path, dict[str, Any], Path]
        ] = []
        for row in rows:
            if str(row.get("name") or "") != base_name:
                continue
            path = Path(str(row.get("path") or ""))
            owning_root = next(
                (
                    candidate_root
                    for candidate_root in roots
                    if path.resolve().is_relative_to(candidate_root)
                ),
                None,
            )
            if owning_root is None:
                continue
            relative = path.resolve().relative_to(owning_root)
            lowered_parts = {part.lower() for part in relative.parts}
            if any(part.startswith(".") for part in relative.parts):
                continue
            if "tests" in lowered_parts or path.name.startswith("test_"):
                continue
            score = 100
            if "custom" in path.stem.lower() or "widget" in path.stem.lower():
                score += 20
            candidates.append((score, path.resolve(), row, owning_root))
        if not candidates:
            continue
        _score, owner_path, row, owning_root = sorted(
            candidates,
            key=lambda item: (-item[0], len(item[1].parts), str(item[1])),
        )[0]
        module = ".".join(
            owner_path.relative_to(owning_root).with_suffix("").parts
        )
        evidence.append({
            "name": f"{module}.{base_name}",
            "signature": str(row.get("signature") or base_name),
            "source_excerpt": str(row.get("source") or "")[:4000],
            "path": str(owner_path),
            "provider": "persistent_symbol_index",
            "provenance": f"knowledge_index:{owner_path}",
            "strength": "exact_indexed_definition",
            "supports": [base_name, "base class", "constructor"],
            "query_links": [base_name],
            "kind": "class",
            "access_kind": "inheritance",
            "decorators": list(row.get("decorators") or []),
            "usage_role": "inheritance",
            "owner_qualname": module,
            "owner_member": False,
            "selected_for_generation": False,
            "dependency_for_selected": True,
            "capability_relationships": {},
            "intent_indexes": [],
            "requirement_ids": [],
            "evidence_rank": 3,
            "import_statement": f"from {module} import {base_name}",
        })
    return evidence


def _indexed_requested_base_owner_context(prompt: str, project_root: str) -> str:
    """Render explicitly requested indexed base-class ownership evidence."""

    records = _indexed_requested_base_owner_records(prompt, project_root)
    if not records:
        return ""
    rendered: list[str] = []
    for record in records:
        base_name = str(record.get("name") or "").rsplit(".", 1)[-1]
        module = str(record.get("name") or "").rsplit(".", 1)[0]
        rendered.append(
            f"- `{base_name}` is owned by `{module}`; import it exactly with "
            f"`{record.get('import_statement')}`. Indexed signature: "
            f"`{record.get('signature') or base_name}`. Never redefine this base locally."
            + (
                "\n  Indexed owner source excerpt:\n```python\n"
                + str(record.get("source_excerpt") or "")
                + "\n```"
                if str(record.get("source_excerpt") or "").strip()
                else ""
            )
        )
    return "\n\nVERIFIED INDEXED BASE-CLASS OWNERS:\n" + "\n".join(rendered)
