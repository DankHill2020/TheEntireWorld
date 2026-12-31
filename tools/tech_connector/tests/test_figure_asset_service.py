"""Garden's native, editable figure level and its saved-state verification."""
from importlib import import_module
from pathlib import Path

import pytest

from blender_tools.figure_profiles import FIGURE_SHAPES
from tech_connector.game_engine.assets.asset_batch_readback import review_publication
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry, registered_dcc_operation, validate_dcc_operation_arguments,
)
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime


def _assembly(shapes):
    return {
        "name": "Sculpture",
        "materials": [{"name": "Clay", "color": [.17, .42, .6], "roughness": .35, "metallic": .1, "bump": .2}],
        "parts": [
            {"name": f"Part{i}", "shape": shape, "size": [.01, .04, .06], "material": "Clay",
             "location": [i, .1, .3], "rotation": [0, 0, 90]}
            for i, shape in enumerate(shapes)
        ],
    }


def test_planner_can_discover_validate_and_execute_garden_figure_tools(tmp_path):
    host = "tech_connector"
    params = _assembly(["head", "facet_ear"])
    target = {"name": params["name"]}
    catalog = dcc_operation_registry(host)
    writer = registered_dcc_operation(host, "editor.build_figure")
    reader = registered_dcc_operation(host, "editor.inspect_figure")
    assert writer == catalog["editor.build_figure"] and writer.mutates_project
    assert reader == catalog["editor.inspect_figure"] and reader.context_read_safe and not reader.mutates_project
    assert writer.inspection["operation"] == reader.key
    assert not validate_dcc_operation_arguments(host, writer.key, params)
    assert not validate_dcc_operation_arguments(host, reader.key, target)
    assert validate_dcc_operation_arguments(host, writer.key, target)
    assert validate_dcc_operation_arguments(host, reader.key, {"name": "../outside"})
    for change in ({"shape": "missing"}, {"material": "undeclared"}, {"size": [0, 1, 1]}):
        bad = dict(params, parts=[dict(params["parts"][0], **change)])
        assert validate_dcc_operation_arguments(host, writer.key, bad)

    def invoke(operation, arguments):
        module, _, function = operation.function.rpartition(".")
        return getattr(import_module(module), function)(project_root=tmp_path, **arguments)

    receipt = invoke(writer, params)
    assert receipt["verified"] and not receipt["requires_reconciliation"]
    assert invoke(reader, target) == receipt["result"]


def test_review_and_recover_complete_level(tmp_path):
    api = TCEditorAPI(tmp_path)
    params = _assembly((*FIGURE_SHAPES, "box", "cylinder", "torus", "sphere", "cone"))
    params["parts"][0].update(count=2, step=[.1, .3, -.1])
    review = review_publication(tmp_path, "build_figure", params)
    with review.guard():
        result = api.build_figure(**params)
    recovered = review_publication(tmp_path, "build_figure", params, review.publication)
    saved = recovered.read()
    assert saved.pop("file_revisions")
    assert saved == recovered.expected()
    assert recovered.matches_result(result)
    assert api.inspect_figure(params["name"]) == result
    actors = api.level_actors(result["level_asset_id"])
    assert len(actors) == result["object_count"] == len(params["parts"]) + 1
    assert result["vertices"] > 0 and result["polygons"] > 0
    assert actors[1]["transform"]["position"] == pytest.approx([.1, .2, -.4])
    assert actors[0]["render"]["micro_normal_strength"] == .2
    assert all(actor["render"]["preserve_source_units"] for actor in actors)
    compiled = compile_tcscene_for_runtime(result["path"], tmp_path / "preview.player")
    lines = compiled.runtime_manifest.read_text(encoding="utf-8").splitlines()
    assert sum(row.startswith("RENDER\t") for row in lines) == len(actors)
    assert sum(row.startswith("ENTITY\t") for row in lines) == len(actors)


def test_no_overwrite_or_false_confirmation(tmp_path):
    api = TCEditorAPI(tmp_path)
    params = _assembly(["facet_ear", "head"])
    result = api.build_figure(**params)
    actor = api.level_actors(result["level_asset_id"])[0]
    mesh = Path(actor["render"]["mesh"])
    original = mesh.read_bytes()
    with pytest.raises((FileExistsError, ValueError)):
        api.build_figure(**params)
    assert mesh.read_bytes() == original
    assert api.inspect_figure(params["name"]) == result
    mesh.write_bytes(original.replace(b"v ", b"v 9", 1))
    with pytest.raises(ValueError):
        api.inspect_figure(params["name"])


def test_draft_change_prevents_publication(tmp_path):
    api = TCEditorAPI(tmp_path)
    params = _assembly(["paw"])
    review = review_publication(tmp_path, "build_figure", params)
    with pytest.raises(ValueError, match="changed after"):
        with review.guard():
            params["parts"][0]["location"][0] += .2
            api.build_figure(**params)
    assert review.read() == review.vacant()
    assert not review.path.exists()
