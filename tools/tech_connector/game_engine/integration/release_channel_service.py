"""Deterministic release-channel and staged-rollout policy for verified packages."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .shipping_package_service import SHIPPING_MANIFEST_SCHEMA


SCHEMA = "tech_connector.release_channel_manifest.v1"
QUALIFICATION_SCHEMA = "tech_connector.release_channel_qualification.v1"
_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z.-]+))?$")
_CHANNELS = frozenset({"stable", "beta", "preview", "internal"})


def _version_key(value: str) -> tuple[int, int, int, int, str]:
    match = _VERSION.fullmatch(str(value or "").strip())
    if match is None:
        raise ValueError("Release versions must use MAJOR.MINOR.PATCH with an optional prerelease suffix.")
    suffix = match.group(4) or ""
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), 1 if not suffix else 0, suffix


def create_release_channel_manifest(
    package_manifest: str | Path, output_path: str | Path, *,
    channel: str, rollout_percent: float = 100.0,
    minimum_supported_version: str = "0.0.0", rollout_salt: str,
) -> dict[str, Any]:
    """Bind a staged channel policy to one content-hashed shipping manifest."""

    source = Path(package_manifest).expanduser().resolve()
    target = Path(output_path).expanduser().resolve()
    try:
        package = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Shipping manifest is unreadable: {exc}") from exc
    if package.get("schema") != SHIPPING_MANIFEST_SCHEMA:
        raise ValueError("Release channels require a supported shipping package manifest.")
    selected_channel = str(channel or "").casefold()
    if selected_channel not in _CHANNELS:
        raise ValueError(f"Release channel must be one of: {', '.join(sorted(_CHANNELS))}.")
    percentage = float(rollout_percent)
    if not 0.0 <= percentage <= 100.0:
        raise ValueError("rollout_percent must be between 0 and 100.")
    salt = str(rollout_salt or "").strip()
    if len(salt) < 16:
        raise ValueError("rollout_salt must contain at least 16 characters.")
    target_key = _version_key(str(package.get("version") or ""))
    minimum_key = _version_key(minimum_supported_version)
    if minimum_key > target_key:
        raise ValueError("minimum_supported_version cannot be newer than the target package.")
    manifest = {
        "schema": SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "channel": selected_channel,
        "product_id": str(package.get("product_id") or ""),
        "version": str(package.get("version") or ""),
        "content_sha256": str(package.get("content_sha256") or ""),
        "shipping_manifest": str(source),
        "rollout_percent": percentage,
        "minimum_supported_version": str(minimum_supported_version),
        "rollout_salt_sha256": hashlib.sha256(salt.encode("utf-8")).hexdigest(),
        "authenticity": {
            "established": False,
            "require_verified_shipping_package_before_activation": True,
        },
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**manifest, "manifest_path": str(target)}


def release_update_decision(
    channel_manifest: str | Path, *, installation_id: str,
    current_version: str, requested_channel: str,
) -> dict[str, Any]:
    """Return a stable cohort decision; this never downloads or activates an update."""

    path = Path(channel_manifest).expanduser().resolve()
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"eligible": False, "reason": f"manifest_unreadable: {exc}", "activation_allowed": False}
    if manifest.get("schema") != SCHEMA:
        return {"eligible": False, "reason": "manifest_schema", "activation_allowed": False}
    installation = str(installation_id or "").strip()
    if not installation:
        return {"eligible": False, "reason": "installation_id_required", "activation_allowed": False}
    try:
        current = _version_key(current_version)
        target = _version_key(str(manifest.get("version") or ""))
        minimum = _version_key(str(manifest.get("minimum_supported_version") or ""))
    except ValueError as exc:
        return {"eligible": False, "reason": str(exc), "activation_allowed": False}
    digest = hashlib.sha256(
        f"{manifest.get('rollout_salt_sha256')}:{installation}".encode("utf-8")
    ).hexdigest()
    bucket = int(digest[:8], 16) % 10_000 / 100.0
    channel_matches = str(requested_channel or "").casefold() == str(manifest.get("channel") or "")
    newer = target > current
    supported = current >= minimum
    in_cohort = bucket < float(manifest.get("rollout_percent") or 0.0)
    eligible = channel_matches and newer and supported and in_cohort
    reason = (
        "eligible" if eligible else
        "channel_mismatch" if not channel_matches else
        "not_newer" if not newer else
        "unsupported_current_version" if not supported else
        "outside_rollout_cohort"
    )
    return {
        "eligible": eligible,
        "reason": reason,
        "channel": manifest.get("channel"),
        "current_version": str(current_version),
        "target_version": manifest.get("version"),
        "cohort_bucket_percent": bucket,
        "rollout_percent": manifest.get("rollout_percent"),
        "content_sha256": manifest.get("content_sha256"),
        "activation_allowed": False,
        "next_action": "Verify and stage the bound shipping package before activation." if eligible else "No update action is allowed.",
    }


def qualify_release_channel_runtime(output_directory: str | Path) -> dict[str, Any]:
    """Qualify deterministic channel/cohort selection without network or activation."""

    from .shipping_package_service import create_shipping_package_manifest

    output = Path(output_directory).expanduser().resolve()
    package = output / "package"
    package.mkdir(parents=True, exist_ok=True)
    (package / "player.bin").write_bytes(b"release-channel-qualification")
    shipping = create_shipping_package_manifest(package, product_id="qualification-game", version="2.0.0")
    channel = create_release_channel_manifest(
        shipping["manifest_path"], output / "stable.json", channel="stable",
        rollout_percent=37.5, minimum_supported_version="1.0.0",
        rollout_salt="qualification-rollout-salt",
    )
    first = release_update_decision(
        channel["manifest_path"], installation_id="installation-17",
        current_version="1.5.0", requested_channel="stable",
    )
    repeat = release_update_decision(
        channel["manifest_path"], installation_id="installation-17",
        current_version="1.5.0", requested_channel="stable",
    )
    mismatch = release_update_decision(
        channel["manifest_path"], installation_id="installation-17",
        current_version="1.5.0", requested_channel="beta",
    )
    checks = {
        "shipping_content_bound": channel["content_sha256"] == shipping["content_sha256"],
        "stable_cohort_assignment": first["cohort_bucket_percent"] == repeat["cohort_bucket_percent"],
        "channel_isolation": mismatch["eligible"] is False and mismatch["reason"] == "channel_mismatch",
        "no_implicit_activation": first["activation_allowed"] is False and repeat["activation_allowed"] is False,
        "authenticity_not_overclaimed": channel["authenticity"]["established"] is False,
    }
    blockers = [name for name, passed in checks.items() if not passed]
    receipt = {
        "schema": QUALIFICATION_SCHEMA,
        "qualified": not blockers,
        "checks": checks,
        "blockers": blockers,
        "channel_manifest": channel["manifest_path"],
        "sample_decision": first,
    }
    report = output / "release_channel_qualification.json"
    receipt["report"] = str(report)
    report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt


__all__ = [
    "QUALIFICATION_SCHEMA", "SCHEMA", "create_release_channel_manifest",
    "qualify_release_channel_runtime", "release_update_decision",
]
