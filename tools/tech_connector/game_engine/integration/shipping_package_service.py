"""Content-bound shipping packages with staged update and rollback safety."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Mapping, Sequence


SHIPPING_MANIFEST_SCHEMA = "tech_connector.shipping_package_manifest.v1"
DEFAULT_MANIFEST_NAME = "shipping-manifest.json"
_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z.-]+))?$")
_CERTIFICATE_THUMBPRINT = re.compile(r"^[0-9A-Fa-f]{40,64}$")


def _powershell_executable() -> str:
    """Prefer modern PowerShell so security modules resolve under its own module path."""
    return shutil.which("pwsh.exe") or shutil.which("pwsh") or shutil.which("powershell.exe") or "powershell.exe"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _version_key(value: str) -> tuple[int, int, int, int, str]:
    match = _VERSION.fullmatch(str(value or "").strip())
    if match is None:
        raise ValueError("Shipping versions must use MAJOR.MINOR.PATCH with an optional prerelease suffix.")
    prerelease = match.group(4) or ""
    return (
        int(match.group(1)), int(match.group(2)), int(match.group(3)),
        1 if not prerelease else 0, prerelease,
    )


def _package_files(package: Path, manifest_name: str) -> tuple[Path, ...]:
    rows: list[Path] = []
    for path in package.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Shipping packages cannot contain symbolic links: {path}")
        if path.is_file() and path.relative_to(package).as_posix() != manifest_name:
            rows.append(path)
    return tuple(sorted(rows, key=lambda item: item.relative_to(package).as_posix().casefold()))


def create_shipping_package_manifest(
    package_directory: str | Path, *, product_id: str, version: str,
    manifest_name: str = DEFAULT_MANIFEST_NAME,
) -> dict[str, Any]:
    """Hash every shipped file into a deterministic, path-safe package manifest."""

    package = Path(package_directory).expanduser().resolve()
    product = str(product_id or "").strip()
    if not package.is_dir():
        raise FileNotFoundError(f"Shipping package directory does not exist: {package}")
    if not product or len(product) > 128:
        raise ValueError("product_id must contain between 1 and 128 characters.")
    _version_key(version)
    if Path(manifest_name).name != manifest_name or manifest_name in {".", ".."}:
        raise ValueError("manifest_name must be a single file name.")
    files = [
        {
            "path": path.relative_to(package).as_posix(),
            "size": path.stat().st_size,
            "sha256": _sha256(path),
        }
        for path in _package_files(package, manifest_name)
    ]
    content_sha256 = hashlib.sha256(json.dumps(
        files, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    manifest = {
        "schema": SHIPPING_MANIFEST_SCHEMA,
        "product_id": product,
        "version": str(version),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "content_sha256": content_sha256,
        "files": files,
    }
    target = package / manifest_name
    from .manifest_readback import publish

    publish(target, manifest)
    return {**manifest, "manifest_path": str(target)}


def _authenticode_status(path: Path) -> str:
    if os.name != "nt" or path.suffix.casefold() not in {".exe", ".dll", ".msi"}:
        return "not_applicable"
    script = (
        "$signature=Get-AuthenticodeSignature -LiteralPath $env:TC_AUTHENTICODE_PATH; "
        "[Console]::Out.Write($signature.Status.ToString())"
    )
    process_env = dict(os.environ)
    process_env["TC_AUTHENTICODE_PATH"] = str(path)
    try:
        completed = subprocess.run(
            [_powershell_executable(), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=process_env,
        )
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    return completed.stdout.strip().casefold() or "unavailable"


def _authenticode_evidence(path: Path) -> dict[str, Any]:
    """Return signer and timestamp identity without exposing private-key material."""
    if os.name != "nt" or path.suffix.casefold() not in {".exe", ".dll", ".msi"}:
        return {"status": "not_applicable", "signer_thumbprint": "", "timestamped": False}
    script = (
        "$s=Get-AuthenticodeSignature -LiteralPath $env:TC_AUTHENTICODE_PATH; $c=$s.SignerCertificate; $t=$s.TimeStamperCertificate; "
        "$oids=@(); if($null -ne $c){foreach($e in $c.Extensions){"
        "if($e -is [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]){"
        "foreach($o in $e.EnhancedKeyUsages){$oids+=$o.Value}}}}; "
        "$o=@{status=$s.Status.ToString().ToLowerInvariant();"
        "signer_thumbprint=$(if($null -ne $c){$c.Thumbprint}else{''});"
        "signer_subject=$(if($null -ne $c){$c.Subject}else{''});"
        "signer_issuer=$(if($null -ne $c){$c.Issuer}else{''});"
        "signer_not_after=$(if($null -ne $c){$c.NotAfter.ToUniversalTime().ToString('o')}else{''});"
        "self_signed=$(if($null -ne $c){$c.Subject -eq $c.Issuer}else{$false});"
        "code_signing_eku=($oids -contains '1.3.6.1.5.5.7.3.3');"
        "timestamped=($null -ne $t);"
        "timestamp_thumbprint=$(if($null -ne $t){$t.Thumbprint}else{''})};"
        "[Console]::Out.Write(($o|ConvertTo-Json -Compress))"
    )
    process_env = dict(os.environ)
    process_env["TC_AUTHENTICODE_PATH"] = str(path)
    try:
        completed = subprocess.run(
            [_powershell_executable(), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=process_env,
        )
        value = json.loads(completed.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        value = {}
    return {
        "status": str(value.get("status") or "unavailable").casefold(),
        "signer_thumbprint": re.sub(r"\s+", "", str(value.get("signer_thumbprint") or "")).upper(),
        "signer_subject": str(value.get("signer_subject") or ""),
        "signer_issuer": str(value.get("signer_issuer") or ""),
        "signer_not_after": str(value.get("signer_not_after") or ""),
        "self_signed": bool(value.get("self_signed")),
        "code_signing_eku": bool(value.get("code_signing_eku")),
        "timestamped": bool(value.get("timestamped")),
        "timestamp_thumbprint": re.sub(r"\s+", "", str(value.get("timestamp_thumbprint") or "")).upper(),
    }


def _resolve_signtool(explicit: str | Path | None = None) -> Path | None:
    if explicit is not None:
        candidate = Path(explicit).expanduser().resolve()
        return candidate if candidate.is_file() else None
    discovered = shutil.which("signtool.exe") or shutil.which("signtool")
    if discovered:
        return Path(discovered).resolve()
    roots = [
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Windows Kits" / "10" / "bin",
        Path(os.environ.get("ProgramFiles", "")) / "Windows Kits" / "10" / "bin",
    ]
    candidates = [
        path for root in roots if root.is_dir()
        for path in root.glob("*/x64/signtool.exe") if path.is_file()
    ]
    return max(candidates, key=lambda value: value.parent.parent.name, default=None)


def _certificate_store_status(thumbprint: str) -> dict[str, Any]:
    if os.name != "nt":
        return {"available": False, "has_private_key": False, "valid_now": False}
    script = (
        "$c=Get-Item -LiteralPath ('Cert:\\CurrentUser\\My\\'+$env:TC_CERT_THUMBPRINT) -ErrorAction SilentlyContinue; "
        "if($null -eq $c){[Console]::Out.Write('{}')}else{" 
        "$v=[bool]($c.HasPrivateKey -and $c.NotBefore -le (Get-Date) -and $c.NotAfter -gt (Get-Date)); "
        "$o=@{available=$true;has_private_key=[bool]$c.HasPrivateKey;valid_now=$v;not_after=$c.NotAfter.ToUniversalTime().ToString('o')}; "
        "[Console]::Out.Write(($o|ConvertTo-Json -Compress))}"
    )
    process_env = dict(os.environ)
    process_env["TC_CERT_THUMBPRINT"] = str(thumbprint)
    try:
        completed = subprocess.run(
            [_powershell_executable(), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=process_env,
        )
        value = json.loads(completed.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        value = {}
    return {
        "available": bool(value.get("available")),
        "has_private_key": bool(value.get("has_private_key")),
        "valid_now": bool(value.get("valid_now")),
        "not_after": str(value.get("not_after") or ""),
    }


def sign_windows_shipping_package(
    package_directory: str | Path, *, certificate_thumbprint: str,
    timestamp_url: str = "https://timestamp.digicert.com",
    description: str = "Tech Connector",
    signtool_path: str | Path | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Sign Windows binaries using a private key in the user's certificate store.

    Signing occurs before manifest creation so the package manifest binds the final signed bytes.
    Raw PFX passwords are deliberately unsupported; import the certificate securely and select it
    by thumbprint instead.
    """
    package = Path(package_directory).expanduser().resolve()
    if not package.is_dir():
        raise FileNotFoundError(f"Shipping package directory does not exist: {package}")
    thumbprint = re.sub(r"\s+", "", str(certificate_thumbprint or ""))
    if not _CERTIFICATE_THUMBPRINT.fullmatch(thumbprint):
        raise ValueError("certificate_thumbprint must contain 40 to 64 hexadecimal characters.")
    timestamp = str(timestamp_url or "").strip()
    if not timestamp.casefold().startswith("https://"):
        raise ValueError("timestamp_url must use HTTPS.")
    binaries = tuple(sorted(
        (path for path in package.rglob("*") if path.is_file() and path.suffix.casefold() in {".exe", ".dll", ".msi"}),
        key=lambda value: value.relative_to(package).as_posix().casefold(),
    ))
    if not binaries:
        raise ValueError("Shipping package does not contain an EXE, DLL, or MSI to sign.")
    tool = _resolve_signtool(signtool_path)
    certificate = _certificate_store_status(thumbprint)
    commands = [
        [
            str(tool or "signtool.exe"), "sign", "/sha1", thumbprint, "/fd", "SHA256",
            "/tr", timestamp, "/td", "SHA256", "/d", str(description or "Tech Connector"), str(path),
        ]
        for path in binaries
    ]
    readiness = {
        "signtool_available": tool is not None,
        "certificate_selector_valid": True,
        "certificate_available": certificate["available"],
        "certificate_has_private_key": certificate["has_private_key"],
        "certificate_valid_now": certificate["valid_now"],
        "timestamp_https": True,
        "binaries_present": bool(binaries),
    }
    if dry_run or tool is None or not all(certificate.get(key) for key in ("available", "has_private_key", "valid_now")):
        if tool is None:
            next_action = "Install the Windows SDK SignTool."
        elif not certificate["available"]:
            next_action = "Install the selected code-signing certificate in CurrentUser\\My."
        elif not certificate["has_private_key"]:
            next_action = "Install the private key for the selected code-signing certificate."
        elif not certificate["valid_now"]:
            next_action = "Renew or replace the expired/not-yet-valid code-signing certificate."
        else:
            next_action = "Run with dry_run=False after reviewing the exact targets."
        return {
            "status": "ready" if all(readiness.values()) else "blocked",
            "dry_run": True, "checks": readiness,
            "signtool": str(tool or ""), "binary_count": len(binaries),
            "certificate": certificate,
            "binaries": [path.relative_to(package).as_posix() for path in binaries],
            "commands": commands,
            "next_action": next_action,
        }
    rows: list[dict[str, Any]] = []
    for path, command in zip(binaries, commands):
        completed = subprocess.run(
            command, cwd=package, capture_output=True, text=True, timeout=120, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        signature = _authenticode_status(path)
        rows.append({
            "path": path.relative_to(package).as_posix(), "exit_code": completed.returncode,
            "signature_status": signature, "stdout": completed.stdout[-2000:],
            "stderr": completed.stderr[-2000:],
        })
        if completed.returncode != 0 or signature != "valid":
            break
    signed = [row for row in rows if row["exit_code"] == 0 and row["signature_status"] == "valid"]
    checks = {
        **readiness,
        "all_sign_commands_completed": len(rows) == len(binaries) and all(row["exit_code"] == 0 for row in rows),
        "all_authenticode_signatures_valid": len(signed) == len(binaries),
    }
    return {
        "status": "passed" if all(checks.values()) else "failed",
        "dry_run": False, "checks": checks, "signtool": str(tool),
        "binary_count": len(binaries), "signed_count": len(signed), "results": rows,
        "manifest_order": "Create shipping-manifest.json only after this signing receipt passes.",
    }


def verify_shipping_package(
    package_directory: str | Path, *, manifest_name: str = DEFAULT_MANIFEST_NAME,
    require_authenticode: bool = False,
    trusted_signer_thumbprints: Sequence[str] = (),
    require_timestamp: bool = False,
) -> dict[str, Any]:
    """Fail closed on missing, modified, unexpected, unsafe, or unsigned files."""

    package = Path(package_directory).expanduser().resolve()
    manifest_path = package / manifest_name
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "failed", "error": f"manifest_unreadable: {exc}", "manifest_path": str(manifest_path)}
    if not isinstance(manifest, Mapping) or manifest.get("schema") != SHIPPING_MANIFEST_SCHEMA:
        return {"status": "failed", "error": "manifest_schema", "manifest_path": str(manifest_path)}
    expected: dict[str, Mapping[str, Any]] = {}
    unsafe: list[str] = []
    for row in manifest.get("files") or ():
        if not isinstance(row, Mapping):
            unsafe.append("<non-object>")
            continue
        relative = str(row.get("path") or "")
        candidate = Path(relative)
        resolved = (package / candidate).resolve()
        if (
            not relative or candidate.is_absolute() or ".." in candidate.parts
            or not resolved.is_relative_to(package)
        ):
            unsafe.append(relative)
            continue
        expected[relative] = row
    actual_paths = {path.relative_to(package).as_posix(): path for path in _package_files(package, manifest_name)}
    missing = sorted(set(expected) - set(actual_paths))
    unexpected = sorted(set(actual_paths) - set(expected))
    modified: list[str] = []
    signatures: dict[str, str] = {}
    signature_evidence: dict[str, dict[str, Any]] = {}
    trusted_signers = {
        re.sub(r"\s+", "", str(value or "")).upper()
        for value in trusted_signer_thumbprints
        if _CERTIFICATE_THUMBPRINT.fullmatch(re.sub(r"\s+", "", str(value or "")))
    }
    for relative in sorted(set(expected) & set(actual_paths)):
        row = expected[relative]; path = actual_paths[relative]
        if (type(row.get("size")) is not int or path.stat().st_size != row["size"]
                or _sha256(path) != str(row.get("sha256") or "")):
            modified.append(relative)
        status = _authenticode_status(path)
        if status != "not_applicable":
            signatures[relative] = status
            if trusted_signers or require_timestamp:
                signature_evidence[relative] = _authenticode_evidence(path)
    unsigned = sorted(path for path, status in signatures.items() if status != "valid")
    content_rows = [dict(expected[path]) for path in sorted(expected, key=str.casefold)]
    content_sha256 = hashlib.sha256(json.dumps(
        content_rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    checks = {
        "safe_relative_paths": not unsafe,
        "manifest_content_bound": content_sha256 == str(manifest.get("content_sha256") or ""),
        "all_files_present": not missing,
        "no_unexpected_files": not unexpected,
        "all_hashes_match": not modified,
        "authenticode_valid": not require_authenticode or not unsigned,
        "trusted_publisher": not require_authenticode or not trusted_signers or (
            bool(signature_evidence)
            and all(
                row.get("status") == "valid"
                and row.get("code_signing_eku") is True
                and row.get("self_signed") is False
                and row.get("signer_thumbprint") in trusted_signers
                for row in signature_evidence.values()
            )
        ),
        "trusted_timestamp": not require_authenticode or not require_timestamp or (
            bool(signature_evidence)
            and all(row.get("timestamped") is True and row.get("timestamp_thumbprint") for row in signature_evidence.values())
        ),
    }
    return {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks, "product_id": str(manifest.get("product_id") or ""),
        "version": str(manifest.get("version") or ""), "content_sha256": content_sha256,
        "unsafe_paths": unsafe, "missing_files": missing, "unexpected_files": unexpected,
        "modified_files": modified, "signature_status": signatures,
        "signature_evidence": signature_evidence,
        "trusted_signer_thumbprints": sorted(trusted_signers),
        "unsigned_binaries": unsigned, "manifest_path": str(manifest_path),
    }


def stage_shipping_package_update(
    installed_package: str | Path, candidate_package: str | Path,
    staging_directory: str | Path, *, require_authenticode: bool = False,
    trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
) -> dict[str, Any]:
    """Copy a newer verified package into an isolated staging checkpoint."""

    installed = Path(installed_package).expanduser().resolve()
    candidate = Path(candidate_package).expanduser().resolve()
    staging = Path(staging_directory).expanduser().resolve()
    verification = {
        "require_authenticode": require_authenticode,
        "trusted_signer_thumbprints": trusted_signer_thumbprints,
        "require_timestamp": require_timestamp,
    }
    current = verify_shipping_package(installed, **verification)
    proposed = verify_shipping_package(candidate, **verification)
    checks = {
        "installed_package_valid": current.get("status") == "passed",
        "candidate_package_valid": proposed.get("status") == "passed",
        "same_product": bool(current.get("product_id")) and current.get("product_id") == proposed.get("product_id"),
        "version_increases": False,
        "staging_target_clear": not staging.exists(),
    }
    try:
        checks["version_increases"] = _version_key(str(proposed.get("version") or "")) > _version_key(str(current.get("version") or ""))
    except ValueError:
        checks["version_increases"] = False
    if not all(checks.values()):
        return {"status": "failed", "checks": checks, "installed": current, "candidate": proposed}
    shutil.copytree(candidate, staging, copy_function=shutil.copy2)
    staged = verify_shipping_package(staging, **verification)
    checks["staged_copy_valid"] = staged.get("status") == "passed"
    return {
        "status": "passed" if all(checks.values()) else "failed", "checks": checks,
        "installed": current, "candidate": proposed, "staged": staged,
        "staging_directory": str(staging),
    }


def apply_staged_shipping_update(
    installed_package: str | Path, staging_directory: str | Path,
    rollback_directory: str | Path, *, require_authenticode: bool = False,
    trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
) -> dict[str, Any]:
    """Atomically swap a verified staged package while retaining the old package."""

    installed = Path(installed_package).expanduser().resolve()
    staging = Path(staging_directory).expanduser().resolve()
    rollback = Path(rollback_directory).expanduser().resolve()
    if len({installed.parent, staging.parent, rollback.parent}) != 1:
        raise ValueError("Installed, staging, and rollback directories must be siblings for atomic replacement.")
    if rollback.exists():
        raise FileExistsError(f"Rollback checkpoint already exists: {rollback}")
    verification = {
        "require_authenticode": require_authenticode,
        "trusted_signer_thumbprints": trusted_signer_thumbprints,
        "require_timestamp": require_timestamp,
    }
    current = verify_shipping_package(installed, **verification)
    staged = verify_shipping_package(staging, **verification)
    if current.get("status") != "passed" or staged.get("status") != "passed":
        return {"status": "failed", "error": "package_validation", "installed": current, "staged": staged}
    if current.get("product_id") != staged.get("product_id") or _version_key(str(staged["version"])) <= _version_key(str(current["version"])):
        return {"status": "failed", "error": "update_identity_or_version", "installed": current, "staged": staged}
    installed.replace(rollback)
    try:
        staging.replace(installed)
        active = verify_shipping_package(installed, **verification)
        if active.get("status") != "passed":
            raise RuntimeError("The activated package failed post-swap verification.")
    except Exception:
        quarantine = installed.with_name(installed.name + ".failed-update")
        if installed.exists():
            if quarantine.exists():
                raise RuntimeError(f"Cannot preserve failed update because quarantine exists: {quarantine}")
            installed.replace(quarantine)
        rollback.replace(installed)
        raise
    return {
        "status": "passed", "installed": active, "rollback_directory": str(rollback),
        "previous_version": current["version"], "active_version": active["version"],
    }


def rollback_shipping_update(
    installed_package: str | Path, rollback_directory: str | Path,
    replaced_directory: str | Path, *, require_authenticode: bool = False,
    trusted_signer_thumbprints: Sequence[str] = (), require_timestamp: bool = False,
) -> dict[str, Any]:
    """Restore a retained shipping checkpoint without deleting either version."""

    installed = Path(installed_package).expanduser().resolve()
    rollback = Path(rollback_directory).expanduser().resolve()
    replaced = Path(replaced_directory).expanduser().resolve()
    if len({installed.parent, rollback.parent, replaced.parent}) != 1:
        raise ValueError("Installed, rollback, and replaced directories must be siblings.")
    if replaced.exists():
        raise FileExistsError(f"Replaced-package destination already exists: {replaced}")
    verification = {
        "require_authenticode": require_authenticode,
        "trusted_signer_thumbprints": trusted_signer_thumbprints,
        "require_timestamp": require_timestamp,
    }
    active = verify_shipping_package(installed, **verification)
    checkpoint = verify_shipping_package(rollback, **verification)
    if active.get("status") != "passed" or checkpoint.get("status") != "passed":
        return {"status": "failed", "error": "package_validation", "active": active, "checkpoint": checkpoint}
    installed.replace(replaced)
    try:
        rollback.replace(installed)
    except Exception:
        replaced.replace(installed)
        raise
    restored = verify_shipping_package(installed, **verification)
    return {
        "status": "passed" if restored.get("status") == "passed" else "failed",
        "restored": restored, "replaced_directory": str(replaced),
    }


__all__ = [
    "DEFAULT_MANIFEST_NAME", "SHIPPING_MANIFEST_SCHEMA",
    "apply_staged_shipping_update", "create_shipping_package_manifest",
    "rollback_shipping_update", "sign_windows_shipping_package",
    "stage_shipping_package_update", "verify_shipping_package",
]
