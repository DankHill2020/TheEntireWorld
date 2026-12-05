"""Unified project intelligence for context-aware, outcome-driven work.

This module deliberately composes existing Tech Connector services instead of
creating a second prompt, memory, maintenance, or permission system.  It keeps
the data contract UI-free so desktop, local-model, cloud-model, and public API
callers all receive the same bounded evidence.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from threading import RLock
from typing import Any, Iterable, Mapping, Sequence


SCHEMA_VERSION = "tech_connector.project_intelligence.v1"
STORE_RELATIVE_PATH = Path(".tech_connector") / "project-intelligence.json"
MAX_MEMORY_RECORDS = 500
MAX_SNAPSHOTS = 40
MAX_TEXT_CHARS = 12_000
_STORE_LOCK = RLock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _bounded_text(value: Any, limit: int = MAX_TEXT_CHARS) -> str:
    text = str(value or "").strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode(
        "utf-8", errors="replace"
    )
    return hashlib.sha256(encoded).hexdigest()


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[A-Za-z0-9_]+", str(text or "").casefold())
        if len(token) > 2
    }


def _safe_project_root(project_root: str | Path) -> Path:
    root = Path(project_root).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Project root does not exist: {root}")
    return root


@dataclass(frozen=True)
class IntentContract:
    request: str
    action: str
    targets: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    success_checks: tuple[str, ...] = ()
    context_references: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    clarification_required: bool = False
    clarification_question: str = ""
    correction: bool = False
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CapabilityAnswer:
    status: str
    answer: str
    execution_route: str
    requirements: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProjectIntelligenceStore:
    """Small, atomic, project-local store with bounded history."""

    project_root: Path
    path: Path = field(init=False)

    def __post_init__(self) -> None:
        self.project_root = _safe_project_root(self.project_root)
        self.path = self.project_root / STORE_RELATIVE_PATH

    def load(self) -> dict[str, Any]:
        with _STORE_LOCK:
            if not self.path.exists():
                return self._empty()
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return self._empty()
        if not isinstance(payload, dict):
            return self._empty()
        base = self._empty()
        base.update(payload)
        for key in ("memory", "snapshots", "creative_profiles", "reviews"):
            if not isinstance(base.get(key), list):
                base[key] = []
        return base

    def save(self, payload: Mapping[str, Any]) -> Path:
        data = dict(payload)
        data["schema"] = SCHEMA_VERSION
        data["updated_at"] = _utc_now()
        data["memory"] = list(data.get("memory") or [])[-MAX_MEMORY_RECORDS:]
        data["snapshots"] = list(data.get("snapshots") or [])[-MAX_SNAPSHOTS:]
        with _STORE_LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(self.path.suffix + f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
            os.replace(temporary, self.path)
        return self.path

    def remember(
        self,
        *,
        kind: str,
        subject: str,
        value: Any,
        source: str = "user",
        evidence: Sequence[str] = (),
        fingerprints: Mapping[str, str] | None = None,
        confidence: float = 1.0,
    ) -> dict[str, Any]:
        with _STORE_LOCK:
            payload = self.load()
            record = {
                "id": _fingerprint([kind, subject, value, _utc_now()])[:16],
                "kind": _bounded_text(kind, 80),
                "subject": _bounded_text(subject, 300),
                "value": _bounded_value(value),
                "source": _bounded_text(source, 120),
                "evidence": [_bounded_text(item, 800) for item in evidence[:20]],
                "fingerprints": dict(fingerprints or {}),
                "confidence": max(0.0, min(1.0, float(confidence))),
                "created_at": _utc_now(),
                "valid": True,
            }
            payload["memory"].append(record)
            self.save(payload)
        return record

    def relevant_memory(
        self,
        query: str,
        *,
        current_fingerprints: Mapping[str, str] | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        payload = self.load()
        query_tokens = _tokens(query)
        current = dict(current_fingerprints or {})
        changed = False
        ranked: list[tuple[int, int, dict[str, Any]]] = []
        for index, raw in enumerate(payload["memory"]):
            item = dict(raw)
            expected = dict(item.get("fingerprints") or {})
            stale = any(current.get(key) not in (None, value) for key, value in expected.items())
            if stale and item.get("valid", True):
                payload["memory"][index]["valid"] = False
                payload["memory"][index]["invalidated_at"] = _utc_now()
                changed = True
            if stale or not item.get("valid", True):
                continue
            searchable = " ".join(
                str(item.get(key) or "") for key in ("kind", "subject", "value", "source")
            ).casefold()
            score = sum(token in searchable for token in query_tokens)
            if score or not query_tokens:
                ranked.append((score, index, item))
        if changed:
            self.save(payload)
        ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return [item for _score, _index, item in ranked[: max(1, min(limit, 50))]]

    def save_snapshot(self, snapshot: Mapping[str, Any], *, name: str = "") -> dict[str, Any]:
        with _STORE_LOCK:
            payload = self.load()
            bounded = _bounded_mapping(snapshot)
            record = {
                "id": _fingerprint([bounded, _utc_now()])[:16],
                "name": _bounded_text(name or _snapshot_label(bounded), 120),
                "created_at": _utc_now(),
                "fingerprint": _fingerprint(bounded),
                "context": bounded,
            }
            payload["snapshots"].append(record)
            self.save(payload)
        return record

    def snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        for item in self.load()["snapshots"]:
            if str(item.get("id")) == str(snapshot_id):
                return dict(item)
        return None

    def save_creative_profile(self, profile: Mapping[str, Any]) -> dict[str, Any]:
        with _STORE_LOCK:
            payload = self.load()
            record = {
                "id": _fingerprint([profile, _utc_now()])[:16],
                "created_at": _utc_now(),
                "profile": _bounded_mapping(profile),
            }
            payload["creative_profiles"].append(record)
            payload["creative_profiles"] = payload["creative_profiles"][-20:]
            self.save(payload)
        return record

    def save_review(self, review: Mapping[str, Any]) -> dict[str, Any]:
        with _STORE_LOCK:
            payload = self.load()
            record = {
                "id": _fingerprint([review, _utc_now()])[:16],
                "created_at": _utc_now(),
                "review": _bounded_mapping(review),
            }
            payload["reviews"].append(record)
            payload["reviews"] = payload["reviews"][-100:]
            self.save(payload)
        return record

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "updated_at": "",
            "memory": [],
            "snapshots": [],
            "creative_profiles": [],
            "reviews": [],
        }


def understand_intent(
    request: str,
    *,
    context: Mapping[str, Any] | None = None,
    previous_request: str = "",
) -> IntentContract:
    """Extract a compact intent contract and ask only material questions."""

    text = _bounded_text(request)
    lowered = text.casefold()
    context = dict(context or {})
    action = _intent_action(lowered)
    references = tuple(
        marker
        for marker in ("this", "here", "current", "selected", "highlighted", "that", "it")
        if re.search(rf"\b{re.escape(marker)}\b", lowered)
    )
    targets = _intent_targets(text, context)
    constraints = _extract_clauses(text, ("with", "without", "using", "while", "must", "should", "only"))
    success_checks = _success_checks(action, lowered)
    correction = bool(previous_request and re.search(r"\b(no|instead|actually|i meant|correction)\b", lowered))

    unresolved_context = bool(references) and not _has_target_context(context)
    destructive_without_target = action in {"delete", "replace", "publish", "deploy"} and not targets
    materially_ambiguous = unresolved_context or destructive_without_target
    question = ""
    if unresolved_context:
        question = "Which file, selection, object, or active application should I use?"
    elif destructive_without_target:
        question = f"What exact target should I {action}?"

    assumptions: list[str] = []
    if references and not unresolved_context:
        assumptions.append("Resolve deictic references from the captured active context.")
    if not materially_ambiguous:
        assumptions.append("Preserve unrelated files, assets, and user changes.")
    confidence = 0.96 if targets and action != "answer" else 0.84 if action != "answer" else 0.72
    if materially_ambiguous:
        confidence = min(confidence, 0.45)
    return IntentContract(
        request=text,
        action=action,
        targets=tuple(targets),
        constraints=tuple(constraints),
        success_checks=tuple(success_checks),
        context_references=references,
        assumptions=tuple(assumptions),
        clarification_required=materially_ambiguous,
        clarification_question=question,
        correction=correction,
        confidence=confidence,
    )


def build_context_snapshot(
    *,
    project_root: str | Path,
    editor: Mapping[str, Any] | None = None,
    application: Mapping[str, Any] | None = None,
    selection: Mapping[str, Any] | None = None,
    diagnostics: Sequence[Mapping[str, Any]] = (),
    pinned: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build the visible "what am I looking at?" contract without live probes."""

    root = _safe_project_root(project_root)
    editor_row = _bounded_mapping(editor or {})
    app_row = _bounded_mapping(application or {})
    selection_row = _bounded_mapping(selection or {})
    cards: list[dict[str, Any]] = []
    if editor_row:
        cards.append(_context_card("editor", "Active editor", editor_row, source="editor"))
    if app_row:
        cards.append(_context_card("application", "Active application", app_row, source="application"))
    if selection_row:
        cards.append(_context_card("selection", "Current selection", selection_row, source="selection"))
    for index, item in enumerate(diagnostics[:30]):
        cards.append(_context_card(f"diagnostic:{index}", "Diagnostic", item, source="diagnostics"))
    for index, item in enumerate(pinned[:20]):
        card = _context_card(f"pinned:{index}", str(item.get("label") or "Pinned context"), item, source="user")
        card["pinned"] = True
        cards.append(card)
    snapshot = {
        "schema": "tech_connector.active_context.v1",
        "captured_at": _utc_now(),
        "project_root": str(root),
        "cards": cards,
        "summary": _context_summary(editor_row, app_row, selection_row, diagnostics),
    }
    snapshot["fingerprint"] = _fingerprint(snapshot["cards"])
    return snapshot


def compare_context_snapshots(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    before_cards = {str(row.get("id")): row for row in before.get("cards", [])}
    after_cards = {str(row.get("id")): row for row in after.get("cards", [])}
    added = sorted(set(after_cards) - set(before_cards))
    removed = sorted(set(before_cards) - set(after_cards))
    changed = sorted(
        key for key in set(before_cards) & set(after_cards) if _fingerprint(before_cards[key]) != _fingerprint(after_cards[key])
    )
    return {
        "schema": "tech_connector.context_comparison.v1",
        "changed": bool(added or removed or changed),
        "added": added,
        "removed": removed,
        "updated": changed,
        "before_fingerprint": str(before.get("fingerprint") or _fingerprint(before_cards)),
        "after_fingerprint": str(after.get("fingerprint") or _fingerprint(after_cards)),
    }


def plan_outcome_workflow(
    request: str,
    *,
    context: Mapping[str, Any] | None = None,
    permission_mode: str = "manual",
) -> dict[str, Any]:
    contract = understand_intent(request, context=context)
    mutating = contract.action not in {"answer", "explain", "analyze", "inspect", "search"}
    steps = [
        {"id": "understand", "label": "Confirm outcome and active context", "mutates": False},
        {"id": "inspect", "label": "Inspect only the relevant evidence", "mutates": False},
        {"id": "plan", "label": "Choose the safest supported route", "mutates": False},
    ]
    if mutating:
        steps.extend(
            [
                {"id": "preview", "label": "Preview changes and rollback boundary", "mutates": False},
                {
                    "id": "execute",
                    "label": "Apply approved changes",
                    "mutates": True,
                    "approval_required": permission_mode not in {"auto", "full"},
                },
            ]
        )
    steps.extend(
        [
            {"id": "validate", "label": "Validate the requested outcome", "mutates": False},
            {"id": "present", "label": "Show result, evidence, and remaining limits", "mutates": False},
        ]
    )
    return {
        "schema": "tech_connector.outcome_workflow.v1",
        "intent": contract.to_dict(),
        "steps": steps,
        "rollback": "Restore the pre-change checkpoint or undo transaction." if mutating else "No state changes planned.",
        "demo_safe": not mutating,
    }


def build_change_preview(
    *,
    intent: Mapping[str, Any],
    changes: Sequence[Mapping[str, Any]],
    permission_level: str = "manual",
    context_fingerprint: str = "",
    validation: Sequence[str] = (),
    checkpoint: str = "",
) -> dict[str, Any]:
    """Describe an exact proposed mutation and its safety boundary."""

    bounded_changes = [_bounded_mapping(item) for item in changes[:200]]
    mutating = bool(bounded_changes)
    approval_required = mutating and str(permission_level).casefold() not in {"auto", "full"}
    targets = sorted(
        {
            str(item.get("path") or item.get("asset") or item.get("target") or "")
            for item in bounded_changes
            if item.get("path") or item.get("asset") or item.get("target")
        }
    )
    return {
        "schema": "tech_connector.change_preview.v1",
        "intent": _bounded_mapping(intent),
        "changes": bounded_changes,
        "targets": targets,
        "permission_level": str(permission_level or "manual"),
        "approval_required": approval_required,
        "context_guard": {
            "fingerprint": str(context_fingerprint or ""),
            "required": bool(context_fingerprint and mutating),
            "on_mismatch": "Stop and recapture context before applying changes.",
        },
        "checkpoint": str(checkpoint or "Create a pre-change checkpoint before applying."),
        "rollback": "Restore the checkpoint or reverse the recorded transaction.",
        "validation": [_bounded_text(item, 600) for item in validation[:50]],
        "can_execute_without_review": bool(mutating and not approval_required and context_fingerprint),
    }


def group_project_health_findings(findings: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Deduplicate health noise into actionable root-cause groups."""

    groups: dict[str, dict[str, Any]] = {}
    for raw in findings:
        item = dict(raw)
        signature = str(item.get("root_cause") or item.get("code") or item.get("message") or "unknown").strip()
        key = re.sub(r"\d+", "#", signature.casefold())[:240]
        group = groups.setdefault(
            key,
            {
                "id": _fingerprint(key)[:12],
                "root_cause": signature,
                "severity": str(item.get("severity") or "warning"),
                "impact": _bounded_text(item.get("impact") or item.get("message") or "", 1200),
                "repair": _bounded_text(item.get("repair") or item.get("suggestion") or "Inspect and repair the root cause.", 1200),
                "approval_required": bool(item.get("approval_required", True)),
                "rollback": _bounded_text(item.get("rollback") or "Restore the prior checkpoint.", 500),
                "occurrences": [],
            },
        )
        group["occurrences"].append(_bounded_mapping(item))
        if _severity_rank(str(item.get("severity") or "warning")) > _severity_rank(group["severity"]):
            group["severity"] = str(item.get("severity"))
    ordered = sorted(groups.values(), key=lambda row: (_severity_rank(row["severity"]), len(row["occurrences"])), reverse=True)
    return {
        "schema": "tech_connector.project_health.v1",
        "status": "healthy" if not ordered else "attention_needed",
        "root_causes": ordered,
        "finding_count": sum(len(row["occurrences"]) for row in ordered),
    }


def build_creative_direction_profile(
    *,
    name: str,
    references: Sequence[str] = (),
    palette: Sequence[str] = (),
    lighting: Sequence[str] = (),
    materials: Sequence[str] = (),
    audio: Sequence[str] = (),
    motion: Sequence[str] = (),
    rules: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "schema": "tech_connector.creative_direction.v1",
        "name": _bounded_text(name or "Project direction", 120),
        "references": [_bounded_text(item, 500) for item in references[:30]],
        "palette": [_bounded_text(item, 80) for item in palette[:24]],
        "lighting": [_bounded_text(item, 300) for item in lighting[:24]],
        "materials": [_bounded_text(item, 300) for item in materials[:24]],
        "audio": [_bounded_text(item, 300) for item in audio[:24]],
        "motion": [_bounded_text(item, 300) for item in motion[:24]],
        "rules": [_bounded_text(item, 500) for item in rules[:50]],
        "fingerprint": _fingerprint([name, references, palette, lighting, materials, audio, motion, rules]),
    }


def creative_consistency_report(profile: Mapping[str, Any], asset: Mapping[str, Any]) -> dict[str, Any]:
    expected = _tokens(" ".join(str(value) for value in profile.values()))
    observed = _tokens(" ".join(str(value) for value in asset.values()))
    overlap = sorted(expected & observed)
    missing = sorted(expected - observed)[:20]
    score = 1.0 if not expected else len(expected & observed) / len(expected)
    return {
        "schema": "tech_connector.creative_consistency.v1",
        "score": round(score, 3),
        "aligned_terms": overlap[:30],
        "unverified_direction_terms": missing,
        "needs_review": score < 0.45,
        "note": "This is an evidence check, not a subjective quality verdict.",
    }


def build_review_packet(
    *,
    outcome: str,
    changes: Sequence[Mapping[str, Any]] = (),
    validation: Sequence[Mapping[str, Any]] = (),
    decisions: Sequence[str] = (),
    unresolved: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "schema": "tech_connector.review_packet.v1",
        "created_at": _utc_now(),
        "outcome": _bounded_text(outcome, 1600),
        "changes": [_bounded_mapping(row) for row in changes[:100]],
        "validation": [_bounded_mapping(row) for row in validation[:100]],
        "decisions": [_bounded_text(item, 800) for item in decisions[:50]],
        "unresolved": [_bounded_text(item, 800) for item in unresolved[:50]],
        "ready_for_handoff": not unresolved,
    }


def accessibility_profile(
    *,
    reduced_motion: bool = False,
    high_contrast: bool = False,
    large_text: bool = False,
    keyboard_only: bool = False,
    screen_reader: bool = False,
    voice_input: bool = False,
) -> dict[str, Any]:
    enabled = [
        label
        for label, state in (
            ("reduced_motion", reduced_motion),
            ("high_contrast", high_contrast),
            ("large_text", large_text),
            ("keyboard_only", keyboard_only),
            ("screen_reader", screen_reader),
            ("voice_input", voice_input),
        )
        if state
    ]
    return {
        "schema": "tech_connector.accessibility_profile.v1",
        "enabled": enabled,
        "announce_dynamic_updates": bool(screen_reader),
        "disable_nonessential_animation": bool(reduced_motion),
        "require_keyboard_reachable_actions": bool(keyboard_only or screen_reader),
        "show_voice_transcript_before_send": bool(voice_input),
    }


def first_hour_onboarding(*, project_exists: bool, connected_hosts: Sequence[str] = ()) -> dict[str, Any]:
    steps = [
        ("project", "Open or create a project", project_exists),
        ("context", "Review what Tech Connector can currently see", False),
        ("safe_action", "Preview one safe context-aware action", False),
        ("validation", "Run and understand one validation", False),
        ("checkpoint", "Create a recovery checkpoint", False),
    ]
    if not connected_hosts:
        steps.insert(1, ("host", "Connect a creative application, or continue in local-only mode", False))
    return {
        "schema": "tech_connector.first_hour.v1",
        "steps": [{"id": key, "label": label, "completed": done} for key, label, done in steps],
        "connected_hosts": sorted(set(str(host) for host in connected_hosts if host)),
        "progress": round(sum(done for _key, _label, done in steps) / len(steps), 3),
        "promise": "Start with a visible outcome; advanced setup stays optional.",
    }


def explain_capability(
    request: str,
    *,
    registered_operations: Sequence[str] = (),
    connected_hosts: Sequence[str] = (),
    required_host: str = "",
    native_fallback: bool = False,
    controlled_script: bool = False,
    missing_dependencies: Sequence[str] = (),
) -> CapabilityAnswer:
    request_tokens = _tokens(request)
    operations = [str(item) for item in registered_operations]
    matches = [item for item in operations if request_tokens & _tokens(item)]
    connected = {str(item).casefold() for item in connected_hosts}
    host = str(required_host or "").casefold()
    requirements: list[str] = []
    alternatives: list[str] = []
    if missing_dependencies:
        requirements.extend(f"Install or configure {item}" for item in missing_dependencies)
        return CapabilityAnswer(
            "blocked",
            "The workflow is understood, but required dependencies are unavailable.",
            "dependency_setup",
            tuple(requirements),
            ("Prepare a plan or use a supported fallback.",),
            tuple(matches[:8]),
        )
    if host and host not in connected:
        requirements.append(f"Connect {required_host}")
        if native_fallback:
            alternatives.append("Use the Tech Connector native workflow.")
        if controlled_script:
            alternatives.append("Generate a reviewed host script without executing it.")
        return CapabilityAnswer(
            "needs_context",
            f"I can plan this now, but direct execution needs a live {required_host} connection and valid scene context.",
            "plan_only",
            tuple(requirements),
            tuple(alternatives),
            tuple(matches[:8]),
        )
    if matches:
        return CapabilityAnswer(
            "supported",
            "This request has a registered execution route. Active context and permissions still determine whether it can run now.",
            "typed_operation",
            (),
            (),
            tuple(matches[:8]),
        )
    if native_fallback:
        return CapabilityAnswer(
            "supported_with_fallback",
            "No exact typed operation matched, but the native Tech Connector workflow can handle this request.",
            "native_fallback",
        )
    if controlled_script:
        return CapabilityAnswer(
            "supported_with_review",
            "No exact typed operation matched. A controlled script can be prepared for review and validation.",
            "controlled_script",
            alternatives=("Add a typed reusable operation after the workflow is proven.",),
        )
    return CapabilityAnswer(
        "unsupported",
        "No verified execution route is currently available.",
        "none",
        alternatives=("Inspect related capabilities or create a reviewed extension.",),
    )


def build_project_intelligence_dashboard(
    *,
    project_root: str | Path,
    request: str = "",
    context: Mapping[str, Any] | None = None,
    health_findings: Sequence[Mapping[str, Any]] = (),
    registered_operations: Sequence[str] = (),
    connected_hosts: Sequence[str] = (),
) -> dict[str, Any]:
    root = _safe_project_root(project_root)
    store = ProjectIntelligenceStore(root)
    stored = store.load()
    context = dict(context or {})
    return {
        "schema": "tech_connector.project_intelligence_dashboard.v1",
        "generated_at": _utc_now(),
        "project_root": str(root),
        "intent": understand_intent(request, context=context).to_dict() if request else {},
        "workflow": plan_outcome_workflow(request, context=context) if request else {},
        "context": context,
        "memory": store.relevant_memory(request, limit=8),
        "creative_direction": (
            dict((stored.get("creative_profiles") or [])[-1])
            if stored.get("creative_profiles") else {}
        ),
        "recent_reviews": [
            dict(item) for item in (stored.get("reviews") or [])[-10:]
        ],
        "health": group_project_health_findings(health_findings),
        "onboarding": first_hour_onboarding(project_exists=True, connected_hosts=connected_hosts),
        "capability": explain_capability(
            request,
            registered_operations=registered_operations,
            connected_hosts=connected_hosts,
        ).to_dict() if request else {},
        "performance": {
            "live_probes": False,
            "bounded_memory_records": MAX_MEMORY_RECORDS,
            "bounded_snapshots": MAX_SNAPSHOTS,
            "ui_thread_safe": True,
        },
    }


def _intent_action(lowered: str) -> str:
    rules = (
        ("delete", ("delete", "remove", "erase")),
        ("deploy", ("deploy", "ship", "release", "push to website")),
        ("publish", ("publish", "upload")),
        ("debug", ("debug", "diagnose", "why", "failing", "broken", "crash")),
        ("create", ("create", "make", "build", "add", "write", "generate")),
        ("modify", ("change", "modify", "edit", "update", "fix", "improve", "refactor")),
        ("analyze", ("analyze", "assess", "review", "audit", "compare")),
        ("search", ("find", "search", "locate")),
        ("explain", ("explain", "describe", "break down")),
    )
    for action, markers in rules:
        if any(re.search(rf"\b{re.escape(marker)}\b", lowered) for marker in markers):
            return action
    return "answer"


def _intent_targets(text: str, context: Mapping[str, Any]) -> list[str]:
    targets: list[str] = []
    for match in re.findall(r"(?:[A-Za-z]:)?[\\/][^\s,;]+|[\w.-]+\.(?:py|cpp|h|json|tcscene|uasset|blend|ma|mb)", text):
        targets.append(match.rstrip(".?!"))
    for key in ("path", "current_file", "file", "current_function", "current_class", "selected_object", "asset"):
        value = context.get(key)
        if value and str(value) not in targets:
            targets.append(str(value))
    return targets[:20]


def _extract_clauses(text: str, markers: Sequence[str]) -> list[str]:
    clauses: list[str] = []
    for marker in markers:
        match = re.search(rf"\b{marker}\b\s+(.+?)(?=[,;.]|$)", text, flags=re.IGNORECASE)
        if match:
            clauses.append(f"{marker} {match.group(1).strip()}")
    return list(dict.fromkeys(clauses))[:12]


def _success_checks(action: str, lowered: str) -> list[str]:
    checks = {
        "create": ["Requested artifact exists", "Artifact validates", "Result is usable in its target workflow"],
        "modify": ["Requested behavior changed", "Unrelated behavior remains intact", "Relevant validation passes"],
        "debug": ["Root cause is identified", "Failure is reproducible or evidenced", "Repair is verified"],
        "deploy": ["Build is validated", "Published artifact matches the validated source", "Rollback path is available"],
        "publish": ["Artifact is validated", "Destination is confirmed", "Published checksum or identity is verified"],
        "delete": ["Exact target is confirmed", "Recovery path is available", "No unrelated data is removed"],
    }.get(action, ["Answer is grounded in available evidence"])
    if "performance" in lowered or "fast" in lowered or "slow" in lowered:
        checks.append("Performance is measured and does not regress")
    return checks


def _has_target_context(context: Mapping[str, Any]) -> bool:
    return any(
        context.get(key)
        for key in ("path", "current_file", "file", "selection_text", "selected_object", "asset", "application")
    )


def _bounded_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for index, (key, item) in enumerate(value.items()):
        if index >= 100:
            break
        name = _bounded_text(key, 120)
        if isinstance(item, str):
            result[name] = _bounded_text(item)
        elif isinstance(item, Mapping):
            result[name] = _bounded_mapping(item)
        elif isinstance(item, (list, tuple)):
            result[name] = [
                _bounded_mapping(row) if isinstance(row, Mapping) else _bounded_text(row, 2000) if isinstance(row, str) else row
                for row in item[:100]
            ]
        else:
            result[name] = item
    return result


def _bounded_value(value: Any) -> Any:
    if isinstance(value, str):
        return _bounded_text(value)
    if isinstance(value, Mapping):
        return _bounded_mapping(value)
    if isinstance(value, (list, tuple)):
        return [_bounded_value(item) for item in value[:100]]
    return value


def _context_card(card_id: str, label: str, value: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    return {
        "id": card_id,
        "label": label,
        "source": source,
        "captured_at": _utc_now(),
        "pinned": False,
        "value": _bounded_mapping(value),
        "freshness": "captured",
    }


def _context_summary(
    editor: Mapping[str, Any],
    application: Mapping[str, Any],
    selection: Mapping[str, Any],
    diagnostics: Sequence[Mapping[str, Any]],
) -> str:
    parts: list[str] = []
    path = editor.get("path") or editor.get("current_file")
    if path:
        parts.append(f"Editor: {path}")
    symbol = editor.get("current_function") or editor.get("current_class")
    if symbol:
        parts.append(f"Symbol: {symbol}")
    app = application.get("name") or application.get("id")
    if app:
        parts.append(f"Application: {app}")
    selected = selection.get("label") or selection.get("name") or selection.get("selected_object")
    if selected:
        parts.append(f"Selection: {selected}")
    if diagnostics:
        parts.append(f"Diagnostics: {len(diagnostics)}")
    return " · ".join(parts) or "Project context is available; no active editor or selection was captured."


def _snapshot_label(snapshot: Mapping[str, Any]) -> str:
    summary = str(snapshot.get("summary") or "Context snapshot")
    return summary[:120]


def _severity_rank(value: str) -> int:
    return {"critical": 4, "error": 3, "warning": 2, "info": 1}.get(str(value).casefold(), 2)


__all__ = [
    "CapabilityAnswer",
    "IntentContract",
    "ProjectIntelligenceStore",
    "accessibility_profile",
    "build_context_snapshot",
    "build_change_preview",
    "build_creative_direction_profile",
    "build_project_intelligence_dashboard",
    "build_review_packet",
    "compare_context_snapshots",
    "creative_consistency_report",
    "explain_capability",
    "first_hour_onboarding",
    "group_project_health_findings",
    "plan_outcome_workflow",
    "understand_intent",
]
