from __future__ import annotations

import json
import shutil

import pytest

from tech_connector.game_engine.integration.production_large_world_qualification_service import (
    qualify_production_large_world_parity,
)


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is required for source-control scale qualification")
def test_production_large_world_qualification_executes_every_subsystem(tmp_path):
    source = tmp_path / "source"; source.mkdir()
    result = qualify_production_large_world_parity(
        source, tmp_path / "evidence", cell_count=200, participant_count=3,
        collaboration_operations=30, source_control_assets=100,
    )
    assert result["status"] == "passed"
    assert all(result["checks"].values())
    assert result["metrics"]["cell_count"] == 200
    assert result["metrics"]["participant_count"] == 3
    assert result["metrics"]["collaboration_operation_count"] == 30
    assert result["metrics"]["source_control_asset_count"] == 100
    receipt = json.loads((tmp_path / "evidence" / "production.large_worlds.json").read_text(encoding="utf-8"))
    assert receipt["gate_id"] == "production.large_worlds"
    assert receipt["status"] == "passed"


def test_production_large_world_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )

    operation = native_editor_operation_catalog()["native.qualify_production_large_world_parity"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "qualify production large world parity"
    ) == "native.qualify_production_large_world_parity"
