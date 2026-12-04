from __future__ import annotations

import json
from pathlib import Path

from tech_connector.game_engine.integration.fx_authoring_qualification_service import (
    qualify_fx_authoring,
)


def test_fx_authoring_qualification_executes_debug_and_profiling_pipeline(tmp_path: Path) -> None:
    source_root = Path(__file__).resolve().parents[2]
    result = qualify_fx_authoring(source_root, tmp_path / "qualification")

    assert result["status"] == "passed"
    assert result["source_fingerprint"]
    assert result["checks"]
    assert all(result["checks"].values())
    assert result["metrics"]["qualified_preset_count"] >= 3
    assert result["metrics"]["captured_frame_count"] > 0
    assert result["metrics"]["inspected_particle_count"] > 0
    assert result["checks"]["conditional_breakpoint_executes"] is True
    report = Path(result["report"])
    assert report.is_file()
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "passed"


def test_fx_authoring_qualification_is_exposed_through_public_and_editor_apis(
    tmp_path: Path, monkeypatch,
) -> None:
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration import fx_authoring_qualification_service as service

    calls: list[tuple[Path, Path]] = []

    def fake(source_root, output_directory):
        calls.append((Path(source_root), Path(output_directory)))
        return {"status": "passed"}

    monkeypatch.setattr(service, "qualify_fx_authoring", fake)
    assert api.qualify_fx_authoring(tmp_path, tmp_path / "direct")["status"] == "passed"
    editor = TCEditorAPI(tmp_path / "project")
    assert editor.qualify_fx_authoring()["status"] == "passed"
    assert "qualify_fx_authoring" in editor.capability_contract()["launch_operations"]
    assert calls[0] == (tmp_path, tmp_path / "direct")
    assert calls[1][0] == tmp_path / "project"
    assert calls[1][1].name == "fx_authoring"
