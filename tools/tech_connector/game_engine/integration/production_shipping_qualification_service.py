"""Fail-closed qualification for signed shipping, update, and rollback workflows."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from time import time_ns
from typing import Any, Sequence

from tech_connector.game_engine.integration.shipping_package_service import (
    apply_staged_shipping_update,
    create_shipping_package_manifest,
    rollback_shipping_update,
    stage_shipping_package_update,
    verify_shipping_package,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    prune_stale_qualification_runs,
)


SCHEMA = "tech_connector.production_shipping_qualification.v1"


def _copy_package(source: Path, destination: Path) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"Shipping package directory does not exist: {source}")
    shutil.copytree(source, destination, copy_function=shutil.copy2)


def qualify_production_shipping_parity(
    source_root: str | Path,
    output_directory: str | Path,
    installed_package: str | Path,
    candidate_package: str | Path,
    *,
    product_id: str,
    installed_version: str,
    candidate_version: str,
    require_authenticode: bool = True,
    trusted_signer_thumbprints: Sequence[str] = (),
    require_timestamp: bool = True,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Prove signed Windows packaging, staged activation, and rollback on copies."""

    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve()
    installed_source = Path(installed_package).expanduser().resolve()
    candidate_source = Path(candidate_package).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_name = f"shipping-{time_ns()}"; runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_name,))
    run_root = runs_root / run_name
    installed = run_root / "installed"
    candidate = run_root / "candidate"
    staging = run_root / "staging"
    rollback = run_root / "rollback"
    replaced = run_root / "replaced"
    run_root.mkdir(parents=True, exist_ok=False)

    checks: dict[str, bool] = {
        "source_root_exists": source.is_dir(),
        "installed_source_exists": installed_source.is_dir(),
        "candidate_source_exists": candidate_source.is_dir(),
        "authenticode_required": bool(require_authenticode),
        "publisher_identity_pinned": bool(tuple(trusted_signer_thumbprints)),
        "trusted_timestamp_required": bool(require_timestamp),
    }
    details: dict[str, Any] = {}
    try:
        _copy_package(installed_source, installed)
        _copy_package(candidate_source, candidate)
        installed_manifest = create_shipping_package_manifest(
            installed, product_id=product_id, version=installed_version,
        )
        candidate_manifest = create_shipping_package_manifest(
            candidate, product_id=product_id, version=candidate_version,
        )
        installed_verification = verify_shipping_package(
            installed, require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )
        candidate_verification = verify_shipping_package(
            candidate, require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )
        staged = stage_shipping_package_update(
            installed, candidate, staging,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        )
        applied = apply_staged_shipping_update(
            installed, staging, rollback,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        ) if staged.get("status") == "passed" else {"status": "failed", "error": "staging_failed"}
        rolled_back = rollback_shipping_update(
            installed, rollback, replaced,
            require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        ) if applied.get("status") == "passed" else {"status": "failed", "error": "activation_failed"}
        restored = verify_shipping_package(
            installed, require_authenticode=require_authenticode,
            trusted_signer_thumbprints=trusted_signer_thumbprints,
            require_timestamp=require_timestamp,
        ) if rolled_back.get("status") == "passed" else {"status": "failed"}
        signature_rows = {
            **dict(installed_verification.get("signature_status") or {}),
            **dict(candidate_verification.get("signature_status") or {}),
        }
        checks.update({
            "installed_manifest_content_bound": installed_verification.get("status") == "passed",
            "candidate_manifest_content_bound": candidate_verification.get("status") == "passed",
            "signed_windows_binaries_present": bool(signature_rows),
            "all_windows_binary_signatures_valid": bool(signature_rows) and all(
                value == "valid" for value in signature_rows.values()
            ),
            "all_windows_binaries_from_pinned_publisher": all(
                dict(verification.get("checks") or {}).get("trusted_publisher") is True
                for verification in (installed_verification, candidate_verification)
            ),
            "all_windows_binaries_timestamped": all(
                dict(verification.get("checks") or {}).get("trusted_timestamp") is True
                for verification in (installed_verification, candidate_verification)
            ),
            "newer_same_product_update_staged": staged.get("status") == "passed",
            "staged_update_activated": applied.get("status") == "passed",
            "previous_version_rollback_restored": (
                rolled_back.get("status") == "passed"
                and restored.get("status") == "passed"
                and restored.get("version") == installed_version
            ),
        })
        details = {
            "installed_manifest": installed_manifest,
            "candidate_manifest": candidate_manifest,
            "installed_verification": installed_verification,
            "candidate_verification": candidate_verification,
            "staged": staged,
            "applied": applied,
            "rolled_back": rolled_back,
            "restored": restored,
        }
    except Exception as exc:
        checks["qualification_completed_without_error"] = False
        details["error"] = f"{type(exc).__name__}: {exc}"
    else:
        checks["qualification_completed_without_error"] = True

    passed = all(checks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "production_shipping_qualification.json"
    receipt_path = output / "production.shipping.json"
    signature_count = len(dict(details.get("installed_verification", {}).get("signature_status") or {})) + len(
        dict(details.get("candidate_verification", {}).get("signature_status") or {})
    )
    metrics = {
        "signed_binary_count": signature_count,
        "installed_version": installed_version,
        "candidate_version": candidate_version,
        "supported_shipping_platform": "windows",
        "trusted_signer_thumbprints": sorted({str(value).replace(" ", "").upper() for value in trusted_signer_thumbprints}),
        "timestamp_required": bool(require_timestamp),
    }
    report = {
        "schema": SCHEMA,
        "gate_id": "production.shipping",
        "benchmark_id": "unreal-5.8-signed-windows-shipping-update-rollback-v1",
        "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "failed",
        "verified_at": verified_at,
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "metrics": metrics,
        "details": details,
        "run_root": str(run_root),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "production.shipping",
        "status": report["status"],
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "metrics": metrics,
        "artifacts": [str(report_path), str(run_root)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        **report,
        "report_path": str(report_path),
        "receipt_path": str(receipt_path),
        "receipt": receipt,
    }


__all__ = ["SCHEMA", "qualify_production_shipping_parity"]
