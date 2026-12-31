"""Resolve action outputs and interpret validation and failure evidence."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

from .task_graph import same_value as _outcome_equal


def _result_path_state(value: Any, path: str) -> tuple[bool, Any]:
    """Resolve a result path while preserving missing-versus-falsey state.

    :param value: Root result value.
    :param path: Dot-separated dictionary keys and list indexes.
    :return: Presence flag and resolved value.
    """

    current = value
    if not path:
        return True, current
    parts = [part for part in str(path).split(".") if part]
    for offset, part in enumerate(parts):
        if isinstance(current, dict):
            if part not in current:
                # Runtime variables are flat names such as "Player.health".
                # Resolve them literally only at a leaf, after normal nested lookup.
                remainder = ".".join(parts[offset:])
                if offset + 1 < len(parts) and remainder in current:
                    return True, current[remainder]
                return False, None
            current = current[part]
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            if index >= len(current):
                return False, None
            current = current[index]
        else:
            return False, None
    return True, current


def _result_path(value: Any, path: str) -> Any:
    """Resolve a result path and return None when it is missing.

    :param value: Root result value.
    :param path: Dot-separated dictionary keys and list indexes.
    :return: Resolved value or None.
    """

    found, current = _result_path_state(value, path)
    return current if found else None


class OutputReferenceResolutionError(RuntimeError):
    """Raised when a planned downstream input cannot resolve its upstream artifact."""


def resolve_output_references(
    value: Any,
    results: dict[str, Any],
    *,
    strict: bool = False,
) -> Any:
    if isinstance(value, dict):
        if "from_action" in value and "result_path" in value:
            source = results.get(str(value.get("from_action"))) or {}
            path = str(value.get("result_path") or "")
            # Our synchronous DCC payload is unambiguous. Do not accidentally
            # bind the supervisor's status, host or ok when a producer omits it.
            raw = source.get("raw_result", source) if isinstance(source, dict) else None
            if isinstance(raw, dict) and "structured_content" in raw:
                from .result_contracts import structured_field
                if (raw.get("ok") is True and raw.get("status") == "completed"
                        and source.get("ok") is not False and not raw.get("requires_reconciliation")):
                    found, resolved = _result_path_state(raw["structured_content"], structured_field(path))
                    if found:
                        return copy.deepcopy(resolved)
                if strict:
                    raise OutputReferenceResolutionError(f"MCP producer did not supply {path!r}.")
                return None
            if isinstance(raw, dict) and raw.get("operation") and raw.get("host") and "result" in raw:
                if (raw.get("ok") is True and raw.get("status") == "completed" and source.get("ok") is not False
                        and not raw.get("requires_reconciliation")):
                    if path == "$":
                        return copy.deepcopy(raw["result"])
                    found, resolved = _result_path_state(raw["result"], path.removeprefix("result."))
                    if found:
                        return copy.deepcopy(resolved)
                if strict:
                    raise OutputReferenceResolutionError(
                        f"Dependency output `{path}` was not produced by action `{value.get('from_action')}`."
                    )
                return None
            if strict and (not isinstance(raw, dict) or raw.get("requires_reconciliation")
                           or raw.get("ok") is False or source.get("ok") is False):
                raise OutputReferenceResolutionError(f"Unavailable producer for {path!r}.")
            # A short path is compatible with legacy result envelopes only
            # when it has a single meaning. Never select by traversal order.
            queue = [raw if strict else source]
            matches = []
            visited: set[int] = set()
            while queue:
                candidate = queue.pop(0)
                identity = id(candidate)
                if identity in visited:
                    continue
                visited.add(identity)
                found, resolved = _result_path_state(candidate, path)
                if found:
                    if not strict:
                        return copy.deepcopy(resolved)
                    matches.append(resolved)
                if isinstance(candidate, dict):
                    for envelope in (
                        "result", "raw_result", "data", "structured_data", "python_result"
                    ):
                        nested = candidate.get(envelope)
                        if isinstance(nested, (dict, list)):
                            queue.append(nested)
            if matches:
                if any(not _outcome_equal(matches[0], other) for other in matches[1:]):
                    raise OutputReferenceResolutionError(
                        f"Ambiguous producer output {path!r}. Use the explicit envelope path.")
                return copy.deepcopy(matches[0])
            if strict:
                raise OutputReferenceResolutionError(
                    f"Dependency output `{path}` was not produced by action "
                    f"`{value.get('from_action')}`."
                )
            return None
        return {
            key: resolve_output_references(item, results, strict=strict)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [resolve_output_references(item, results, strict=strict) for item in value]
    return value


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _text_from(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _truthy_result(value: Any) -> bool:
    if isinstance(value, dict):
        if "ok" in value:
            return bool(value.get("ok"))
        if "valid" in value:
            return bool(value.get("valid"))
        if "passed" in value:
            return bool(value.get("passed"))
    return bool(value)


def _validation_passed(check: dict[str, Any]) -> bool:
    """A check needs an explicit pass and no contradictory failure signals."""
    flags = [check[key] for key in ("passed", "valid", "ok") if key in check]
    return (bool(flags) and all(flag is True for flag in flags)
            and not check.get("error") and not check.get("errors"))


def _infer_action_success(raw: dict[str, Any]) -> bool:
    from .execution_contracts import receipt_problem
    return not receipt_problem(raw)


def _contains_failure_text(text: str) -> bool:
    return bool(re.search(r"\b(error|exception|traceback|failed|failure|permission denied|not found|missing|invalid)\b", text or "", re.IGNORECASE))


def _collect_error_text(value: Any, *, depth: int = 0) -> str:
    if depth > 5 or value is None:
        return ""
    if isinstance(value, str):
        if value.lstrip().startswith(("{","[",'"')):
            try:
                decoded = json.loads(value)
            except (TypeError,ValueError):
                pass
            else:
                if decoded != value:
                    return _collect_error_text(decoded,depth=depth+1)
        return value if _contains_failure_text(value) else ""
    if isinstance(value, dict):
        if value.get("ok") is False:
            return str(value.get("error") or value.get("errors") or "Nested host operation reported failure")
        parts: list[str] = []
        for key in (
            "stderr",
            "error",
            "errors",
            "traceback",
            "raw_result",
            "raw",
            "output",
            "result",
            "data",
            "python_runner",
            "python_stderr",
        ):
            if key in value:
                text = _collect_error_text(value.get(key), depth=depth + 1)
                if text:
                    parts.append(text)
        return "\n".join(parts)
    if isinstance(value, (list, tuple)):
        return "\n".join(text for item in value if (text := _collect_error_text(item, depth=depth + 1)))
    return ""
