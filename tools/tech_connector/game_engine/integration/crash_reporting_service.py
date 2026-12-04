"""Privacy-bounded local crash reports and deterministic symbol inventories."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
from typing import Any, Mapping, Sequence
from uuid import uuid4

from tech_connector.game_engine.runtime.tc_temporal_debug_service import TemporalDebugRecorder


CRASH_REPORT_SCHEMA = "tech_connector.crash_report.v1"
SYMBOL_MANIFEST_SCHEMA = "tech_connector.symbol_manifest.v1"
QUALIFICATION_SCHEMA = "tech_connector.crash_reporting_qualification.v1"
_SENSITIVE_KEY = re.compile(r"(?:authorization|cookie|password|secret|token|api[_-]?key|session[_-]?key)", re.I)
_SENSITIVE_TEXT = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)((?:api[_-]?key|password|secret|token)\s*[:=]\s*)[^\s,;]+"),
    re.compile(r"(?i)([A-Z]:\\Users\\)[^\\\s]+"),
)
_SYMBOL_SUFFIXES = frozenset({".pdb", ".map", ".sym", ".dbg", ".dwarf"})


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _redact_text(value: str) -> str:
    result = str(value)[:16_000]
    for pattern in _SENSITIVE_TEXT:
        result = pattern.sub(lambda match: match.group(1) + "[REDACTED]", result)
    return result


def _sanitize(value: Any, *, depth: int = 0) -> Any:
    if depth >= 6:
        return "<depth-limit>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:100]:
            name = str(key)[:160]
            result[name] = "[REDACTED]" if _SENSITIVE_KEY.search(name) else _sanitize(item, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [_sanitize(item, depth=depth + 1) for item in list(value)[:200]]
    return _redact_text(repr(value))


def write_local_crash_report(
    output_directory: str | Path, *, exception_type: str, message: str,
    traceback_text: str = "", app_version: str = "", build_id: str = "",
    context: Mapping[str, Any] | None = None,
    temporal_recorder: TemporalDebugRecorder | None = None,
    breadcrumb_limit: int = 200,
) -> dict[str, Any]:
    """Write a local report only; uploading requires a separate explicit action."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    report_id = uuid4().hex
    breadcrumbs = []
    if temporal_recorder is not None:
        breadcrumbs = temporal_recorder.query(limit=max(1, min(1000, int(breadcrumb_limit))))
    report = {
        "schema": CRASH_REPORT_SCHEMA,
        "report_id": report_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "app_version": str(app_version or ""),
        "build_id": str(build_id or ""),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "exception": {
            "type": str(exception_type or "RuntimeError")[:256],
            "message": _redact_text(message),
            "traceback": _redact_text(traceback_text),
        },
        "context": _sanitize(dict(context or {})),
        "breadcrumbs": _sanitize(breadcrumbs),
        "upload": {"attempted": False, "requires_explicit_consent": True},
    }
    target = output / f"crash-{report_id}.json"
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return {
        "status": "captured",
        "report_id": report_id,
        "path": str(target),
        "breadcrumb_count": len(breadcrumbs),
        "upload_attempted": False,
    }


def create_symbol_manifest(
    build_directory: str | Path, output_path: str | Path, *,
    product_id: str, version: str, build_id: str,
    symbol_suffixes: Sequence[str] = tuple(sorted(_SYMBOL_SUFFIXES)),
) -> dict[str, Any]:
    """Hash debug symbols into a portable manifest without uploading them."""

    build = Path(build_directory).expanduser().resolve()
    target = Path(output_path).expanduser().resolve()
    if not build.is_dir():
        raise FileNotFoundError(f"Build directory does not exist: {build}")
    suffixes = {str(value).casefold() for value in symbol_suffixes if str(value).startswith(".")}
    rows: list[dict[str, Any]] = []
    for path in sorted(build.rglob("*"), key=lambda item: str(item).casefold()):
        if path.is_symlink():
            raise ValueError(f"Symbol inventories cannot contain symbolic links: {path}")
        if not path.is_file() or path.resolve() == target or path.suffix.casefold() not in suffixes:
            continue
        rows.append({
            "path": path.relative_to(build).as_posix(),
            "size": path.stat().st_size,
            "sha256": _sha256(path),
        })
    manifest = {
        "schema": SYMBOL_MANIFEST_SCHEMA,
        "product_id": str(product_id or ""),
        "version": str(version or ""),
        "build_id": str(build_id or ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "symbol_count": len(rows),
        "symbols": rows,
        "upload": {"attempted": False, "requires_explicit_destination": True},
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**manifest, "manifest_path": str(target)}


def qualify_crash_reporting_runtime(output_directory: str | Path) -> dict[str, Any]:
    """Qualify privacy redaction, temporal breadcrumbs, and symbol hashing locally."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    recorder = TemporalDebugRecorder()
    recorder.record(
        frame=18, subsystem="gameplay_graph", event_type="node_executed", name="ApplyDamage",
        correlation_id="crash-qualification", payload={"duration_ms": 0.4},
    )
    crash = write_local_crash_report(
        output / "crashes", exception_type="RuntimeError",
        message="failed token=should-not-leak",
        traceback_text=r"C:\Users\ExampleUser\Project\game.py: password=hunter2",
        app_version="1.2.3", build_id="qualification-build",
        context={"api_key": "also-secret", "level": "Arena"},
        temporal_recorder=recorder,
    )
    build = output / "build"
    build.mkdir(exist_ok=True)
    (build / "player.pdb").write_bytes(b"qualification-symbols")
    symbols = create_symbol_manifest(
        build, output / "symbols.json", product_id="qualification-game",
        version="1.2.3", build_id="qualification-build",
    )
    crash_text = Path(crash["path"]).read_text(encoding="utf-8")
    symbol_payload = json.loads(Path(symbols["manifest_path"]).read_text(encoding="utf-8"))
    checks = {
        "crash_report_written": Path(crash["path"]).is_file(),
        "sensitive_values_redacted": all(
            value not in crash_text for value in ("should-not-leak", "hunter2", "also-secret", "ExampleUser")
        ),
        "temporal_breadcrumbs_included": crash["breadcrumb_count"] == 1,
        "upload_not_implicit": crash["upload_attempted"] is False,
        "symbol_manifest_content_bound": (
            symbols["symbol_count"] == 1
            and symbol_payload["symbols"][0]["sha256"] == hashlib.sha256(b"qualification-symbols").hexdigest()
        ),
        "symbol_upload_not_implicit": symbols["upload"]["attempted"] is False,
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": QUALIFICATION_SCHEMA,
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "crash_report": crash["path"],
        "symbol_manifest": symbols["manifest_path"],
    }
    report = output / "crash_reporting_qualification.json"
    receipt["report"] = str(report)
    report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


__all__ = [
    "CRASH_REPORT_SCHEMA",
    "QUALIFICATION_SCHEMA",
    "SYMBOL_MANIFEST_SCHEMA",
    "create_symbol_manifest",
    "qualify_crash_reporting_runtime",
    "write_local_crash_report",
]
