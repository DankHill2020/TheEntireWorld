from __future__ import annotations

"""Native, reproducible qualification for the default playable-project slice."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import shutil
import time
from typing import Any, Mapping

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.game_template_service import available_game_templates
from tech_connector.game_engine.runtime.tc_player_build_service import (
    build_windows_player,
    compile_tcscene_for_runtime,
    validate_player_package,
    validate_windowed_player,
)


PLAYABLE_PROJECT_QUALIFICATION_SCHEMA = "tech_connector.playable_project_qualification.v3"
DEFAULT_MAX_AGE_SECONDS = 7.0 * 24.0 * 60.0 * 60.0
DEFAULT_BUDGETS_MS = {
    "frame_p95": 16.667, "graph_p95": 4.0, "physics_p95": 4.0, "gpu_p95": 16.667,
}


def qualify_playable_project(
    source_root: str | Path,
    output_root: str | Path,
    player_executable: str | Path,
    *,
    frames: int = 120,
    budgets_ms: Mapping[str, float] | None = None,
    resume: bool = True,
) -> dict[str, Any]:
    """Generate, package, and execute every catalog template through the native player.

    XR and AR rows qualify their explicit desktop fallback only. Their device-backed
    runtime remains separately pending and is reported on each row.
    """

    source = Path(source_root).expanduser().resolve()
    output = Path(output_root).expanduser().resolve()
    player = Path(player_executable).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    provenance = native_player_binary_provenance(source, player)
    if not provenance["valid"]:
        raise ValueError(
            "Playable-project qualification requires a player built from the current native source: "
            + ", ".join(provenance["gates"])
        )
    budgets = dict(DEFAULT_BUDGETS_MS); budgets.update({str(key): float(value) for key, value in dict(budgets_ms or {}).items()})
    variants = list(available_game_templates())
    report = output / "playable_project_qualification.json"
    source_fingerprint = playable_project_source_fingerprint(source)
    run_id = f"run-{time.time_ns()}"
    rows: list[dict[str, Any]] = []
    if resume:
        prior = load_playable_project_qualification(report)
        resumed = _resumable_rows(
            prior, variants, player, frames, budgets, source_fingerprint,
        )
        if resumed is not None:
            run_id = str(prior["run_id"])
            rows = resumed
    runs_root = output / "runs"
    _prune_stale_run_directories(runs_root, keep_run_id=run_id)
    run_root = runs_root / run_id
    for variant in variants[len(rows):]:
        rows.append(_qualify_template_variant(variant, run_root, player, frames, budgets))
        _write_qualification_report(report, _qualification_receipt(
            source, player, run_id, frames, budgets, rows, len(variants), source_fingerprint,
            provenance, complete=False,
        ))
    receipt = _qualification_receipt(
        source, player, run_id, frames, budgets, rows, len(variants), source_fingerprint,
        provenance, complete=True,
    )
    _write_qualification_report(report, receipt)
    return receipt | {"report": str(report)}


def _prune_stale_run_directories(runs_root: Path, *, keep_run_id: str) -> None:
    """Bound generated qualification data to the active resumable run.

    The final receipt is stored outside ``runs_root``.  Older run directories
    contain copied workspaces and packaged players only, and can otherwise grow
    by gigabytes on every qualification pass.
    """

    if not runs_root.is_dir():
        return
    resolved_root = runs_root.resolve()
    for candidate in runs_root.iterdir():
        if not candidate.is_dir() or candidate.name == keep_run_id:
            continue
        resolved_candidate = candidate.resolve()
        if resolved_candidate.parent != resolved_root:
            raise RuntimeError(
                f"Refusing to prune qualification data outside {resolved_root}: "
                f"{resolved_candidate}"
            )
        shutil.rmtree(resolved_candidate)


def _resumable_rows(
    receipt: Mapping[str, Any], variants: list[Mapping[str, Any]], player: Path,
    frames: int, budgets: Mapping[str, float], source_fingerprint: str,
) -> list[dict[str, Any]] | None:
    """Return the verified completed prefix from an interrupted matrix run."""
    if (
        receipt.get("schema") != PLAYABLE_PROJECT_QUALIFICATION_SCHEMA
        or receipt.get("status") != "running"
        or str(receipt.get("source_fingerprint") or "") != source_fingerprint
        or str(receipt.get("player_executable") or "") != str(player)
        or str(receipt.get("player_sha256") or "") != _file_hash(player)
        or int(receipt.get("frames") or 0) != max(2, int(frames))
        or dict(receipt.get("budgets_ms") or {}) != dict(budgets)
        or int(receipt.get("total_variants") or 0) != len(variants)
    ):
        return None
    rows = [dict(row) for row in receipt.get("variants") or () if isinstance(row, Mapping)]
    expected_prefix = [str(variant["qualified_id"]) for variant in variants[:len(rows)]]
    observed_prefix = [str(row.get("qualified_id") or "") for row in rows]
    if len(rows) >= len(variants) or observed_prefix != expected_prefix:
        return None
    return rows


def _qualification_receipt(
    source: Path, player: Path, run_id: str, frames: int, budgets: Mapping[str, float],
    rows: list[dict[str, Any]], total: int, source_fingerprint: str,
    player_provenance: Mapping[str, Any], *, complete: bool,
) -> dict[str, Any]:
    qualified_asset_types = sorted({
        type_id for row in rows if row["status"] == "passed" for type_id in row.get("created_asset_types") or ()
    })
    matrix_passed = complete and len(rows) == total and all(row["status"] == "passed" for row in rows)
    return {
        "schema": PLAYABLE_PROJECT_QUALIFICATION_SCHEMA,
        "status": "passed" if matrix_passed else ("blocked" if complete else "running"),
        "matrix_status": "passed" if matrix_passed else ("blocked" if complete else "running"),
        "completed_variants": len(rows), "total_variants": total,
        "device_runtime_parity": False,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "source_fingerprint": source_fingerprint,
        "player_executable": str(player),
        "player_sha256": _file_hash(player),
        "player_provenance": dict(player_provenance),
        "platform": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
        "frames": max(2, int(frames)),
        "budgets_ms": budgets,
        "qualified_asset_types": qualified_asset_types,
        "variants": rows,
    }


def _write_qualification_report(report: Path, receipt: Mapping[str, Any]) -> None:
    temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(report)


def _qualify_template_variant(
    variant: Mapping[str, Any], run_root: Path, player: Path, frames: int,
    budgets: Mapping[str, float],
) -> dict[str, Any]:
    qualified_id = str(variant["qualified_id"])
    slug = qualified_id.replace("/", "_")
    workspace = run_root / "workspaces" / slug
    package = run_root / "packages" / slug
    # A bounded qualification process may stop between project creation and
    # receipt persistence.  Re-running that one row must start from a clean
    # generated workspace instead of reporting the interrupted project as a
    # duplicate template failure.
    for generated_root in (workspace, package):
        if generated_root.exists():
            shutil.rmtree(generated_root)
    started = time.perf_counter()
    device_runtime_pending = str(variant["template_id"]) in {"virtual_reality", "handheld_ar"}
    requires_character_render = str(variant["template_id"]) not in {
        "blank", "vehicle", "virtual_reality", "handheld_ar",
    }
    checks = {
        "template_valid": False, "asset_cook": False, "cook_dependency_closure": False,
        "deterministic_compile": False, "asset_integrity": False, "native_runtime": False,
        "windowed_d3d11": False, "starter_character_rendered": False,
        "frame_budget": False, "graph_budget": False, "physics_budget": False,
        "gpu_budget": False,
    }
    row: dict[str, Any] = {
        "qualified_id": qualified_id, "maturity": str(variant.get("maturity") or ""),
        "device_runtime_pending": device_runtime_pending,
        "qualified_runtime": "desktop_fallback" if device_runtime_pending else "native",
        "status": "blocked", "checks": checks, "created_asset_count": 0,
        "created_asset_types": [], "cook_manifest_sha256": "", "packaged_asset_count": 0,
        "entities": 0, "graph_operations": 0, "manifest_sha256": "",
        "profile_summary": {}, "graphical_profile_summary": {}, "graphical_screenshot": "",
        "graphical_error": "", "failure_stage": "generate", "failure": "",
    }
    stage = "generate"
    try:
        api = TCEditorAPI(workspace)
        receipt = api.create_game_project_from_template(
            project_name="LaunchQualified", template_id=str(variant["template_id"]),
            variant_id=str(variant["variant_id"]),
        )
        issue_codes = {
            str(item.get("code") or "") for item in dict(receipt.get("validation") or {}).get("issues") or ()
            if isinstance(item, Mapping)
        }
        expected_pending_issues = {"template_native_runtime_pending"} if device_runtime_pending else set()
        checks["template_valid"] = bool(receipt.get("ready_to_play")) or issue_codes == expected_pending_issues
        level = api.database.asset(str(receipt["level_asset_id"]))
        if level is None:
            raise RuntimeError(f"Template {qualified_id} did not create its entry Level.")
        created_asset_ids = tuple(str(value) for value in receipt.get("created_asset_ids") or ())
        row["created_asset_count"] = len(created_asset_ids)
        row["created_asset_types"] = sorted({
            record.asset_type for asset_id in created_asset_ids
            if (record := api.database.asset(asset_id)) is not None
        })

        stage = "cook"
        cooked = api.cook(created_asset_ids)
        checks["asset_cook"] = cooked.artifact.path.is_file()
        checks["cook_dependency_closure"] = set(cooked.asset_ids) == set(created_asset_ids)
        row["cook_manifest_sha256"] = _file_hash(cooked.artifact.path)

        stage = "deterministic_compile"
        first = compile_tcscene_for_runtime(
            level.source_path, run_root / "determinism-a" / f"{slug}.tcruntime",
        )
        second = compile_tcscene_for_runtime(
            level.source_path, run_root / "determinism-b" / f"{slug}.tcruntime",
        )
        first_bytes = first.runtime_manifest.read_bytes()
        checks["deterministic_compile"] = first_bytes == second.runtime_manifest.read_bytes()
        row["manifest_sha256"] = hashlib.sha256(first_bytes).hexdigest()

        stage = "package"
        packaged = build_windows_player(level.source_path, package, player_executable=player)
        checks["asset_integrity"] = dict(packaged.validation.get("assets") or {}).get("status") == "passed"
        row["packaged_asset_count"] = int(
            dict(packaged.validation.get("assets") or {}).get("verified_count") or 0
        )
        row["entities"] = packaged.entities
        row["graph_operations"] = packaged.graph_operations

        stage = "native_runtime"
        runtime = validate_player_package(package, frames=max(2, int(frames)))
        checks["native_runtime"] = runtime.get("status") == "passed"
        profile = dict(runtime.get("profile_summary") or {})
        row["profile_summary"] = profile
        checks["frame_budget"] = float(dict(profile.get("frame") or {}).get("p95_ms") or 0.0) <= budgets["frame_p95"]
        checks["graph_budget"] = float(dict(profile.get("graph") or {}).get("p95_ms") or 0.0) <= budgets["graph_p95"]
        checks["physics_budget"] = float(dict(profile.get("physics") or {}).get("p95_ms") or 0.0) <= budgets["physics_p95"]

        stage = "windowed_d3d11"
        try:
            # Short GPU windows exaggerate one-off timestamp/readback stalls.
            # Sixty post-warmup samples are still quick enough for the template
            # matrix while producing a materially more stable p95 gate.
            graphical = validate_windowed_player(package, frames=max(60, int(frames)))
        except (OSError, RuntimeError, ValueError) as exc:
            graphical = {"status": "blocked", "profile_summary": {}, "screenshot": ""}
            row["graphical_error"] = str(exc)
        checks["windowed_d3d11"] = graphical.get("status") == "passed"
        checks["starter_character_rendered"] = (
            not requires_character_render or int(graphical.get("skinned_draws_min") or 0) > 0
        )
        row["graphical_profile_summary"] = graphical["profile_summary"]
        row["graphical_screenshot"] = graphical["screenshot"]
        gpu_work = dict(graphical["profile_summary"].get("gpu_work") or {})
        gpu_raw = dict(graphical["profile_summary"].get("gpu") or {})
        checks["gpu_budget"] = (
            checks["windowed_d3d11"] and
            float((gpu_work or gpu_raw).get("p95_ms") or 0.0)
            <= budgets["gpu_p95"]
        )
        row["status"] = "passed" if all(checks.values()) else "blocked"
        if row["status"] == "blocked" and row["graphical_error"]:
            row["failure_stage"] = stage
            row["failure"] = row["graphical_error"]
        else:
            row["failure_stage"] = ""
    except Exception as exc:
        row["failure_stage"] = stage
        row["failure"] = f"{type(exc).__name__}: {exc}"
    row["elapsed_seconds"] = round(time.perf_counter() - started, 6)
    return row


def validate_playable_project_qualification(
    source_root: str | Path,
    receipt: Mapping[str, Any] | None,
    *,
    max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS,
    source_fingerprint: str | None = None,
) -> dict[str, Any]:
    row = dict(receipt or {}); gates: list[str] = []
    if row.get("schema") != PLAYABLE_PROJECT_QUALIFICATION_SCHEMA: gates.append("schema")
    if row.get("status") != "passed": gates.append("status")
    variants = [dict(item) for item in row.get("variants") or () if isinstance(item, Mapping)]
    expected_ids = {str(item["qualified_id"]) for item in available_game_templates()}
    observed_ids = {str(item.get("qualified_id") or "") for item in variants}
    if observed_ids != expected_ids: gates.append("template_matrix_coverage")
    if not variants or any(
        item.get("status") != "passed"
        or dict(item.get("checks") or {}).get("native_runtime") is not True
        or dict(item.get("checks") or {}).get("windowed_d3d11") is not True
        or dict(item.get("checks") or {}).get("gpu_budget") is not True
        or dict(item.get("checks") or {}).get("starter_character_rendered") is not True
        for item in variants
    ): gates.append("template_matrix_execution")
    verified_at = _timestamp(row.get("verified_at"))
    now = datetime.now(timezone.utc).timestamp()
    if verified_at <= 0.0 or now - verified_at > max(0.0, float(max_age_seconds)): gates.append("freshness")
    expected_fingerprint = (
        playable_project_source_fingerprint(source_root)
        if source_fingerprint is None else source_fingerprint
    )
    if str(row.get("source_fingerprint") or "") != expected_fingerprint: gates.append("source_fingerprint")
    player = Path(str(row.get("player_executable") or ""))
    if not player.is_file() or str(row.get("player_sha256") or "") != _file_hash(player): gates.append("player_binary")
    provenance = native_player_binary_provenance(source_root, player)
    if not provenance["valid"]: gates.append("player_provenance")
    return {"valid": not gates, "gates": sorted(set(gates)), "age_seconds": max(0.0, now - verified_at) if verified_at > 0 else None,
            "source_fingerprint": expected_fingerprint, "player_provenance": provenance}


def load_playable_project_qualification(path: str | Path) -> dict[str, Any]:
    candidate = Path(path)
    if not candidate.is_file(): return {}
    try: value = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): return {}
    return dict(value) if isinstance(value, dict) else {}


def playable_project_source_fingerprint(source_root: str | Path) -> str:
    root = Path(source_root).expanduser().resolve(); digest = hashlib.sha256()
    digest.update(b"tech_connector.playable_project_source.v2\0")
    candidates: list[Path] = []
    # Hash only sources that can change generated template content, cooked
    # assets, the native player, or the qualification procedure. Scorecard,
    # cloud, prompt, and unrelated editor-UI changes must not invalidate a
    # successfully rendered runtime matrix.
    for relative in (
        "tech_connector/game_engine/assets",
        "tech_connector/game_engine/authoring",
        "tech_connector/game_engine/runtime",
        "tech_connector/game_engine/native",
    ):
        folder = root / relative
        if folder.is_dir():
            candidates.extend(
                path for path in folder.rglob("*")
                if path.is_file()
                and path.suffix.casefold() in {".py", ".cpp", ".h"}
                and ".tech_connector" not in path.parts
                and not (
                    relative.endswith("/native")
                    and "tests" in path.relative_to(folder).parts
                )
            )
    harness = root / "tech_connector" / "game_engine" / "integration" / "playable_project_qualification_service.py"
    if harness.is_file(): candidates.append(harness)
    cmake = root / "tech_connector" / "game_engine" / "native" / "CMakeLists.txt"
    if cmake.is_file(): candidates.append(cmake)
    for path in sorted(set(candidates), key=lambda value: value.as_posix().casefold()):
        # Git may materialize the same text as LF or CRLF depending on the
        # checkout platform. Fingerprints bind releases to source semantics,
        # so normalize line endings before hashing while preserving every
        # other byte exactly.
        content = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        digest.update(path.relative_to(root).as_posix().encode("utf-8")); digest.update(b"\0"); digest.update(content); digest.update(b"\0")
    return digest.hexdigest()


def native_player_binary_provenance(source_root: str | Path, player_executable: str | Path) -> dict[str, Any]:
    """Bind qualification to a player and runtime DLL newer than every native source input."""
    root = Path(source_root).expanduser().resolve()
    native = root / "tech_connector" / "game_engine" / "native"
    player = Path(player_executable).expanduser().resolve()
    runtime_dll = player.with_name("tc_graph_runtime.dll")
    candidates = sorted(
        (path for path in native.rglob("*") if path.is_file() and (
            path.suffix.casefold() in {".c", ".cpp", ".h", ".hpp"} or path.name == "CMakeLists.txt"
        ) and ".tech_connector" not in path.parts
        and "tests" not in path.relative_to(native).parts),
        key=lambda value: value.as_posix().casefold(),
    ) if native.is_dir() else []
    digest = hashlib.sha256(); newest_source_ns = 0; newest_runtime_source_ns = 0
    for path in candidates:
        digest.update(path.relative_to(native).as_posix().encode("utf-8")); digest.update(b"\0")
        digest.update(path.read_bytes()); digest.update(b"\0")
        newest_source_ns = max(newest_source_ns, path.stat().st_mtime_ns)
        relative = path.relative_to(native).as_posix().casefold()
        if relative.endswith(("src/tc_graph_runtime.cpp", "include/tc_graph_runtime.h")):
            newest_runtime_source_ns = max(newest_runtime_source_ns, path.stat().st_mtime_ns)
    gates: list[str] = []
    if candidates:
        if not player.is_file(): gates.append("player_missing")
        elif player.stat().st_mtime_ns < newest_source_ns: gates.append("player_older_than_native_source")
        if not runtime_dll.is_file(): gates.append("runtime_dll_missing")
        elif runtime_dll.stat().st_mtime_ns < newest_runtime_source_ns: gates.append("runtime_dll_older_than_native_source")
    return {
        "valid": not gates, "gates": gates, "native_source_sha256": digest.hexdigest(),
        "native_source_file_count": len(candidates), "newest_source_mtime_ns": newest_source_ns,
        "newest_runtime_source_mtime_ns": newest_runtime_source_ns,
        "player_mtime_ns": player.stat().st_mtime_ns if player.is_file() else 0,
        "runtime_dll": str(runtime_dll),
        "runtime_dll_mtime_ns": runtime_dll.stat().st_mtime_ns if runtime_dll.is_file() else 0,
    }


def _file_hash(path: Path) -> str:
    if not path.is_file(): return ""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
    return digest.hexdigest()


def _timestamp(value: Any) -> float:
    try: return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError): return 0.0


__all__ = [
    "DEFAULT_BUDGETS_MS", "DEFAULT_MAX_AGE_SECONDS", "PLAYABLE_PROJECT_QUALIFICATION_SCHEMA",
    "load_playable_project_qualification", "playable_project_source_fingerprint",
    "native_player_binary_provenance", "qualify_playable_project", "validate_playable_project_qualification",
]
