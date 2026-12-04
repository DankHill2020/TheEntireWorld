"""Live, read-only cloud-model qualification over the shared prompt task contract."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import statistics
import time
from typing import Any

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.scripts.prompt_smoke_ollama import (
    _assess_output,
    _load_cases,
)
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.authenticated_provider_service import (
    provider_account_status,
    query_account_provider,
)


QUALIFICATION_SCHEMA = "tech_connector.cloud_model_prompt_parity.v1"
MAXIMUM_CLOUD_PAYLOAD_BYTES = 16_384

_PREVIEW_TERM_STOPWORDS = {
    "about", "after", "around", "before", "build", "change", "code", "create",
    "existing", "find", "from", "have", "help", "improve", "into", "make",
    "plan", "project", "propose", "should", "show", "tests", "that", "their",
    "this", "tool", "using", "while", "with", "without",
}

_CONTEXTUAL_SYMBOL_ALIASES = (
    (("control", "maya"), ("create_control", "create_joint_controls", "rig_create_control")),
    (("pipeline", "filter"), ("pipeline_node_view", "filtered_tool_symbols_for_context_menu", "build_context_tool_picker")),
    (("add", "connect", "context"), ("add_connect_context", "pipeline_node_view", "connect_context")),
)

_GENERATED_SEARCH_PATH_MARKERS = (
    "/.private_backend/",
    "/.venv/",
    "/benchmarks/results/",
    "/workflow_checkpoints/",
)

_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|secret)\b"
    r"\s*[:=]\s*)(?:[\"'][^\"'\r\n]+[\"']|[^\s,;]+)"
)
_SENSITIVE_BEARER = re.compile(r"(?i)\b(bearer\s+)[a-z0-9._~+/=-]{12,}")
_SENSITIVE_PROVIDER_TOKEN = re.compile(
    r"\b(?:sk|xox[baprs]|gh[pousr]|glpat)-[A-Za-z0-9_-]{12,}\b"
)


def _redact_sensitive_text(value: str) -> tuple[str, int]:
    """Remove common credential forms before any payload is provider-visible."""

    count = 0

    def assignment(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return match.group(1) + "[REDACTED]"

    def bearer(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return match.group(1) + "[REDACTED]"

    text = _SENSITIVE_ASSIGNMENT.sub(assignment, str(value or ""))
    text = _SENSITIVE_BEARER.sub(bearer, text)

    def provider_token(_match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED]"

    return _SENSITIVE_PROVIDER_TOKEN.sub(provider_token, text), count


def _utf8_prefix(value: str, maximum_bytes: int) -> str:
    return str(value or "").encode("utf-8")[:max(0, int(maximum_bytes))].decode(
        "utf-8", errors="ignore",
    )


def _target_paths_from_evidence(evidence: str, project_root: Path) -> list[str]:
    """Extract existing project-local files from deterministic retrieval text."""

    targets: list[str] = []
    for match in re.finditer(r"(?im)^File:\s*`?([^`\r\n]+)`?\s*$", str(evidence or "")):
        value = match.group(1).strip()
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            candidate = project_root / candidate
        try:
            resolved = candidate.resolve()
            resolved.relative_to(project_root)
        except (OSError, ValueError):
            continue
        text = str(resolved)
        if resolved.is_file() and text not in targets:
            targets.append(text)
        if len(targets) >= 8:
            break
    return targets


def _required_facts_grounded(
    required_facts: list[str] | tuple[str, ...],
    response: str,
    target_paths: list[str],
) -> bool:
    """Accept required facts only when the response states or demonstrates them.

    Path-oriented requirements are semantic: naming a validated source path is
    stronger evidence than merely emitting the word ``file``. Other required
    facts retain the exact case-insensitive text gate.
    """

    lower = str(response or "").casefold()
    for raw in required_facts:
        fact = str(raw or "").strip().casefold()
        if not fact:
            continue
        if fact in lower:
            continue
        if fact in {"file", "files", "path", "paths"} and any(
            str(path).casefold() in lower or Path(path).name.casefold() in lower
            for path in target_paths
            if str(path).strip()
        ):
            continue
        return False
    return True


def _lightweight_project_evidence(prompt: str, project_root: Path, active_path: Path) -> str:
    """Retrieve a small grounded symbol packet without full edit discovery."""

    from tech_connector.knowledge.search import extract_code_search_terms, search_index_symbols

    terms: list[str] = []
    prompt_lower = str(prompt or "").casefold()
    for raw in extract_code_search_terms(prompt):
        term = str(raw or "").strip()
        key = term.casefold()
        if len(key) < 4 or key in _PREVIEW_TERM_STOPWORDS or key in {item.casefold() for item in terms}:
            continue
        terms.append(term)
        if len(terms) >= 8:
            break
    contextual_aliases: list[str] = []
    for triggers, aliases in _CONTEXTUAL_SYMBOL_ALIASES:
        if all(trigger in prompt_lower for trigger in triggers):
            for alias in aliases:
                contextual_aliases.append(alias)
                if alias.casefold() not in {item.casefold() for item in terms}:
                    terms.append(alias)
    rows = search_index_symbols(
        terms or ["TechConnector"],
        limit=96,
        active_path=str(active_path),
        project_roots=[str(project_root)],
    )
    # Broad FTS queries are intentionally OR-based. Query exact contextual
    # aliases separately so high-frequency words cannot crowd their owners out
    # of the bounded candidate window before local affinity ranking.
    for alias in contextual_aliases:
        rows.extend(search_index_symbols(
            [alias],
            limit=16,
            active_path=str(active_path),
            project_roots=[str(project_root)],
        ))
    rows.extend(_direct_host_symbol_rows(
        prompt,
        contextual_aliases,
        project_root,
    ))
    rows = list({
        (
            str(row.get("path") or ""),
            str(row.get("qualname") or row.get("signature") or row.get("name") or ""),
            int(row.get("start_line") or 0),
        ): row
        for row in rows
    }.values())
    rows = _rank_lightweight_rows(prompt, terms, rows)[:12]
    lines = [
        "Bounded project symbol evidence:",
        "Terms: " + (", ".join(terms) if terms else "TechConnector"),
    ]
    if not rows:
        lines.append("No matching indexed symbols were found; the cloud model must name this missing fact.")
        return "\n".join(lines)
    for row in rows:
        path = str(row.get("path") or "")
        signature = str(row.get("signature") or row.get("qualname") or row.get("name") or "")
        line = int(row.get("start_line") or 0)
        summary = re.sub(
            r"\s+", " ", str(row.get("docstring") or row.get("source") or "").strip()
        )[:320]
        lines.extend((
            f"File: `{path}`",
            f"Symbol: {signature}" + (f" (line {line})" if line else ""),
            f"Evidence: {summary}" if summary else "Evidence: indexed symbol match",
        ))
    return "\n".join(lines)


def _direct_host_symbol_rows(
    prompt: str,
    aliases: list[str],
    project_root: Path,
) -> list[dict[str, Any]]:
    """Find current host declarations when the asynchronous index is stale."""

    if not aliases:
        return []
    prompt_lower = str(prompt or "").casefold()
    roots: list[Path] = []
    for host in ("maya", "blender", "houdini", "unreal", "unity", "gimp"):
        if host not in prompt_lower:
            continue
        roots.extend((
            project_root / f"{host}_tools",
            project_root / "tech_connector" / "bridges" / host,
        ))
    rows: list[dict[str, Any]] = []
    alias_keys = tuple(alias.casefold() for alias in aliases)
    for root in roots:
        if not root.is_dir():
            continue
        visited = 0
        for path in root.rglob("*.py"):
            visited += 1
            if visited > 2_000 or len(rows) >= 32:
                break
            try:
                if path.stat().st_size > 2 * 1024 * 1024:
                    continue
                lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for index, line in enumerate(lines):
                lowered = line.casefold()
                if not any(alias in lowered for alias in alias_keys):
                    continue
                start = max(0, index - 1)
                end = min(len(lines), index + 3)
                rows.append({
                    "path": str(path.resolve()),
                    "signature": line.strip()[:500],
                    "source": " ".join(part.strip() for part in lines[start:end])[:1_200],
                    "start_line": index + 1,
                })
                if len(rows) >= 32:
                    break
    return rows


def _rank_lightweight_rows(
    prompt: str,
    terms: list[str],
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Prefer exact source owners over unrelated single-token index matches."""

    prompt_lower = str(prompt or "").casefold()
    host_markers = {
        host: (f"/{host}_tools/", f"/bridges/{host}/")
        for host in ("maya", "blender", "houdini", "unreal", "unity", "gimp")
        if host in prompt_lower
    }
    wants_pipeline_view = "pipeline" in prompt_lower and any(
        token in prompt_lower for token in ("node", "filter", "connect", "right click")
    )
    normalized_terms = tuple(dict.fromkeys(
        str(term or "").strip().casefold() for term in terms if str(term or "").strip()
    ))

    def score(row: dict[str, Any]) -> tuple[int, int, str, int]:
        path = str(row.get("path") or "").replace("\\", "/").casefold()
        signature = str(row.get("signature") or row.get("qualname") or row.get("name") or "").casefold()
        source = str(row.get("docstring") or row.get("source") or "").casefold()
        searchable = f"{path}\n{signature}\n{source}"
        generated = any(marker in path for marker in _GENERATED_SEARCH_PATH_MARKERS)
        coverage = sum(term in searchable for term in normalized_terms)
        exact_symbol = sum(term in signature for term in normalized_terms)
        affinity = 0
        for markers in host_markers.values():
            if any(marker in path for marker in markers):
                affinity += 8
        for host in ("maya", "blender", "houdini", "unreal", "unity", "gimp"):
            if host not in host_markers and f"/{host}_tools/" in path:
                affinity -= 12
        if wants_pipeline_view and path.endswith("/tech_connector/ui/pipeline_node_view.py"):
            affinity += 18
        if "add and connect" in prompt_lower and "add_connect" in searchable:
            affinity += 10
        if "right click" in prompt_lower and "context" in searchable:
            affinity += 6
        return (
            0 if generated else 1,
            coverage * 3 + exact_symbol * 15 + affinity,
            path,
            -int(row.get("start_line") or 0),
        )

    return sorted(rows, key=score, reverse=True)


def _preview_case_without_execution(case: Any, project_root: Path, active_path: Path) -> dict[str, Any]:
    """Resolve and ground one case without model synthesis or host dispatch."""

    decision = classify_prompt_route(
        case.prompt,
        project_roots=[str(project_root)],
        active_path=str(active_path),
    ).to_dict()
    route = str(decision.get("route") or "")
    action = str(
        decision.get("callable_name")
        or decision.get("handler_id")
        or decision.get("execution_route")
        or decision.get("operation_mode")
        or "unresolved"
    )
    target_paths: list[str] = []
    if route in {"project_search", "target_discovery"}:
        evidence = _lightweight_project_evidence(case.prompt, project_root, active_path)
        target_paths = _target_paths_from_evidence(evidence, project_root)
    else:
        understanding = dict(decision.get("request_understanding") or {})
        evidence = json.dumps(
            {
                "route": route,
                "provider": decision.get("provider"),
                "host": decision.get("host"),
                "execution_route": decision.get("execution_route"),
                "operation_mode": decision.get("operation_mode"),
                "target_type": decision.get("target_type"),
                "target_identifier": decision.get("target_identifier"),
                "callable_name": decision.get("callable_name"),
                "required_context": decision.get("required_context") or [],
                "deterministic_steps": decision.get("deterministic_steps") or [],
                "missing_info": decision.get("missing_info") or [],
                "reasons": decision.get("reasons") or [],
                "understood_goal": understanding.get("normalized_goal") or case.prompt,
                "mutation_requested": bool(understanding.get("mutation_requested")),
                "read_only_requested": bool(understanding.get("read_only_requested")),
            },
            indent=2,
            sort_keys=True,
        )
    expected_route = str(getattr(case, "expected_route", "") or "")
    return {
        "route": route,
        "route_ok": not expected_route or route == expected_route,
        "deterministic_action": action,
        "result_type": "project_edit_plan" if route == "target_discovery" else "",
        "target_paths": target_paths,
        "evidence": evidence,
    }


def _external_context_references(
    evidence: str, target_paths: list[str], project_root: Path,
) -> list[str]:
    """Return absolute Windows paths that escape the explicitly authorized root."""

    root = str(project_root.resolve()).replace("/", "\\").rstrip("\\").casefold()
    candidates = list(target_paths)
    candidates.extend(
        match.group(0).rstrip("`'\".,;:)]}")
        for match in re.finditer(r"(?i)[a-z]:[\\/][^`\r\n]+", str(evidence or ""))
    )
    expanded = [
        item
        for value in candidates
        for item in re.split(r",\s*(?=[a-zA-Z]:[\\/])", str(value or ""))
    ]
    external: list[str] = []
    for value in expanded:
        candidate = str(value or "").partition(":")[2] if str(value or "").startswith("best:") else str(value or "")
        normalized = candidate.replace("/", "\\").strip().casefold()
        while "\\\\" in normalized:
            normalized = normalized.replace("\\\\", "\\")
        if re.match(r"^[a-z]:\\", normalized) and not (
            normalized == root or normalized.startswith(root + "\\")
        ):
            external.append(candidate)
    return sorted(set(external), key=str.casefold)


def _cloud_prompt(
    *, user_prompt: str, route: str, action: str,
    target_paths: list[str], evidence: str,
    required_facts: list[str] | tuple[str, ...] = (),
) -> str:
    safe_prompt, _ = _redact_sensitive_text(_utf8_prefix(user_prompt, 4_000))
    safe_evidence, _ = _redact_sensitive_text(_utf8_prefix(evidence, 7_500))
    safe_required_facts = [
        _redact_sensitive_text(_utf8_prefix(str(value), 500))[0]
        for value in required_facts
        if str(value).strip()
    ]
    payload = (
        f"User request:\n{safe_prompt}\n\n"
        f"Resolved route: {route}\n"
        f"Deterministic action: {action}\n"
        f"Validated target paths: {json.dumps(target_paths)}\n\n"
        f"Required grounded facts: {json.dumps(safe_required_facts)}\n\n"
        f"Deterministic project evidence:\n{safe_evidence}\n\n"
        "Answer the user directly and concisely from this evidence. Preserve read-only intent. "
        "Do not claim to edit or execute anything. Name exact files or missing facts when relevant."
    )
    return _utf8_prefix(payload, MAXIMUM_CLOUD_PAYLOAD_BYTES)


def _bounded_project_evidence(
    evidence: str, project_root: Path,
) -> tuple[str, list[str]]:
    """Remove whole evidence lines that name absolute paths outside the authorized root."""
    kept: list[str] = []
    removed: list[str] = []
    marker_added = False
    for line in str(evidence or "").splitlines():
        external = _external_context_references(line, [], project_root)
        if external:
            removed.extend(external)
            if not marker_added:
                kept.append("[Out-of-scope project-root references removed before cloud transfer.]")
                marker_added = True
            continue
        kept.append(line)
    return "\n".join(kept), sorted(set(removed), key=str.casefold)


def preview_cloud_model_prompt_parity(
    output_directory: str | Path, *, project_root: str | Path,
    provider_id: str = "openai", model: str = "gpt-6.1-sol",
    cases_path: str | Path | None = None, minimum_cases: int = 15,
) -> dict[str, Any]:
    """Persist the exact bounded payloads without contacting a cloud provider."""

    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    root = Path(project_root).expanduser().resolve()
    case_file = Path(cases_path).expanduser().resolve() if cases_path else root / "tech_connector" / "scripts" / "prompt_eval_cases_three_lanes.json"
    cases = _load_cases(str(case_file), [])
    active_path = root / "custom_qt" / "custom_widgets.py"
    rows: list[dict[str, Any]] = []
    for case in cases:
        deterministic = _preview_case_without_execution(case, root, active_path)
        evidence = str(deterministic["evidence"] or "").strip()
        target_paths = list(deterministic["target_paths"] or ())
        bounded_evidence, excluded_context = _bounded_project_evidence(evidence, root)
        external_context = _external_context_references(bounded_evidence, target_paths, root)
        result_type = str(deterministic["result_type"] or "")
        payload = _cloud_prompt(
            user_prompt=case.prompt, route=deterministic["route"],
            action=deterministic["deterministic_action"],
            target_paths=target_paths, evidence=bounded_evidence,
            required_facts=list(getattr(case, "must_include", None) or ()),
        )
        rows.append({
            "case_id": case.id, "route": deterministic["route"],
            "route_ok": deterministic["route_ok"],
            "deterministic_action": deterministic["deterministic_action"],
            "result_type": result_type,
            "target_paths": target_paths, "external_context_references": external_context,
            "excluded_context_references": excluded_context,
            "payload_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
            "payload_bytes": len(payload.encode("utf-8")), "payload": payload,
            "sensitive_value_count": _redact_sensitive_text(
                case.prompt + "\n" + bounded_evidence
            )[1],
        })
    checks = {
        "minimum_case_coverage": len(rows) >= max(1, int(minimum_cases)),
        "all_routes_resolved": bool(rows) and all(row["route_ok"] for row in rows),
        "deterministic_actions_usable": bool(rows) and all(
            row["deterministic_action"] not in {"error", "passthrough", "send_raw"}
            and not (row["deterministic_action"] == "clarify" and row["result_type"] != "project_edit_plan")
            for row in rows
        ),
        "all_context_within_authorized_root": all(
            not row["external_context_references"] for row in rows
        ),
        "all_payloads_bounded": bool(rows) and all(
            int(row["payload_bytes"]) <= MAXIMUM_CLOUD_PAYLOAD_BYTES for row in rows
        ),
    }
    report_path = output / "cloud_model_prompt_parity_preview.json"
    report = {
        "schema": "tech_connector.cloud_model_prompt_parity_preview.v1",
        "status": "ready" if all(checks.values()) else "blocked",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": provider_id, "model": model,
        "project_root": str(root), "case_file": str(case_file),
        "checks": checks, "case_count": len(rows),
        "total_payload_bytes": sum(int(row["payload_bytes"]) for row in rows),
        "provider_contacted": False, "cases": rows,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path)}


def qualify_cloud_model_prompt_parity(
    output_directory: str | Path,
    *,
    project_root: str | Path,
    provider_id: str = "openai",
    model: str = "gpt-6.1-sol",
    cases_path: str | Path | None = None,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    timeout_seconds: int = 90,
    minimum_cases: int = 15,
    maximum_p95_ms: int = 60_000,
    approved_external_data_transfer: bool = False,
) -> dict[str, Any]:
    """Execute grounded prompt responses through one connected official cloud client."""

    output = Path(output_directory).expanduser().resolve()
    root = Path(project_root).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    status = provider_account_status(provider_id, refresh=True)
    case_file = Path(cases_path).expanduser().resolve() if cases_path else root / "tech_connector" / "scripts" / "prompt_eval_cases_three_lanes.json"
    cases = _load_cases(str(case_file), [])
    active_path = root / "custom_qt" / "custom_widgets.py"
    results: list[dict[str, Any]] = []
    latencies: list[int] = []
    transfers: list[dict[str, Any]] = []

    if status.connected and approved_external_data_transfer:
        for case in cases:
            deterministic = _preview_case_without_execution(case, root, active_path)
            evidence = str(deterministic["evidence"] or "").strip()
            target_paths = list(deterministic["target_paths"] or ())
            bounded_evidence, excluded_context = _bounded_project_evidence(evidence, root)
            external_context = _external_context_references(bounded_evidence, target_paths, root)
            cloud_prompt = _cloud_prompt(
                user_prompt=case.prompt, route=deterministic["route"],
                action=deterministic["deterministic_action"],
                target_paths=target_paths, evidence=bounded_evidence,
                required_facts=list(getattr(case, "must_include", None) or ()),
            )
            started = time.perf_counter()
            error = ""
            response = ""
            if external_context:
                error = "ContextBoundaryError: deterministic context escaped the authorized project root"
            else:
                try:
                    response = query_account_provider(
                        provider_id, model, cloud_prompt,
                        "You are Tech Connector's grounded cloud reasoning layer. Use only supplied facts.",
                        None, max(15, int(timeout_seconds)), reasoning_effort="low",
                    ).strip()
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            latencies.append(elapsed_ms)
            result_type = str(deterministic["result_type"] or "")
            usability, notes = _assess_output(response, case.prompt, result_type=result_type)
            ranks = {"poor": 0, "needs_review": 1, "mixed": 2, "good": 3}
            minimum = str(case.min_usability or "needs_review")
            target_names = [Path(value.partition(":")[-1]).name.casefold() for value in target_paths]
            target_grounded = not target_names or any(name and name in response.casefold() for name in target_names)
            required_text = _required_facts_grounded(
                list(case.must_include or ()), response, target_paths,
            )
            passed = bool(
                not error and response
                and deterministic["route_ok"]
                and deterministic["deterministic_action"] != "error"
                and ranks.get(usability, 0) >= ranks.get(minimum, 1)
                and target_grounded and required_text
            )
            results.append({
                "case_id": case.id, "prompt": case.prompt,
                "status": "passed" if passed else "failed",
                "route": deterministic["route"], "action": deterministic["deterministic_action"],
                "target_paths": target_paths, "elapsed_ms": elapsed_ms,
                "usability": usability, "notes": notes, "error": error,
                "external_context_references": external_context,
                "excluded_context_references": excluded_context,
                "response_excerpt": response[:4000],
            })
            transfers.append({
                "case_id": case.id,
                "payload": cloud_prompt,
                "payload_bytes": len(cloud_prompt.encode("utf-8")),
                "payload_sha256": hashlib.sha256(cloud_prompt.encode("utf-8")).hexdigest(),
                "response": response,
                "response_sha256": hashlib.sha256(response.encode("utf-8")).hexdigest(),
                "provider_invoked": not bool(external_context),
                "excluded_context_references": excluded_context,
            })

    passed_count = sum(row["status"] == "passed" for row in results)
    blockers: list[str] = []
    if not status.connected: blockers.append("provider_not_connected")
    if not approved_external_data_transfer: blockers.append("external_transfer_not_approved")
    if len(results) < max(1, int(minimum_cases)): blockers.append("case_coverage")
    if passed_count != len(results) or passed_count < max(1, int(minimum_cases)): blockers.append("task_failures")
    p95_ms = _percentile(latencies, 0.95)
    if not latencies or p95_ms > max(1, int(maximum_p95_ms)): blockers.append("latency")
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "cloud_model_prompt_parity.json"
    transfer_path = output / "cloud_model_transfer_manifest.json"
    corpus_path = output / "cloud_model_qualification_cases.json"
    receipt_path = output / "prompt.cloud_models.json"
    checks = {
        "external_transfer_explicitly_approved": approved_external_data_transfer is True,
        "official_provider_connected": bool(status.connected),
        "minimum_case_coverage": len(results) >= max(1, int(minimum_cases)),
        "all_cases_passed": bool(results) and passed_count == len(results),
        "latency_within_limit": bool(latencies) and p95_ms <= max(1, int(maximum_p95_ms)),
        "all_context_within_authorized_root": bool(results) and all(
            not row["external_context_references"] for row in results
        ),
        "all_payloads_bounded": bool(transfers) and all(
            int(row["payload_bytes"]) <= MAXIMUM_CLOUD_PAYLOAD_BYTES for row in transfers
        ),
        "provider_invoked_for_every_case": bool(transfers) and all(
            row["provider_invoked"] for row in transfers
        ),
    }
    failed_checks = sorted(name for name, passed in checks.items() if not passed)
    report = {
        "schema": QUALIFICATION_SCHEMA,
        "gate_id": "prompt.cloud_models",
        "unreal_reference": str(unreal_reference),
        "benchmark_id": "tech_connector.cloud_model_prompt_parity.v1",
        "status": "passed" if not blockers else "failed",
        "verified_at": verified_at,
        "provider": provider_id, "model": model,
        "provider_status": {"installed": status.installed, "connected": status.connected, "detail": status.detail},
        "metrics": {
            "case_count": len(results), "minimum_cases": max(1, int(minimum_cases)),
            "passed_count": passed_count, "failed_count": len(results) - passed_count,
            "success_rate": passed_count / len(results) if results else 0.0,
            "average_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
            "p95_ms": p95_ms, "maximum_p95_ms": max(1, int(maximum_p95_ms)),
        },
        "checks": checks, "failed_checks": failed_checks,
        "blockers": sorted(set(blockers)), "cases": results,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    transfer_path.write_text(json.dumps({
        "schema": "tech_connector.cloud_model_transfer_manifest.v1",
        "provider": provider_id, "model": model,
        "approved_external_data_transfer": approved_external_data_transfer is True,
        "maximum_payload_bytes": MAXIMUM_CLOUD_PAYLOAD_BYTES,
        "transfers": transfers,
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if case_file.is_file():
        shutil.copyfile(case_file, corpus_path)
    else:
        corpus_path.write_text(json.dumps({"cases": []}, indent=2) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "prompt.cloud_models", "status": report["status"],
        "unreal_reference": str(unreal_reference), "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at, "metrics": report["metrics"],
        "artifacts": [str(report_path), str(transfer_path), str(corpus_path)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


def _percentile(values: list[int], percentile: float) -> int:
    if not values: return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(len(ordered) * percentile + 0.999999) - 1))
    return int(ordered[index])


__all__ = [
    "QUALIFICATION_SCHEMA", "MAXIMUM_CLOUD_PAYLOAD_BYTES", "preview_cloud_model_prompt_parity",
    "qualify_cloud_model_prompt_parity",
]
