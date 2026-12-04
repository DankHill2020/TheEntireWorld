"""Truthful runtime-platform readiness without treating planned targets as shipped."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
from typing import Any

from tech_connector.game_engine.assets.build_profile_service import (
    BUILD_PLATFORM_TARGETS,
    SUPPORTED_BUILD_PLATFORMS,
)
from tech_connector.game_engine.runtime.tc_player_build_service import (
    runtime_platform_capabilities,
    validate_player_package,
    validate_windowed_player,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    playable_project_source_fingerprint,
)


SCHEMA = "tech_connector.runtime_platform_matrix_readiness.v2"
UNREAL_REFERENCE_TARGETS = (
    "windows", "linux", "macos", "android", "ios", "web",
    "xbox_series_xs", "ps5", "openxr", "handheld_ar",
)


def assess_runtime_platform_matrix(
    output_directory: str | Path, *, package_directory: str | Path | None = None,
    android_runtime_qualification: str | Path | None = None,
    android_aab_qualification: str | Path | None = None,
    web_runtime_qualification: str | Path | None = None,
    web_browser_matrix_qualification: str | Path | None = None,
    windows_renderer_qualification: str | Path | None = None,
    frames: int = 60,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Inspect every reference target and execute a package for the current host."""

    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    capabilities = runtime_platform_capabilities()
    capability_rows = dict(capabilities.get("targets") or {})
    declared_supported = set(SUPPORTED_BUILD_PLATFORMS)
    selectable = set(BUILD_PLATFORM_TARGETS)
    host_system = platform.system()
    host_target = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}.get(host_system, "")
    host_validation: dict[str, Any] = {}
    package = Path(package_directory).expanduser().resolve() if package_directory is not None else None
    android_qualification_path = (
        Path(android_runtime_qualification).expanduser().resolve()
        if android_runtime_qualification is not None else None
    )
    android_qualification: dict[str, Any] = {}
    if android_qualification_path is not None:
        try:
            loaded = json.loads(android_qualification_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                android_qualification = loaded
        except (OSError, json.JSONDecodeError):
            pass
    android_claims = dict(android_qualification.get("claims") or {})
    android_aab_path = (
        Path(android_aab_qualification).expanduser().resolve()
        if android_aab_qualification is not None else None
    )
    android_aab: dict[str, Any] = {}
    if android_aab_path is not None:
        try:
            loaded_aab = json.loads(android_aab_path.read_text(encoding="utf-8"))
            if isinstance(loaded_aab, dict):
                android_aab = loaded_aab
        except (OSError, json.JSONDecodeError):
            pass
    android_aab_claims = dict(android_aab.get("claims") or {})
    android_aab_qualified = bool(
        android_aab.get("schema") == "tech_connector.android_aab_deployment_qualification.v1"
        and str(android_aab.get("status") or "").startswith("passed_")
        and android_aab_claims.get("android_app_bundle_qualified") is True
        and android_aab_claims.get("aab_deployment_qualified") is True
    )
    android_executed = bool(
        android_qualification.get("schema") in {
            "tech_connector.android_runtime_qualification.v1",
            "tech_connector.android_apk_lifecycle_qualification.v1",
        }
        and str(android_qualification.get("status") or "").startswith("passed_")
        and android_claims.get("executed_in_android") is True
        and (
            android_claims.get("headless_runtime_qualified") is True
            or android_claims.get("runtime_qualified") is True
        )
    )
    web_qualification_path = (
        Path(web_runtime_qualification).expanduser().resolve()
        if web_runtime_qualification is not None else None
    )
    web_qualification: dict[str, Any] = {}
    if web_qualification_path is not None:
        try:
            loaded_web = json.loads(web_qualification_path.read_text(encoding="utf-8"))
            if isinstance(loaded_web, dict):
                web_qualification = loaded_web
        except (OSError, json.JSONDecodeError):
            pass
    web_claims = dict(web_qualification.get("claims") or {})
    web_executed = bool(
        web_qualification.get("schema") == "tech_connector.web_runtime_qualification.v1"
        and str(web_qualification.get("status") or "").startswith("passed_")
        and web_claims.get("webassembly_package_qualified") is True
        and web_claims.get("browser_runtime_qualified") is True
        and web_claims.get("webgl2_renderer_qualified") is True
        and web_claims.get("pointer_input_qualified") is True
    )
    web_matrix_path = (
        Path(web_browser_matrix_qualification).expanduser().resolve()
        if web_browser_matrix_qualification is not None else None
    )
    web_matrix: dict[str, Any] = {}
    if web_matrix_path is not None:
        try:
            loaded_matrix = json.loads(web_matrix_path.read_text(encoding="utf-8"))
            if isinstance(loaded_matrix, dict):
                web_matrix = loaded_matrix
        except (OSError, json.JSONDecodeError):
            pass
    web_matrix_claims = dict(web_matrix.get("claims") or {})
    web_matrix_qualified = bool(
        web_matrix.get("schema") == "tech_connector.web_browser_matrix_qualification.v1"
        and str(web_matrix.get("status") or "").startswith("passed_")
        and web_matrix_claims.get("browser_matrix_qualified") is True
        and web_matrix_claims.get("cross_engine_browser_matrix_qualified") is True
    )
    windows_renderer_path = (
        Path(windows_renderer_qualification).expanduser().resolve()
        if windows_renderer_qualification is not None else None
    )
    windows_renderer: dict[str, Any] = {}
    if windows_renderer_path is not None:
        try:
            loaded_renderer = json.loads(windows_renderer_path.read_text(encoding="utf-8"))
            if isinstance(loaded_renderer, dict):
                windows_renderer = loaded_renderer
        except (OSError, json.JSONDecodeError):
            pass
    qualified_windows_backend = str(windows_renderer.get("renderer_backend") or "").casefold()
    windows_renderer_receipt_valid = bool(
        windows_renderer.get("schema") == "tech_connector.renderer_visibility_qualification.v1"
        and windows_renderer.get("qualified") is True
        and windows_renderer.get("status") == "passed"
        and qualified_windows_backend in {"d3d11", "d3d12"}
        and dict(windows_renderer.get("checks") or {}).get("requested_backend_executed") is True
    )
    if package is not None:
        try:
            headless = validate_player_package(package, frames=max(2, int(frames)))
            host_capability = dict(capability_rows.get(host_target) or {})
            windowed = (
                validate_windowed_player(
                    package, frames=max(30, int(frames)), timeout=120, scripted_input=True,
                )
                if host_capability.get("windowed_player") else {}
            )
            host_validation = {"target": host_target, "headless": headless, "windowed": windowed}
        except Exception as exc:
            host_validation = {"target": host_target, "error": f"{type(exc).__name__}: {exc}"}
    rows: list[dict[str, Any]] = []
    for target in UNREAL_REFERENCE_TARGETS:
        capability = dict(capability_rows.get(target) or {})
        declared = target in declared_supported
        headless_qualified = bool(
            target == host_target and package is not None
            and dict(host_validation.get("headless") or {}).get("status") == "passed"
        )
        if target == "android":
            headless_qualified = android_executed
        windowed_qualified = bool(
            headless_qualified and capability.get("windowed_player")
            and dict(host_validation.get("windowed") or {}).get("status") == "passed"
        )
        if target == "android":
            windowed_qualified = bool(
                headless_qualified
                and android_claims.get("application_lifecycle_qualified") is True
                and android_claims.get("renderer_qualified") is True
            )
        if target == "web":
            windowed_qualified = web_executed
        qualified = bool(
            headless_qualified and windowed_qualified
            and (
                target != "android"
                or (
                    android_claims.get("physical_device_qualified") is True
                    and android_claims.get("application_lifecycle_qualified") is True
                    and android_claims.get("renderer_qualified") is True
                )
            )
        )
        if target == "web":
            qualified = bool(
                web_executed
                and web_claims.get("graphics_hardware_qualified") is True
                and web_claims.get("web_audio_qualified") is True
                and web_claims.get("browser_storage_qualified") is True
                and web_matrix_qualified
            )
        emulator_headless = bool(
            target == "android" and headless_qualified
            and android_claims.get("emulator_qualified") is True
        )
        emulator_application = bool(
            emulator_headless
            and android_claims.get("installable_apk_qualified") is True
            and android_claims.get("application_lifecycle_qualified") is True
        )
        emulator_renderer = bool(
            emulator_application and android_claims.get("renderer_qualified") is True
        )
        emulator_touch = bool(
            emulator_renderer and android_claims.get("touch_input_qualified") is True
        )
        emulator_mobile_runtime = bool(
            emulator_touch
            and android_claims.get("scoped_storage_qualified") is True
            and android_claims.get("mobile_audio_qualified") is True
        )
        emulator_store_format = bool(
            emulator_mobile_runtime and android_aab_qualified
            and android_aab_claims.get("emulator_qualified") is True
        )
        requirements = list(capability.get("requirements") or ())
        if target == "web" and web_executed:
            closed_web_requirements = set()
            if web_claims.get("web_audio_qualified") is True:
                closed_web_requirements.add("web audio qualification")
            if web_claims.get("browser_storage_qualified") is True:
                closed_web_requirements.add("persistent browser storage qualification")
            if web_claims.get("graphics_hardware_qualified") is True:
                closed_web_requirements.add("hardware graphics qualification")
            if web_matrix_qualified:
                closed_web_requirements.add("browser-matrix qualification")
            requirements = [item for item in requirements if item not in closed_web_requirements]
        rows.append({
            "target": target, "selectable_build_profile": target in selectable,
            "declared_supported": declared,
            "package_builder": bool(capability.get("package_builder")),
            "windowed_player": bool(capability.get("windowed_player")),
            "headless_player": bool(capability.get("headless_player")),
            "renderer": str(capability.get("renderer") or "none"),
            "headless_qualified_on_host": headless_qualified,
            "windowed_qualified_on_host": windowed_qualified,
            "qualified_on_hardware": qualified,
            "emulator_headless_qualified": emulator_headless,
            "installable_apk_qualified": bool(
                target == "android" and android_claims.get("installable_apk_qualified") is True
            ),
            "application_lifecycle_qualified": bool(
                target == "android" and android_claims.get("application_lifecycle_qualified") is True
            ),
            "renderer_qualified": bool(
                (target == "windows" and windowed_qualified)
                or (target == "android" and android_claims.get("renderer_qualified") is True)
            ),
            "qualified_renderer_backends": (
                sorted({"d3d11", qualified_windows_backend})
                if target == "windows" and windowed_qualified and windows_renderer_receipt_valid
                else ["d3d11"] if target == "windows" and windowed_qualified
                else []
            ),
            "touch_input_qualified": bool(
                target == "android" and android_claims.get("touch_input_qualified") is True
            ),
            "scoped_storage_qualified": bool(
                target == "android" and android_claims.get("scoped_storage_qualified") is True
            ),
            "mobile_audio_qualified": bool(
                target == "android" and android_claims.get("mobile_audio_qualified") is True
            ),
            "android_app_bundle_qualified": bool(target == "android" and android_aab_qualified),
            "browser_runtime_qualified": bool(target == "web" and web_executed),
            "webgl2_renderer_qualified": bool(
                target == "web" and web_claims.get("webgl2_renderer_qualified") is True
            ),
            "pointer_input_qualified": bool(
                target == "web" and web_claims.get("pointer_input_qualified") is True
            ),
            "web_audio_qualified": bool(
                target == "web" and web_claims.get("web_audio_qualified") is True
            ),
            "browser_storage_qualified": bool(
                target == "web" and web_claims.get("browser_storage_qualified") is True
            ),
            "graphics_hardware_qualified": bool(
                target == "web" and web_claims.get("graphics_hardware_qualified") is True
            ),
            "browser_matrix_qualified": bool(target == "web" and web_matrix_qualified),
            "status": (
                "qualified" if qualified else
                "chromium_hardware_runtime_qualified" if (
                    target == "web" and web_executed
                    and web_claims.get("graphics_hardware_qualified") is True
                    and web_claims.get("web_audio_qualified") is True
                    and web_claims.get("browser_storage_qualified") is True
                ) else
                "chromium_software_qualified" if target == "web" and web_executed else
                "emulator_store_format_qualified" if emulator_store_format else
                "emulator_mobile_runtime_qualified" if emulator_mobile_runtime else
                "emulator_touch_renderer_qualified" if emulator_touch else
                "emulator_renderer_qualified" if emulator_renderer else
                "emulator_application_qualified" if emulator_application else
                "emulator_headless_qualified" if emulator_headless else
                "headless_qualified" if headless_qualified else
                "not_qualified"
            ),
            "requirements": requirements,
        })
    reference_targets = set(UNREAL_REFERENCE_TARGETS)
    checks = {
        "all_reference_targets_reported": {row["target"] for row in rows} == set(UNREAL_REFERENCE_TARGETS),
        "supported_claims_have_builders": all(
            row["package_builder"] for row in rows if row["declared_supported"]
        ),
        "unavailable_targets_not_claimed_supported": all(
            not row["declared_supported"] for row in rows if not row["package_builder"]
        ),
        "windows_package_executed": "windows" not in reference_targets or any(
            row["target"] == "windows" and row["qualified_on_hardware"] for row in rows
        ),
        "current_host_package_executed": any(
            row["target"] == host_target and row["headless_qualified_on_host"] for row in rows
        ),
        "android_runtime_executed": "android" not in reference_targets or android_executed,
        "android_app_bundle_deployed": "android" not in reference_targets or android_aab_qualified,
        "web_runtime_executed": "web" not in reference_targets or web_executed,
        "full_reference_hardware_matrix": all(row["qualified_on_hardware"] for row in rows),
    }
    passed = all(checks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    source_root = Path(__file__).resolve().parents[3]
    source_fingerprint = playable_project_source_fingerprint(source_root)
    report_path = output / "runtime_platform_matrix_readiness.json"
    report = {
        "schema": SCHEMA,
        "gate_id": "runtime.platforms",
        "benchmark_id": "unreal-5.8-full-runtime-platform-hardware-matrix-v1",
        "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "partial",
        "verified_at": verified_at,
        "source_fingerprint": source_fingerprint,
        "host": {
            "system": host_system, "target": host_target, "release": platform.release(),
            "machine": platform.machine(),
        },
        "checks": checks, "targets": rows,
        "host_validation": host_validation,
        "android_runtime_qualification": {
            "path": str(android_qualification_path) if android_qualification_path else "",
            "status": android_qualification.get("status", "missing"),
            "claims": android_claims,
        },
        "android_aab_qualification": {
            "path": str(android_aab_path) if android_aab_path else "",
            "status": android_aab.get("status", "missing"),
            "claims": android_aab_claims,
        },
        "web_runtime_qualification": {
            "path": str(web_qualification_path) if web_qualification_path else "",
            "status": web_qualification.get("status", "missing"),
            "claims": web_claims,
        },
        "web_browser_matrix_qualification": {
            "path": str(web_matrix_path) if web_matrix_path else "",
            "status": web_matrix.get("status", "missing"),
            "claims": web_matrix_claims,
        },
        "windows_renderer_qualification": {
            "path": str(windows_renderer_path) if windows_renderer_path else "",
            "status": windows_renderer.get("status", "missing"),
            "backend": qualified_windows_backend,
            "valid": windows_renderer_receipt_valid,
        },
        # Compatibility for consumers of the v1 Windows-only receipt.
        "windows_validation": host_validation if host_target == "windows" else {},
        "runtime_platform_gate_ready": passed,
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    captured_inputs = output / "inputs"
    captured_artifacts: list[str] = []
    for label, source_path in (
        ("android_runtime", android_qualification_path),
        ("android_aab", android_aab_path),
        ("web_runtime", web_qualification_path),
        ("web_browser_matrix", web_matrix_path),
        ("windows_renderer", windows_renderer_path),
    ):
        if source_path is None or not source_path.is_file():
            continue
        captured_inputs.mkdir(parents=True, exist_ok=True)
        destination = captured_inputs / f"{label}.json"
        if source_path != destination:
            shutil.copy2(source_path, destination)
        captured_artifacts.append(str(destination))
    receipt_path = output / "runtime.platforms.json"
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "runtime.platforms",
        "status": "passed" if passed else "failed",
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "source_fingerprint": source_fingerprint,
        "metrics": {
            "qualified_target_count": sum(row["qualified_on_hardware"] for row in rows),
            "reference_target_count": len(rows),
            "qualified_targets": [row["target"] for row in rows if row["qualified_on_hardware"]],
        },
        "artifacts": [str(report_path), *captured_artifacts],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        **report, "receipt": receipt, "receipt_path": str(receipt_path),
        "captured_artifacts": captured_artifacts,
    }


__all__ = ["SCHEMA", "UNREAL_REFERENCE_TARGETS", "assess_runtime_platform_matrix"]
