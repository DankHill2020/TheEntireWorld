"""Check native rigs against the authored skeleton, independent of Maya binaries."""
from pathlib import Path

import numpy as np
import pytest

from tech_connector.game_engine.authoring import tc_rig_template_service as template
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph


def test_quadruped_keeps_authored_slots_and_rest_pose():
    rows = template.expanded_tc_rig_template_joints(template.DEFAULT_TC_QUADRUPED_TEMPLATE)
    assert len(rows) == len({r["slot"] for r in rows}) == 97
    assert sum(r.get("category") == "helper" for r in rows) == 24
    graph = EditableRigGraph()
    result = template.instantiate_tc_rig_template(
        graph, template_path=template.DEFAULT_TC_QUADRUPED_TEMPLATE, namespace="Wolf")
    assert result["root_joints"] == ["Wolf:origin"]
    world = graph.evaluate_local().world_matrices
    for row in rows:
        node = result["joint_map"][row["slot"]]
        assert node == "Wolf:" + row["id"]
        par = row["parent"]
        assert graph.joints[node]["parent_id"] == ("Wolf:" + par if par else "")
        np.testing.assert_allclose(world[node][12:15], row["world_position"], atol=1e-7)
    assert result["joint_map"]["L_front_elbow"] == "Wolf:front_L_elbow"
    assert result["joint_map"]["R_hind_hock"] == "Wolf:hind_R_hock"
    assert graph.joints["Wolf:front_R_shoulder"]["parent_id"] == "Wolf:spine_03"
    assert graph.joints["Wolf:hind_L_hip"]["parent_id"] == "Wolf:root"
    # The positive local X direction of tail_01 points back down world -Z.
    np.testing.assert_allclose(world["Wolf:tail_01"][:3], [0, 0, -1], atol=1e-8)
    assert world["Wolf:tail_04"][14] < world["Wolf:tail_01"][14] - 29


def test_default_biped_and_quadruped_can_share_a_graph():
    graph = EditableRigGraph()
    biped = template.instantiate_tc_rig_template(graph)
    assert biped["joint_map"]["Hips"] == "tc_hips"
    original = graph.evaluate_local().world_matrices
    path = template.DEFAULT_TC_QUADRUPED_TEMPLATE
    template.instantiate_tc_rig_template(graph, template_path=path)
    world = graph.evaluate_local().world_matrices
    for key in biped["joint_ids"]:
        assert original[key] == world[key]
    with pytest.raises(ValueError, match="already present"):
        template.instantiate_tc_rig_template(graph, template_path=path)


def test_regeneration_matches_bundled_template():
    import json
    from tech_connector.scripts.build_quadruped_template import convert_joint_template

    assert convert_joint_template() == json.loads(Path(template.DEFAULT_TC_QUADRUPED_TEMPLATE).read_text())
    rows = template.expanded_tc_rig_template_joints(template.DEFAULT_TC_QUADRUPED_TEMPLATE)
    positions = {row["slot"]: row["world_position"] for row in rows}
    for slot, target in {"spine_02": [0, 53, 3], "head": [0, 77, 34],
                         "L_front_paw": [10, 3, 31], "R_hind_paw": [-11, 3, -43]}.items():
        np.testing.assert_allclose(positions[slot], target, atol=1e-5)


def test_hik_facade_checks_type_and_round_trips(monkeypatch):
    from tech_connector.services.dcc import tc_hik_ui_host as host
    graph = EditableRigGraph()
    monkeypatch.setattr(host, "_context", None)
    callbacks = []
    host.bind_tc_hik_host(graph, refresh_callback=lambda: callbacks.append("refresh"))
    with pytest.raises(ValueError):
        host.rig_template.load_quadruped_rig_template(template.DEFAULT_TC_BIPED_TEMPLATE)
    with pytest.raises(ValueError):
        host.rig_template.load_quadruped_rig_template(reference=True)
    assert not graph.joints and callbacks == []
    result = host.rig_template.load_quadruped_rig_template(namespace="Fox")
    assert result["ok"] and result["leg_count"] == 4
    assert result["rfl_joint_count"] == 24 and result["joint_count"] == 97
    assert result["quadruped_roots"] == ["Fox:root"] and callbacks == ["refresh"]
    restored = EditableRigGraph.from_dict(graph.to_dict())
    assert restored.evaluate_local().world_matrices == graph.evaluate_local().world_matrices


def test_character_template_defaults_prefer_studio_but_keep_biped_portable(tmp_path, monkeypatch):
    from tech_connector.game_engine.authoring import studio_biped

    path = tmp_path / "studio.ma"
    monkeypatch.setattr(studio_biped, "DEFAULT_STUDIO_BIPED_TEMPLATE", str(path))
    assert template.default_character_template() == template.DEFAULT_TC_BIPED_TEMPLATE
    assert template.default_character_template(True) == template.DEFAULT_TC_QUADRUPED_TEMPLATE
    path.touch()
    assert template.default_character_template() == str(path)
    assert template.default_character_template(True) == template.DEFAULT_TC_QUADRUPED_TEMPLATE
    assert template.load_tc_rig_template()["id"] == "tc_biped_v1"


def test_biped_picker_rejects_quad_and_counts_actual_reverse_feet(monkeypatch):
    from tech_connector.services.dcc import tc_hik_ui_host as host

    graph = EditableRigGraph()
    monkeypatch.setattr(host, "_context", None)
    host.bind_tc_hik_host(graph)
    with pytest.raises(ValueError, match="quadruped"):
        host.rig_template.load_biped_rig_template(template.DEFAULT_TC_QUADRUPED_TEMPLATE)
    assert not graph.joints
    generic = host.rig_template.load_biped_rig_template(template.DEFAULT_TC_BIPED_TEMPLATE)
    assert generic["rfl_joint_count"] == 0 and generic["roll_joint_count"] > 0
    chosen = host.rig_template.load_biped_rig_template(namespace="Hero")
    assert chosen["rfl_joint_count"] == sum(j.endswith("_RFL") for j in chosen["joint_ids"])
