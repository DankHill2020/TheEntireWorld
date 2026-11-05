from __future__ import annotations

"""Central allow/ask/deny policy for provider-neutral agent tool execution."""

from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

from reasoning_runtime import ToolSpec


PERMISSION_EFFECTS = {"allow", "ask", "deny"}
PERMISSION_MODES = {"manual", "auto", "plan", "deny_mutations", "full"}


@dataclass(frozen=True)
class AgentPermissionDecision:
    effect: str
    allowed: bool
    requires_approval: bool
    reason: str
    matched_rule: dict[str, Any] | None = None
    denied_paths: tuple[str, ...] = ()
    missing_permissions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_tool_permission(
    spec: ToolSpec,
    arguments: Mapping[str, Any] | None = None,
    *,
    approved: bool = False,
    dry_run: bool = False,
    mode: str = "manual",
    rules: Iterable[Mapping[str, Any]] = (),
    allowed_roots: Iterable[str] = (),
    granted_permissions: Iterable[str] | None = None,
) -> AgentPermissionDecision:
    """Evaluate one tool call without depending on the selected model provider."""

    normalized_mode = str(mode or "manual").strip().casefold()
    if normalized_mode not in PERMISSION_MODES:
        normalized_mode = "manual"
    arguments = dict(arguments or {})

    denied_paths = tuple(_paths_outside_roots(arguments, allowed_roots))
    if denied_paths:
        return AgentPermissionDecision(
            effect="deny",
            allowed=False,
            requires_approval=False,
            reason="One or more filesystem arguments are outside the allowed project roots.",
            denied_paths=denied_paths,
        )

    missing_permissions: tuple[str, ...] = ()
    if granted_permissions is not None:
        granted = {str(item) for item in granted_permissions if item}
        missing_permissions = tuple(sorted(set(spec.permissions) - granted))
        if missing_permissions:
            return AgentPermissionDecision(
                effect="deny",
                allowed=False,
                requires_approval=False,
                reason="The runtime has not granted every permission required by this tool.",
                missing_permissions=missing_permissions,
            )

    matching = [dict(rule) for rule in rules if _rule_matches(rule, spec, arguments)]
    for effect in ("deny", "ask", "allow"):
        matched = next(
            (rule for rule in matching if str(rule.get("effect") or "").casefold() == effect),
            None,
        )
        if matched is None:
            continue
        if effect == "deny":
            return AgentPermissionDecision(effect, False, False, "A configured policy rule denied this tool call.", matched)
        if effect == "ask" and not approved and not dry_run:
            return AgentPermissionDecision(effect, False, True, "A configured policy rule requires explicit approval.", matched)
        return AgentPermissionDecision(effect, True, False, "A configured policy rule allowed this tool call.", matched)

    mutates = str(spec.mutability or "read_only").casefold() != "read_only"
    risk = str(spec.risk or "low").casefold()
    if dry_run:
        return AgentPermissionDecision("allow", True, False, "Dry-run inspection does not execute the tool.")
    if normalized_mode in {"plan", "deny_mutations"} and mutates:
        return AgentPermissionDecision("deny", False, False, f"Permission mode '{normalized_mode}' blocks mutating tools.")
    if normalized_mode == "full":
        return AgentPermissionDecision("allow", True, False, "Full execution mode allows this tool call.")
    if normalized_mode == "auto" and (not mutates or risk in {"low", "medium"}):
        return AgentPermissionDecision("allow", True, False, "Automatic mode classified this tool call as within policy.")
    if mutates or risk in {"high", "critical"}:
        if not approved:
            return AgentPermissionDecision("ask", False, True, "This tool call requires explicit approval before execution.")
        return AgentPermissionDecision("allow", True, False, "Explicit approval satisfied the mutation policy.")
    return AgentPermissionDecision("allow", True, False, "Read-only tool call is allowed within the configured roots.")


def _rule_matches(rule: Mapping[str, Any], spec: ToolSpec, arguments: Mapping[str, Any]) -> bool:
    effect = str(rule.get("effect") or "").casefold()
    if effect not in PERMISSION_EFFECTS:
        return False
    patterns = {
        "tool": spec.name,
        "mutability": spec.mutability,
        "risk": spec.risk,
        "execution_target": spec.execution_target,
    }
    for key, actual in patterns.items():
        expected = str(rule.get(key) or "*")
        if not fnmatchcase(str(actual or "").casefold(), expected.casefold()):
            return False
    expected_host = str(rule.get("host") or "*").casefold()
    actual_host = str(arguments.get("host") or "").casefold()
    return fnmatchcase(actual_host, expected_host)


def _paths_outside_roots(arguments: Mapping[str, Any], allowed_roots: Iterable[str]) -> list[str]:
    roots = [Path(root).expanduser().resolve() for root in allowed_roots if root]
    if not roots:
        return []
    denied: list[str] = []
    for key, value in _walk_arguments(arguments):
        if not _path_key(key) or not isinstance(value, str) or not _filesystem_path(value):
            continue
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            candidate = roots[0] / candidate
        resolved = candidate.resolve()
        if not any(_is_relative_to(resolved, root) for root in roots):
            denied.append(str(resolved))
    return sorted(set(denied))


def _walk_arguments(value: Any, prefix: str = ""):
    if isinstance(value, Mapping):
        for key, item in value.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            yield from _walk_arguments(item, name)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _walk_arguments(item, f"{prefix}[{index}]")
    else:
        yield prefix, value


def _path_key(key: str) -> bool:
    normalized = re.sub(r"\[\d+\]", "", str(key or ""))
    leaf = normalized.rsplit(".", 1)[-1].casefold()
    return any(marker in leaf for marker in ("path", "file", "directory", "folder", "root"))


def _filesystem_path(value: str) -> bool:
    text = str(value or "").strip()
    if not text or text.startswith(("/Game/", "/Script/")):
        return False
    return bool(re.match(r"^[A-Za-z]:[\\/]", text) or text.startswith(("/", "./", "../", ".\\", "..\\")))


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


__all__ = [
    "AgentPermissionDecision",
    "PERMISSION_EFFECTS",
    "PERMISSION_MODES",
    "evaluate_tool_permission",
]
