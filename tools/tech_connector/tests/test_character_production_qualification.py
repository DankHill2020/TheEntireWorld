from __future__ import annotations

import json
from pathlib import Path

from tech_connector.game_engine.integration.character_production_qualification_service import (
    qualify_character_production,
)


def test_character_production_qualification_executes_complete_pipeline(tmp_path: Path) -> None:
    source_root = Path(__file__).resolve().parents[2]
    result = qualify_character_production(source_root, tmp_path / "qualification")

    assert result["status"] == "passed"
    assert result["source_fingerprint"]
    assert result["checks"]
    assert all(result["checks"].values())
    assert result["metrics"]["facs_control_count"] >= 35
    assert result["metrics"]["groom_lod_count"] >= 5
    assert result["metrics"]["mesh_lod_count"] >= 5
    assert result["metrics"]["dcc_transfer_target_count"] >= 5
    assert result["metrics"]["john_facial_morph_target_count"] >= 40
    assert result["metrics"]["john_facial_morph_vertex_count"] > 30_000
    assert result["metrics"]["john_facial_morph_sparse_delta_count"] > 0
    assert result["metrics"]["john_facs_control_count"] >= 52
    assert result["metrics"]["john_joint_only_facs_control_count"] == 9
    assert result["metrics"]["john_mapped_corrective_joint_count"] >= 52
    assert result["metrics"]["default_character_native_cache_bytes"] > 0
    assert result["metrics"]["default_character_native_buffer_bytes"] < 20 * 1024 * 1024
    assert result["metrics"]["default_character_attach_seconds"] < 8.0
    report = Path(result["report"])
    assert report.is_file()
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "passed"


def test_character_production_qualification_is_exposed_through_public_and_editor_apis(
    tmp_path: Path, monkeypatch,
) -> None:
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration import character_production_qualification_service as service

    calls: list[tuple[Path, Path]] = []

    def fake(source_root, output_directory):
        calls.append((Path(source_root), Path(output_directory)))
        return {"status": "passed"}

    monkeypatch.setattr(service, "qualify_character_production", fake)
    assert api.qualify_character_production(tmp_path, tmp_path / "direct")["status"] == "passed"
    editor = TCEditorAPI(tmp_path / "project")
    assert editor.qualify_character_production()["status"] == "passed"
    assert "qualify_character_production" in editor.capability_contract()["launch_operations"]
    assert calls[0] == (tmp_path, tmp_path / "direct")
    assert calls[1][0] == tmp_path / "project"
    assert calls[1][1].name == "character_production"
