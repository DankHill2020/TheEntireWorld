"""Verify a staged Tech Connector package before publication."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


MANIFEST_NAME = "PACKAGE_MANIFEST.json"
CORE_IMPORTS = (
    "tech_connector",
    "tech_connector.api",
    "tech_connector.services.agent_permission_policy_service",
    "tech_connector.services.adaptive.checkpoint_store",
)


def _safe_manifest_path(package_root: Path, value: object) -> Path:
    relative = Path(str(value or "").replace("\\", "/"))
    if not str(relative) or relative.is_absolute() or ".." in relative.parts:
        raise RuntimeError(f"Unsafe package manifest path: {value!r}")
    path = (package_root / relative).resolve()
    try:
        path.relative_to(package_root)
    except ValueError as exc:
        raise RuntimeError(f"Package manifest path escapes the package: {value!r}") from exc
    return path


def verify_inventory(package_root: Path) -> dict[str, object]:
    """Verify every staged file against its recorded size and SHA-256."""
    root = package_root.expanduser().resolve()
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise RuntimeError(f"Missing {MANIFEST_NAME}: {root}")
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise RuntimeError(f"Unsupported package manifest schema: {payload.get('schema_version')!r}")

    entries = list(payload.get("files") or [])
    recorded: set[str] = set()
    total_bytes = 0
    for entry in entries:
        relative = str(entry.get("path") or "").replace("\\", "/")
        if relative in recorded:
            raise RuntimeError(f"Duplicate package manifest path: {relative}")
        recorded.add(relative)
        path = _safe_manifest_path(root, relative)
        if not path.is_file():
            raise RuntimeError(f"Package file is missing: {relative}")
        content = path.read_bytes()
        expected_size = int(entry.get("size") or 0)
        if len(content) != expected_size:
            raise RuntimeError(
                f"Package file size mismatch for {relative}: expected {expected_size}, got {len(content)}"
            )
        digest = hashlib.sha256(content).hexdigest()
        if digest != str(entry.get("sha256") or ""):
            raise RuntimeError(f"Package file digest mismatch: {relative}")
        total_bytes += len(content)

    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path != manifest_path
    }
    unrecorded = sorted(actual - recorded)
    if unrecorded:
        raise RuntimeError("Unrecorded package files: " + ", ".join(unrecorded[:20]))
    if len(entries) != int(payload.get("file_count") or 0):
        raise RuntimeError("Package manifest file_count does not match its entries")
    if total_bytes != int(payload.get("total_bytes") or 0):
        raise RuntimeError("Package manifest total_bytes does not match its entries")
    return payload


def verify_core_imports(package_root: Path) -> None:
    """Import release-critical Core modules from the staged tree in isolation."""
    root = package_root.expanduser().resolve()
    imports = "; ".join(f"import {name}" for name in CORE_IMPORTS)
    probe = (
        "import pathlib,sys; "
        f"root=pathlib.Path({str(root)!r}).resolve(); "
        "sys.path.insert(0,str(root)); "
        f"{imports}; "
        "import tech_connector; "
        "loaded=pathlib.Path(tech_connector.__file__).resolve(); "
        "assert root == loaded or root in loaded.parents, (root, loaded)"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if completed.returncode:
        detail = (completed.stderr or completed.stdout or "unknown import failure").strip()
        raise RuntimeError(f"Staged Core import smoke failed: {detail}")


def smoke_test_package(package_root: Path) -> dict[str, object]:
    payload = verify_inventory(package_root)
    if str(payload.get("tier") or "") in {"core", "combined"}:
        verify_core_imports(package_root)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_root", type=Path)
    args = parser.parse_args()
    payload = smoke_test_package(args.package_root)
    print(
        f"Package smoke passed: tier={payload.get('tier')} "
        f"files={payload.get('file_count')} bytes={payload.get('total_bytes')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
