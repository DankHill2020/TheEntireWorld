from pathlib import Path

import pytest

from tech_connector.game_engine.integration.release_channel_service import (
    create_release_channel_manifest,
    qualify_release_channel_runtime,
    release_update_decision,
)
from tech_connector.game_engine.integration.shipping_package_service import create_shipping_package_manifest


def _shipping_package(path: Path, version: str = "2.0.0") -> dict:
    path.mkdir()
    (path / "player.bin").write_bytes(b"player")
    return create_shipping_package_manifest(path, product_id="game", version=version)


def test_release_channel_is_content_bound_deterministic_and_non_activating(tmp_path):
    package = _shipping_package(tmp_path / "package")
    manifest = create_release_channel_manifest(
        package["manifest_path"], tmp_path / "stable.json", channel="stable",
        rollout_percent=50, minimum_supported_version="1.0.0",
        rollout_salt="test-rollout-salt-value",
    )
    first = release_update_decision(
        manifest["manifest_path"], installation_id="computer-a",
        current_version="1.5.0", requested_channel="stable",
    )
    repeat = release_update_decision(
        manifest["manifest_path"], installation_id="computer-a",
        current_version="1.5.0", requested_channel="stable",
    )
    assert manifest["content_sha256"] == package["content_sha256"]
    assert first == repeat
    assert first["activation_allowed"] is False
    assert manifest["authenticity"]["established"] is False


def test_release_channel_rejects_invalid_policy_and_wrong_channel(tmp_path):
    package = _shipping_package(tmp_path / "package")
    with pytest.raises(ValueError, match="between 0 and 100"):
        create_release_channel_manifest(
            package["manifest_path"], tmp_path / "bad.json", channel="stable",
            rollout_percent=101, rollout_salt="test-rollout-salt-value",
        )
    manifest = create_release_channel_manifest(
        package["manifest_path"], tmp_path / "stable.json", channel="stable",
        rollout_percent=100, rollout_salt="test-rollout-salt-value",
    )
    decision = release_update_decision(
        manifest["manifest_path"], installation_id="computer-a",
        current_version="1.0.0", requested_channel="beta",
    )
    assert decision["eligible"] is False
    assert decision["reason"] == "channel_mismatch"


def test_release_channel_qualification(tmp_path):
    receipt = qualify_release_channel_runtime(tmp_path)
    assert receipt["qualified"] is True
    assert receipt["blockers"] == []
    assert Path(receipt["report"]).is_file()


def test_release_channel_public_editor_and_prompt_surfaces(tmp_path):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation,
        native_editor_operation_from_text,
    )

    package = _shipping_package(tmp_path / "package")
    channel = api.create_release_channel_manifest(
        package["manifest_path"], tmp_path / "beta.json", channel="beta",
        rollout_percent=100, rollout_salt="public-rollout-salt-value",
    )
    decision = TCEditorAPI(tmp_path).release_update_decision(
        channel["manifest_path"], installation_id="install-1",
        current_version="1.0.0", requested_channel="beta",
    )
    assert decision["eligible"] is True
    assert decision["activation_allowed"] is False
    assert native_editor_operation_from_text("create staged rollout") == "native.create_release_channel_manifest"
    assert native_editor_operation_from_text("check update eligibility") == "native.release_update_decision"
    assert native_editor_operation_from_text("qualify release channels") == "native.qualify_release_channel_runtime"
    assert native_editor_operation("native.release_update_decision").mutates_project is False
    assert native_editor_operation("native.create_release_channel_manifest").mutates_project is True
