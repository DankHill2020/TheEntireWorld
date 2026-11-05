from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tech_connector.packaging.smoke_test_package import verify_inventory


def _write_package(root: Path, files: dict[str, bytes]) -> None:
    entries = []
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        entries.append(
            {
                "path": relative,
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    payload = {
        "schema_version": 1,
        "tier": "fixture",
        "file_count": len(entries),
        "total_bytes": sum(entry["size"] for entry in entries),
        "files": entries,
    }
    (root / "PACKAGE_MANIFEST.json").write_text(json.dumps(payload), encoding="utf-8")


def test_verify_inventory_accepts_complete_untampered_package(tmp_path: Path) -> None:
    _write_package(tmp_path, {"README.md": b"release\n", "pkg/module.py": b"VALUE = 1\n"})

    payload = verify_inventory(tmp_path)

    assert payload["file_count"] == 2


def test_verify_inventory_rejects_tampered_file(tmp_path: Path) -> None:
    _write_package(tmp_path, {"README.md": b"release\n"})
    (tmp_path / "README.md").write_text("changed\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="mismatch"):
        verify_inventory(tmp_path)


def test_verify_inventory_rejects_unrecorded_file(tmp_path: Path) -> None:
    _write_package(tmp_path, {"README.md": b"release\n"})
    (tmp_path / "unexpected.txt").write_text("not inventoried", encoding="utf-8")

    with pytest.raises(RuntimeError, match="Unrecorded"):
        verify_inventory(tmp_path)
