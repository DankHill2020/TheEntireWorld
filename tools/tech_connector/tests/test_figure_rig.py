"""Exercise saved assets, pose changes, revision checks and portable authoring in isolation."""
from copy import deepcopy
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.asset_batch_readback import review_publication
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.dcc_operation_service import (
    registered_dcc_operation, validate_dcc_operation_arguments,
)


@pytest.fixture
def assembly(tmp_path):
    api = TCEditorAPI(tmp_path)
    api.build_figure("Assembly", [{"name": "Steel", "color": [.3, .2, .5], "roughness": .5, "metallic": .1}],
                     [{"name": name, "shape": "box", "material": "Steel", "location": [i, 0, 1],
                       "size": [1, 1, 1]} for i, name in enumerate(("Base", "Link", "Tip"))])
    return api


def test_authoring_tools_can_find_a_read_only_typed_preview():
    op = registered_dcc_operation("tech_connector", "editor.preview_figure_rig")
    assert op and op.context_read_safe and not op.mutates_project
    for bad in ({"links": [{"part": "Palm", "paren": "Root"}]}, {"pose": [{"part": "A", "rotate": [1]}]}):
        assert validate_dcc_operation_arguments("tech_connector", op.key, {"name": "A", **bad})


def test_rigid_pose_persistence_and_exact_sources(assembly):
    source = assembly.inspect_figure("Assembly")
    result = assembly.preview_figure_rig(
        "Assembly", links=[{"part": "Base", "parent": ""}, {"part": "Link", "parent": "Base"},
                           {"part": "Tip", "parent": "Link", "detachable": True}],
        pose=[{"part": "Link", "rotate": [0, 0, 90]}])
    assert result["source_asset_id"] == source["level_asset_id"]
    parts = {part["name"]: part for part in result["parts"]}
    assert parts["Base"]["posed_center"] == pytest.approx([0, 1, 0])
    assert parts["Tip"]["posed_center"] == pytest.approx([1, 2, 0])
    assert parts["Tip"]["detachable"]
    assert result["vertices"] == source["vertices"] and result["max_edge_error"] < 1e-6
    assert assembly.inspect_figure("Assembly") == source
    args = {k: result[k] for k in ("source_asset_id", "document")}
    review = review_publication(assembly.project_root, "ingest_dcc_rig", args)
    with review.guard():
        receipt = assembly.ingest_dcc_rig(**args)
    saved = assembly.export_rig_document(receipt["rig_definition_asset_id"])
    for field in ("controls", "joints", "poses", "deformers", "capture_metadata"):
        assert saved[field] == result["document"][field]
    assert assembly.inspect_figure("Assembly") == source


def test_false_hierarchies_and_tampering_are_rejected(assembly):
    for links in ([{"part": "Tip", "parent": "ghost"}],
                  [{"part": "Tip", "parent": "Link"}, {"part": "Link", "parent": "Tip"}],
                  [{"part": "Tip"}, {"part": "Tip"}], [{"part": "Bad"}]):
        with pytest.raises(ValueError):
            assembly.preview_figure_rig("Assembly", links=links)
    result = assembly.preview_figure_rig("Assembly")
    args = {k: deepcopy(result[k]) for k in ("source_asset_id", "document")}
    args["document"]["joints"][0]["position"][0] += 1
    with pytest.raises(ValueError):
        review_publication(assembly.project_root, "ingest_dcc_rig", args)
    obj = next((Path(assembly.project_root) / "Assets/Figures/Assembly").glob("*.obj"))
    obj.write_bytes(b"v 0 0 0")
    with pytest.raises(ValueError):
        assembly.preview_figure_rig("Assembly")

def test_pose_view_and_native_import_can_be_undone(assembly):
    from tech_connector.ui.game_engine.figure_pose_dialog import render_projections
    review = assembly.preview_figure_rig("Assembly", pose=[{"part":"Tip", "rotate":[0, 0, 30]}])
    views = render_projections(assembly.inspect_figure("Assembly"), review)
    assert len(views) == 3
    assert all(image.width() >= 320 and not image.isNull() for image in views)
    assert views[0] != views[1]
    record = assembly.ingest_dcc_rig(review["source_asset_id"], review["document"])
    assert assembly.export_rig_document(record["rig_definition_asset_id"])["poses"] == review["document"]["poses"]
    undo = assembly.undo_last_editor_operation()
    assert undo["status"] == "undone"
    assert not any(assembly.database.asset(k) for k in record["asset_ids"])
    assert assembly.redo_last_editor_operation(undo["token"])["status"] == "redone"
    assert assembly.export_rig_document(record["rig_definition_asset_id"])["poses"] == review["document"]["poses"]
    assert assembly.inspect_figure("Assembly")["level_asset_id"] == review["source_asset_id"]


def test_dev_figure_dialog_uses_startup_policy(tmp_path, monkeypatch):
    from tech_connector.ui.game_engine.figure_dialog import _api
    TCEditorAPI(tmp_path)
    monkeypatch.setenv("TECH_CONNECTOR_DEV_LICENSE_BYPASS", "1")
    assert not _api(tmp_path, None).require_entitlement
    monkeypatch.delenv("TECH_CONNECTOR_DEV_LICENSE_BYPASS")
    assert _api(tmp_path, None).require_entitlement
    monkeypatch.setenv("TECH_CONNECTOR_DEV_LICENSE_BYPASS", "1")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    assert _api(tmp_path, None).require_entitlement


def test_native_pose_clip_is_reopened_before_exchange(assembly):
    from tech_connector.game_engine.assets.mesh_lod_readback import _inspect_glb

    preview = assembly.preview_figure_rig("Assembly", pose=[{"part": "Tip", "rotate": [0, 0, 44]}])
    record = assembly.ingest_dcc_rig(preview["source_asset_id"], preview["document"])
    glb = assembly.figure_glb_bytes(record["rig_definition_asset_id"])
    assert _inspect_glb(glb, require_animation=True) == (36, ["Base", "Link", "Tip"])
    assert assembly.figure_glb_bytes(record["rig_definition_asset_id"]) == glb
    obj = next((Path(assembly.project_root) / "Assets/Figures/Assembly").glob("*.obj"))
    obj.write_bytes(b"v 0 0 0")
    with pytest.raises(ValueError):
        assembly.figure_glb_bytes(record["rig_definition_asset_id"])


def _make_character(api, kind):
    from tech_connector.services.prompt.figure_design import figure_parameters

    form = dict(build="regular", pose="stride", tail="plume", horns=True,
                wings=True, ears="pointed", scarf=True)
    if kind == "character":
        form.update(outfit="armor", hair="bob")
    else:
        form.update(snout="long", markings="stripes", crest=True)
    design = dict(name="Figure", kind=kind, form=form, style={"preset": "low_poly"})
    api.build_figure(**figure_parameters(design))


@pytest.mark.parametrize("variant", ["studio", "portable", "quadruped"])
def test_character_template_survives_pose_save_and_exchange(tmp_path, monkeypatch, variant):
    import numpy as np
    from tech_connector.game_engine.authoring import studio_biped, tc_rig_template_service as templates
    from tech_connector.game_engine.assets.mesh_lod_readback import _inspect_glb

    if variant == "studio" and not Path(studio_biped.DEFAULT_STUDIO_BIPED_TEMPLATE).is_file():
        pytest.skip("Studio ArtSource is optional")
    if variant == "portable":
        monkeypatch.setattr(studio_biped, "DEFAULT_STUDIO_BIPED_TEMPLATE", str(tmp_path / "missing.ma"))
    api = TCEditorAPI(tmp_path)
    quad = variant == "quadruped"
    _make_character(api, "creature" if quad else "character")
    name = "Leg_Fore_L" if quad else "Sleeve_L"
    target = "L_front_shoulder" if quad else "LeftArm"
    preview = api.preview_figure_rig("Figure", pose=[{"part": name, "rotate": [0, 0, -25]}])
    parts = {p["name"]: p for p in preview["parts"]}
    doc = preview["document"]
    rows = templates.expanded_tc_rig_template_joints(templates.default_character_template(quad))
    assert [(j["name"], j["parent"]) for j in doc["joints"]] == [(j["id"], j["parent"]) for j in rows]
    assert len(doc["controls"]) == len(rows) == {"studio": 292, "portable": 107, "quadruped": 97}[variant]
    assert parts[name]["joint"] == next(r["id"] for r in rows if r.get("slot") == target)
    assert parts[name]["pivot"][0] > 0
    moving = {k for k, v in parts.items() if v["moved_vertices"]}
    assert moving == ({"Leg_Fore_L", "Paw_Fore_L"} if quad else
                      {"Sleeve_L", "Cuff_L", "Pauldron_L", "Hand_L", "Thumb_L"})
    joints = {j["name"]: j["position"] for j in doc["joints"]}
    for prefix, part in ([("front_L", "Paw_Fore_L"), ("hind_R", "Paw_Hind_R")] if quad else
                         [("l", "Boot_L"), ("r", "Boot_R")] if variant == "studio" else []):
        assert np.allclose(joints[prefix + "_ankle_RFL"], parts[part]["pivot"])
    for skin in doc["deformers"]:
        assert skin["constant_weights"] == {parts[skin["mesh"]]["joint"]: 1.}
    receipt = api.ingest_dcc_rig(preview["source_asset_id"], doc)
    if variant == "portable":
        monkeypatch.undo()  # A studio install later must not change the approved skeleton.
    asset = receipt["rig_definition_asset_id"]
    assert api.export_rig_document(asset)["joints"] == doc["joints"]
    glb = api.figure_glb_bytes(asset)
    assert _inspect_glb(glb, require_animation=True)[1] == sorted(joints)
    # The same rest pose must be editable in applications using local joint axes.
    import json
    import struct
    from tech_connector.game_engine.authoring.rig_evaluation_service import _column_matrix_from_quaternion
    from tech_connector.game_engine.authoring.tc_rig_template_service import _joint_matrix

    model = json.loads(glb[20:20+struct.unpack_from("<I", glb, 12)[0]])
    nodes = {n["name"]: n for n in model["nodes"]}
    for row in rows:
        local_axes = _column_matrix_from_quaternion(nodes[row["id"]]["rotation"]).T
        np.testing.assert_allclose(local_axes, np.asarray(_joint_matrix(row)).reshape(4, 4)[:3, :3], atol=1e-9)


def test_shared_joint_edits_and_invalid_targets(tmp_path):
    api = TCEditorAPI(tmp_path)
    _make_character(api, "creature")
    with pytest.raises(ValueError, match="Unknown template joint"):
        api.preview_figure_rig("Figure", links=[{"part": "Nose", "joint": "unknown"}])
    with pytest.raises(ValueError, match="Conflicting rotations"):
        api.preview_figure_rig("Figure", pose=[{"part": "Eye_R", "rotate": [0, 4, 0]},
                                               {"part": "Iris_R", "rotate": [0, 6, 0]}])
    with pytest.raises(ValueError, match="Conflicting pivots"):
        api.preview_figure_rig("Figure", links=[{"part": "Eye_R", "pivot": [0, 0, 0]},
                                                {"part": "Iris_R", "pivot": [1, 1, 1]}])
    preview = api.preview_figure_rig("Figure", links=[{"part": "Nose", "joint": "jaw"}],
                                     pose=[{"part": "jaw", "rotate": [25, 0, 0]}])
    assert {p["name"] for p in preview["parts"] if p["moved_vertices"]} == {"Nose"}


def test_old_part_rig_can_still_be_reopened(tmp_path):
    from tech_connector.game_engine.authoring.figure_rig import preview_figure_rig

    api = TCEditorAPI(tmp_path)
    _make_character(api, "character")
    old = preview_figure_rig("Figure", project_root=tmp_path, template_id="parts")
    assert "template_id" not in old["document"]["capture_metadata"]
    receipt = api.ingest_dcc_rig(old["source_asset_id"], old["document"])
    assert api.figure_glb_bytes(receipt["rig_definition_asset_id"]).startswith(b"glTF")


@pytest.mark.parametrize("family", ["biped", "quadruped"])
def test_template_lookup_creates_an_editable_skeleton_without_assuming_mesh_names(tmp_path, family):
    import numpy as np
    from tech_connector.services import engine_editor_operation_service as ops
    from tech_connector.game_engine.authoring.tc_rig_template_service import (
        default_character_template, expanded_tc_rig_template_joints,
    )
    from tech_connector.game_engine.authoring.rig_evaluation_service import _compose_matrix

    key = "editor.inspect_character_template"
    op = registered_dcc_operation("tech_connector", key)
    assert op.context_read_safe and not op.mutates_project
    assert validate_dcc_operation_arguments("tech_connector", key, {"family": "other"})
    data = ops.call_inspect_character_template(project_root=str(tmp_path), family=family)
    assert not list(tmp_path.iterdir())
    rows = expanded_tc_rig_template_joints(default_character_template(family == "quadruped"))
    api = TCEditorAPI(tmp_path)
    skeleton = api.create_skeleton("Reference", bones=data["bones"])
    asset = api.build_modular_fk_control_rig(skeleton.asset_id)
    reopened = TCEditorAPI(tmp_path)
    controls = {c["id"]: c for c in reopened.control_rig_controls(asset["asset_id"])}
    assert set(controls) == {"FK_" + r["id"] for r in rows}
    world = {}
    for row in rows:
        parent = row["parent"]
        ctrl = controls["FK_" + row["id"]]
        assert ctrl["parent_id"] == ("FK_" + parent if parent else "")
        values = ctrl["default_value"]
        local = _compose_matrix(values["translation"], values["rotation"], values["scale"])
        matrix = world[row["id"]] = local @ world[parent] if parent else local
        if "world_position" in row:
            np.testing.assert_allclose(matrix[3, :3] * 100, row["world_position"], atol=1e-6)
