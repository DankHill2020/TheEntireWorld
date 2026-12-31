"""Closed and segmented meshes for the existing rig.place_joints path."""
import copy

import numpy as np
import pytest

from tech_connector.game_engine.authoring.tc_rigging_host_adapter import TCRiggingHostAdapter
from tech_connector.game_engine.scene.federated_scene_service import IDENTITY_MATRIX


def prism(x, y, z):
    vertices = [[a, b, c] for c in z for b in y for a in x]
    faces = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    return vertices, faces


def joined(*parts):
    points, faces = [], []
    for vertices, polygons in parts:
        faces.extend([[i + len(points) for i in face] for face in polygons])
        points.extend(vertices)
    return points, faces


def graph():
    adapter = TCRiggingHostAdapter()
    parent = ""
    for name in ("root", "elbow", "wrist", "finger"):
        offset = list(IDENTITY_MATRIX)
        offset[13] = 1 if parent else 0
        parent = adapter.graph.add_joint(name, joint_id=name, parent_id=parent, local_matrix=offset)
    return adapter, {"definition": {"slots": {n: n for n in adapter.graph.joints}}}


def test_selective_edit_preserves_approved_descendants():
    adapter, args = graph()
    args.update(positions={"elbow": [1, 1, 0]}, selected_slots=["elbow"],
                orient_to_child=True, locked_slots=["wrist"])
    initial = adapter.graph.evaluate_local().world_matrices
    preview = adapter.execute("rig.place_joints", dict(args, preview=True))
    assert preview.ok and not preview.data["applied"]
    assert adapter.graph.evaluate_local().world_matrices == initial
    actual = adapter.execute("rig.place_joints", args)
    assert actual.ok, actual.message
    world = adapter.graph.evaluate_local().world_matrices
    for name in ("root", "wrist", "finger"):
        np.testing.assert_allclose(world[name], initial[name], atol=1e-8)
    np.testing.assert_allclose(world["elbow"][12:15], [1, 1, 0])
    np.testing.assert_allclose(world["elbow"][:3], [-2**-0.5, 2**-0.5, 0], atol=1e-8)
    assert actual.data["verified"]


@pytest.mark.parametrize("position", [[1, 1], [1, float("inf"), 0], [0, 1, 2, 3]])
def test_invalid_edit_is_atomic(position):
    adapter, args = graph()
    original = copy.deepcopy(adapter.graph.joints)
    args.update(positions={"root": [2, 0, 0], "elbow": position})
    assert not adapter.execute("rig.place_joints", args).ok
    assert original == adapter.graph.joints


@pytest.mark.parametrize("scale", [0.01, 1.0, 100.0])
def test_local_sections_follow_asymmetric_proportions(scale):
    from tech_connector.game_engine.authoring.joint_placement import fit_joint_positions

    verts, faces = joined(prism([-2, 2], [0, 1], [-2, 1]), prism([-1, 2], [1.1, 4], [0, 2]))
    fit = fit_joint_positions({"pelvis": [0, 0, 0], "neck": [0, 2, 0]},
                              np.array(verts) * scale, faces, parents={"neck": "pelvis"})
    pelvis, neck = [np.array(fit["positions"][k]) / scale for k in ("pelvis", "neck")]
    assert 0 < pelvis[1] < 1 and 1.1 < neck[1] < 4
    np.testing.assert_allclose(pelvis[[0, 2]], [0, -0.5])
    np.testing.assert_allclose(neck[[0, 2]], [0.5, 1])


def test_reject_open_geometry_in_surface_mode():
    adapter, args = graph()
    verts, faces = prism([-1, 1], [0, 3], [-1, 1])
    mesh = adapter.graph.add_node("mesh", "dag.mesh", attributes={"vertices": verts, "faces": faces[:-1]})
    args.update(mesh=mesh, solver="surface")
    before = copy.deepcopy(adapter.graph.joints)
    result = adapter.execute("rig.place_joints", args)
    assert not result.ok and "closed" in result.message
    assert adapter.graph.joints == before


def test_bounds_fallback_and_mesh_world_transform():
    adapter, args = graph()
    verts, faces = prism([-2, 2], [0, 6], [-1, 1])
    matrix = list(IDENTITY_MATRIX)
    matrix[12] = 8
    mesh = adapter.graph.add_node("mesh", "dag.mesh", attributes={"vertices": verts, "faces": faces, "matrix": matrix})
    args.update(mesh=mesh, solver="surface")
    result = adapter.execute("rig.place_joints", args)
    assert result.ok, result.message
    assert result.data["verified"]
    for p in result.data["positions"].values():
        assert p[0] == pytest.approx(8) and 0 < p[1] < 6
    args.update(mesh=adapter.graph.add_node("proxy", "dag.mesh", attributes={"bounds": {"min": [-1, 0, -1], "max": [1, 2, 1]}}), solver="bounds", preview=True)
    assert adapter.execute("rig.place_joints", args).data["positions"]["finger"] == [0, 2, 0]


def test_curved_mesh_uses_existing_workspace_and_preserves_asymmetric_landmark():
    from tech_connector.game_engine.authoring.procedural_mesh_service import (
        create_uv_sphere_mesh, mesh_to_data, transform_mesh,
    )
    from tech_connector.game_engine.authoring.rigging_workspace_service import RiggingWorkspaceController

    adapter, args = graph()
    mesh = transform_mesh(create_uv_sphere_mesh(2, 24, 12), translation=(0, 1.5, 0))
    args.update(mesh=adapter.graph.add_node("mesh", "dag.mesh", attributes=mesh_to_data(mesh)),
                selected_slots=["root", "elbow", "wrist"], locked_slots=["root"],
                landmark_points={"elbow": [0.3, 1.25, -0.2]})
    controller = RiggingWorkspaceController(adapter)
    before = adapter.graph.evaluate_local().world_matrices
    report = controller.run("rig.place_joints", **args)
    assert report.ok and report.data["verified"], report.message
    assert report.data["solver"] == "surface"
    assert set(report.data["sections"]) == {"elbow", "wrist"}
    assert report.data["sections"]["elbow"]["landmark"]
    after = adapter.graph.evaluate_local().world_matrices
    np.testing.assert_allclose(after["elbow"][12:15], [0.3, 1.25, -0.2])
    for joint in ("root", "finger"):
        np.testing.assert_allclose(after[joint], before[joint], atol=1e-8)
    round_trip = type(adapter.graph).from_dict(adapter.graph.to_dict()).evaluate_local()
    for joint in after:
        np.testing.assert_allclose(round_trip.world_matrices[joint], after[joint])


@pytest.mark.parametrize("bad", [
    {"landmark_points": {"root": [0, 9, 0]}},
    {"landmark_points": {"wrist": [0, 1, 0]}, "locked_slots": ["wrist"]},
    {"landmark_points": {"wrist": [0, 1, 0], "elbow": [0, 1, 0]}},
    {"selected_slots": ["unknown"]},
    {"selected_slots": []},
])
def test_invalid_refit_never_applies(bad):
    adapter, args = graph()
    vertices, faces = prism([-1, 1], [0, 3], [-1, 1])
    args.update(mesh=adapter.graph.add_node("mesh", "dag.mesh", attributes={"vertices": vertices, "faces": faces}), **bad)
    original = copy.deepcopy(adapter.graph.joints)
    result = adapter.execute("rig.place_joints", args)
    assert not result.ok and adapter.graph.joints == original


def test_interrupted_write_restores_edited_matrices(monkeypatch):
    adapter, args = graph()
    before = copy.deepcopy(adapter.graph.joints)
    original = adapter._apply_joint_world_matrices

    def interrupt(targets):
        original(targets)
        raise RuntimeError("Interrupted after joint write")

    monkeypatch.setattr(adapter, "_apply_joint_world_matrices", interrupt)
    args.update(positions={"root": [0, 0.5, 0]}, selected_slots=["root"])
    result = adapter.execute("rig.place_joints", args)
    assert not result.ok and "Interrupted" in result.message
    assert adapter.graph.joints == before
    for node, joint in before.items():
        assert adapter.graph.nodes[node]["attributes"]["matrix"] == joint["local_matrix"]


def test_non_symmetric_legs_follow_local_sections():
    from tech_connector.game_engine.authoring.joint_placement import fit_joint_positions

    points, faces = joined(prism([-1.5, -1], [0, 3], [-0.5, 0.25]),
                           prism([0.5, 1.5], [0, 2.6], [-0.15, 0.45]))
    source = {"L_Hip": [-1, 1, 0], "L_Knee": [-1, 0.5, 0],
              "R_Hip": [1, 0.8, 0], "R_Knee": [1, 0, 0]}
    fit = fit_joint_positions(source, points, faces, parents={"L_Knee": "L_Hip", "R_Knee": "R_Hip"})
    assert fit["positions"]["R_Knee"][0] == pytest.approx(1)
    assert fit["positions"]["L_Knee"][0] == pytest.approx(-1.25)
    assert fit["positions"]["R_Knee"][2] == pytest.approx(0.15)
    assert fit["positions"]["L_Knee"][2] == pytest.approx(-0.125)


def test_joint_placement_options_are_discoverable():
    from tech_connector.game_engine.authoring.rigging_workspace_service import RIGGING_CAPABILITIES

    inputs = RIGGING_CAPABILITIES["rig.place_joints"].optional_inputs
    assert {"selected_slots", "locked_slots", "orient_to_child", "landmark_points"} <= set(inputs)


def test_reference_hierarchy_must_be_acyclic():
    from tech_connector.game_engine.authoring.joint_placement import fit_joint_positions

    vertices, faces = prism([-1, 1], [0, 3], [-1, 1])
    with pytest.raises(ValueError, match="cycle"):
        fit_joint_positions({"hip": [0, 0, 0], "knee": [0, 1, 0]}, vertices, faces,
                            parents={"hip": "knee", "knee": "hip"})


@pytest.mark.parametrize("kind", ["character", "creature"])
def test_compiler_hierarchies_cover_every_optional_group(kind):
    from itertools import product
    from blender_tools.biped_form import build_biped
    from blender_tools.creature_form import build_creature
    from blender_tools.figure_profiles import figure_parents

    creature = kind == "creature"
    builder = build_creature if creature else build_biped
    variants = (("short", "beak"), ("plain", "stripes", "patches"), (True, False)) if creature else (
        ("crop", "bob", "crest", "bald"), ("jacket", "tunic", "armor"), (False,))
    for eyes, scarf, tail, wings, horns, (hair, outfit, crest) in product(
            ("none", "pointed"), (True, False), ("short", "none"),
            (True, False), (True, False), product(*variants)):
        form = dict(build="regular", head_scale=1, eye_scale=1, pose="stride", ears=eyes,
                    scarf=scarf, tail=tail, wings=wings, horns=horns)
        if creature:
            form.update(snout=hair, markings=outfit, crest=crest)
        else:
            form.update(hair=hair, outfit=outfit)
        names = []
        builder(form, lambda name, *args: names.append(name))
        parents = figure_parents(reversed(names))
        assert set(parents) == set(names)
        assert parents["Body"] == "" and parents["Head"] == "Body"
        for name in names:
            seen = set()
            while name:
                assert name not in seen
                seen.add(name)
                name = parents[name]
            assert "Body" in seen
        for side in ("L", "R"):
            assert parents["Eye_" + side] == "Head"
            assert parents["Iris_" + side] == "Eye_" + side
            if creature:
                for label in ("Hind_", "Fore_"):
                    assert parents["Paw_" + label + side] == "Leg_" + label + side
                    assert parents["Leg_" + label + side] == "Body"
            else:
                assert parents["Hand_" + side] == "Cuff_" + side
                assert parents["Cuff_" + side] == "Sleeve_" + side
                assert parents["Sleeve_" + side] == "Body"
                assert parents["Leg_" + side] == "Body"
        assert not figure_parents(names + ["Extra"])
        assert not figure_parents(names + ["Body"])
        assert not figure_parents(set(names) - {"Eye_R"})
    assert not figure_parents(["Head", "Body", "Tail"])
