from __future__ import annotations

import json
from pathlib import Path

import pytest

from tech_connector.game_engine.integration.shipping_package_service import (
    apply_staged_shipping_update,
    create_shipping_package_manifest,
    rollback_shipping_update,
    sign_windows_shipping_package,
    stage_shipping_package_update,
    verify_shipping_package,
)


def _package(path: Path, version: str, *, payload: bytes) -> Path:
    (path / "Content").mkdir(parents=True)
    (path / "TCPlayer.exe").write_bytes(b"player-" + payload)
    (path / "Content" / "main.tcruntime").write_bytes(payload)
    create_shipping_package_manifest(path, product_id="tech-connector-game", version=version)
    return path


def test_shipping_manifest_detects_modified_missing_and_unexpected_files(tmp_path):
    package = _package(tmp_path / "package", "1.2.3", payload=b"scene-v1")
    assert verify_shipping_package(package)["status"] == "passed"

    (package / "Content" / "main.tcruntime").write_bytes(b"tampered")
    modified = verify_shipping_package(package)
    assert modified["status"] == "failed"
    assert modified["modified_files"] == ["Content/main.tcruntime"]

    (package / "Content" / "main.tcruntime").unlink()
    missing = verify_shipping_package(package)
    assert missing["missing_files"] == ["Content/main.tcruntime"]

    (package / "Content" / "main.tcruntime").write_bytes(b"scene-v1")
    (package / "unexpected.dll").write_bytes(b"injected")
    unexpected = verify_shipping_package(package)
    assert unexpected["unexpected_files"] == ["unexpected.dll"]


def test_shipping_manifest_rejects_unsafe_paths_and_unsigned_requirement(tmp_path, monkeypatch):
    package = _package(tmp_path / "package", "2.0.0", payload=b"scene")
    manifest_path = package / "shipping-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = "../outside.bin"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_shipping_package(package)["checks"]["safe_relative_paths"] is False

    create_shipping_package_manifest(package, product_id="tech-connector-game", version="2.0.0")
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.shipping_package_service._authenticode_status",
        lambda path: "notsigned" if path.suffix.casefold() == ".exe" else "not_applicable",
    )
    unsigned = verify_shipping_package(package, require_authenticode=True)
    assert unsigned["status"] == "failed"
    assert unsigned["unsigned_binaries"] == ["TCPlayer.exe"]


def test_shipping_update_stages_applies_and_rolls_back_without_deleting_versions(tmp_path):
    installed = _package(tmp_path / "installed", "1.0.0", payload=b"scene-v1")
    candidate = _package(tmp_path / "candidate", "1.1.0", payload=b"scene-v2")
    staging = tmp_path / "staging"
    rollback = tmp_path / "rollback"
    replaced = tmp_path / "replaced"

    staged = stage_shipping_package_update(installed, candidate, staging)
    assert staged["status"] == "passed"
    assert verify_shipping_package(staging)["version"] == "1.1.0"

    applied = apply_staged_shipping_update(installed, staging, rollback)
    assert applied["status"] == "passed"
    assert applied["active_version"] == "1.1.0"
    assert verify_shipping_package(installed)["version"] == "1.1.0"
    assert verify_shipping_package(rollback)["version"] == "1.0.0"

    restored = rollback_shipping_update(installed, rollback, replaced)
    assert restored["status"] == "passed"
    assert verify_shipping_package(installed)["version"] == "1.0.0"
    assert verify_shipping_package(replaced)["version"] == "1.1.0"


def test_shipping_update_rejects_downgrades_product_changes_and_occupied_targets(tmp_path):
    installed = _package(tmp_path / "installed", "3.0.0", payload=b"current")
    candidate = _package(tmp_path / "candidate", "2.9.0", payload=b"older")
    rejected = stage_shipping_package_update(installed, candidate, tmp_path / "staging")
    assert rejected["status"] == "failed"
    assert rejected["checks"]["version_increases"] is False

    create_shipping_package_manifest(candidate, product_id="another-product", version="3.1.0")
    wrong_product = stage_shipping_package_update(installed, candidate, tmp_path / "staging")
    assert wrong_product["checks"]["same_product"] is False

    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        create_shipping_package_manifest(candidate, product_id="game", version="latest")


def test_shipping_tools_are_prompt_accessible_and_publicly_exposed(tmp_path):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    package = tmp_path / "package"
    package.mkdir()
    (package / "TCPlayer.exe").write_bytes(b"player")
    created = api.create_shipping_package_manifest(
        package, product_id="prompt-game", version="1.0.0",
    )
    assert Path(created["manifest_path"]).is_file()
    assert TCEditorAPI(tmp_path).verify_shipping_package(package)["status"] == "passed"
    catalog = native_editor_operation_catalog()
    assert catalog["native.verify_shipping_package"].mutates_project is False
    assert native_editor_operation_from_text(
        "Verify this shipping package before release"
    ) == "native.verify_shipping_package"
    assert native_editor_operation_from_text(
        "Stage this shipping package update safely"
    ) == "native.stage_shipping_package_update"
    assert native_editor_operation_from_text(
        "Sign this shipping package with Authenticode and timestamp it"
    ) == "native.sign_windows_shipping_package"


def test_windows_signing_is_fail_closed_and_verifies_every_binary(tmp_path, monkeypatch):
    package = tmp_path / "package"; package.mkdir()
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "tc_graph_runtime.dll").write_bytes(b"runtime")
    (package / "readme.txt").write_text("not signed", encoding="utf-8")
    tool = tmp_path / "signtool.exe"; tool.write_bytes(b"tool")
    calls = []

    class Completed:
        returncode = 0; stdout = "signed"; stderr = ""

    monkeypatch.setattr(
        "tech_connector.game_engine.integration.shipping_package_service.subprocess.run",
        lambda command, **kwargs: calls.append((command, kwargs)) or Completed(),
    )
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.shipping_package_service._authenticode_status",
        lambda _path: "valid",
    )
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.shipping_package_service._certificate_store_status",
        lambda _thumbprint: {"available": True, "has_private_key": True, "valid_now": True, "not_after": "2099-01-01T00:00:00Z"},
    )
    result = sign_windows_shipping_package(
        package, certificate_thumbprint="A" * 40, signtool_path=tool, dry_run=False,
    )
    assert result["status"] == "passed"
    assert result["signed_count"] == result["binary_count"] == 2
    assert len(calls) == 2
    assert all("/tr" in command and "/td" in command for command, _kwargs in calls)
    assert all(row["signature_status"] == "valid" for row in result["results"])


def test_windows_signing_readiness_reports_missing_tool_without_mutation(tmp_path, monkeypatch):
    package = tmp_path / "package"; package.mkdir(); (package / "TCPlayer.exe").write_bytes(b"player")
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.shipping_package_service._resolve_signtool",
        lambda _explicit=None: None,
    )
    result = sign_windows_shipping_package(package, certificate_thumbprint="B" * 40)
    assert result["status"] == "blocked"
    assert result["dry_run"] is True
    assert result["checks"]["signtool_available"] is False
    with pytest.raises(ValueError, match="40 to 64 hexadecimal"):
        sign_windows_shipping_package(package, certificate_thumbprint="not-a-thumbprint")

