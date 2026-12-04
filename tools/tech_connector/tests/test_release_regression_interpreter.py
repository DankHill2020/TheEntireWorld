from pathlib import Path

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.release_regression_qualification_service import (
    MINIMUM_PYTHON,
    select_release_interpreter,
)


def test_release_qualification_selects_a_supported_project_interpreter():
    selected = select_release_interpreter(Path(__file__).resolve().parents[2])
    assert selected["supported"] is True
    version = tuple(int(value) for value in selected["version"].split(".")[:2])
    assert version >= MINIMUM_PYTHON
    assert Path(selected["executable"]).is_file()


def test_release_and_maya_qualification_are_public_editor_operations(tmp_path):
    operations = TCEditorAPI(tmp_path).capability_contract()["launch_operations"]
    assert "qualify_release_regression" in operations
    assert "qualify_maya_versions" in operations
