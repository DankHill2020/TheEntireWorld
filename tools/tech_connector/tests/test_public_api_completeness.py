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
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog

    local = set(editor.capability_contract()["in_process_methods"])
    assert local == {"character_glb_bytes", "figure_glb_bytes"}
    assert declared.isdisjoint(local)
    assert public == declared | local
    assert {item.method for item in native_editor_operation_catalog().values()} == declared | {"capability_contract"}
    for name in local:
        assert inspect.signature(getattr(editor, name)).return_annotation in ("bytes", bytes)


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


def test_planner_and_editor_agree_about_read_only_inspections():
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry

    native = native_editor_operation_catalog()
    planned = editor_operation_registry()
    for name, read_only in (
        ("inspect_gameplay_development_context", True),
        ("inspect_character_distance_lods", True),
        ("configure_character_distance_lods", False),
    ):
        operation = planned["editor." + name]
        assert operation.context_read_safe is read_only
        assert operation.mutates_project is not read_only
        assert operation.mutates_project == native["native." + name].mutates_project
