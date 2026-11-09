from __future__ import annotations

import inspect

from tech_connector.api import OPHANIM_EDITOR_ACTIONS, UnifiedGardenAPINamespace
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.image_editor_widget import ImageEditorWidget


def test_every_public_editor_method_is_declared(tmp_path) -> None:
    editor = TCEditorAPI(tmp_path)
    declared = {
        operation
        for key, operations in editor.capability_contract().items()
        if key.endswith("_operations") and isinstance(operations, list)
        for operation in operations
    }
    public = {
        name
        for name, handler in inspect.getmembers(TCEditorAPI, inspect.isfunction)
        if not name.startswith("_") and name != "capability_contract"
    }
    assert public == declared


def test_ophanim_actions_are_installed_editor_methods() -> None:
    missing = [name for name in OPHANIM_EDITOR_ACTIONS if not callable(getattr(ImageEditorWidget, name, None))]
    assert missing == []


def test_unified_garden_delegates_editor_and_scene_operations() -> None:
    class Editor:
        def editor_call(self):
            return "editor"

    class Scene:
        def commands(self):
            return "scene"

    garden = UnifiedGardenAPINamespace(Editor(), Scene())
    assert garden.editor_call() == "editor"
    assert garden.commands() == "scene"
