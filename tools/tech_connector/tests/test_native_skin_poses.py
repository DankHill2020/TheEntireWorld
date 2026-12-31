"""Native bind and pose verification in isolation, without a DCC or a model."""
from dataclasses import replace
import json
import math

import pytest

from tech_connector.services.dcc import skinning_tool_service as skin


def move(dx):
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, dx, 0, 0, 1]


@pytest.mark.parametrize("size", [0.002, 1.0, 100.0])
@pytest.mark.parametrize("rigid", [True, False])
def test_disconnected_parallel_sheets_ignore_interleaved_vertex_numbers(size, rigid):
    points = [(size*x, size*y, size*z) for x, y in [(0, 0), (1, 0), (0, 1)] for z in [0, .01]]
    faces = [(0, 2, 4), (1, 3, 5)]
    bones = [skin.SkinInfluence("a", points[0]), skin.SkinInfluence("b", points[1])]
    bound = skin.auto_skin_cluster(mesh_id="pair", vertices=points, faces=faces, influences=bones,
                                   rigid=rigid, smooth_iterations=3)
    assert bound.ok
    assert [row.weights for row in bound.cluster.vertex_weights] == [{"a": 1.0}, {"b": 1.0}] * 3
    observation = skin.inspect_skin_poses(bound.cluster, vertices=points, faces=faces,
                                          poses={"separate": {"b": move(size)}})
    assert observation["ok"]
    assert observation["poses"]["separate"]["moved_vertices"] == 3
    assert observation["poses"]["separate"]["max_stretch"] == pytest.approx(1)


POINTS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
FACES = [(0, 1, 2), (0, 2, 3)]
CHECK = dict(vertices=POINTS, faces=FACES, poses={"retract": {"a": move(1)}, "extend": {"a": move(-5)}})


def broken(locked=False):
    return skin.SkinClusterState("plate", (skin.SkinInfluence("a"), skin.SkinInfluence("b", locked=locked)),
                                 tuple(skin.SkinVertexWeights(i, {"b" if i == 1 else "a": 1.0}) for i in range(4)))


def test_detect_bad_poses_and_correct_only_the_rogue_weight():
    cluster = broken()
    before = skin.inspect_skin_poses(cluster, **CHECK)
    assert not before["ok"]
    assert before["poses"]["retract"]["collapsed_edges"]
    assert before["poses"]["extend"]["max_stretch"] == pytest.approx(6.0)
    result = skin.repair_skin_weights(cluster, **CHECK)
    assert result.ok and result.changed_vertices == (1,)
    assert cluster.vertex_weights[1].weights == {"b": 1}
    assert result.cluster.vertex_weights[1].weights == {"a": 1}
    assert skin.inspect_skin_poses(result.cluster, **CHECK)["ok"]
    assert skin.repair_skin_weights(result.cluster, **CHECK).changed_vertices == ()
    json.dumps(result.to_dict(), allow_nan=False)


def test_preserve_lock_refuse_replacement_when_pose_still_fails():
    for cluster, kwargs in [(broken(locked=True), {}), (broken(), {"region_influences": {1: ["b"]}})]:
        result = skin.repair_skin_weights(cluster, **CHECK, **kwargs)
        assert not result.ok and result.cluster is cluster and not result.changed_vertices


def test_native_regions_and_joint_parent_survive_and_do_not_bleed():
    joints = [dict(name="root", position=[0, 0, 0]), dict(name="tip", position=[1, 0, 0], parent="root")]
    result = skin.auto_skin_cluster(mesh_id="plate", vertices=POINTS, faces=FACES, influences=joints,
                                    region_influences={"0": ["tip"], 2: ["root"]})
    assert result.cluster.influences[1].metadata["parent_id"] == "root"
    assert result.cluster.vertex_weights[0].weights == {"tip": 1}
    assert result.cluster.vertex_weights[2].weights == {"root": 1}
    with pytest.raises(ValueError):
        skin.auto_skin_cluster(mesh_id="plate", vertices=POINTS, faces=FACES, influences=joints, rigid=True,
                               region_influences={0: ["tip"], 2: ["root"]})


@pytest.mark.parametrize("bad", [{}, {"other": 1}, {"a": .25}, {"a": 1.2, "b": -.2}, {"a": math.nan}])
def test_malformed_rows_never_count_as_ready_or_verified(bad):
    cluster = broken()
    invalid = replace(cluster, vertex_weights=(skin.SkinVertexWeights(0, bad), *cluster.vertex_weights[1:]))
    assert not skin.skin_cluster_summary(invalid)["engine_ready"]
    assert not skin.inspect_skin_poses(invalid, **CHECK)["ok"]


@pytest.mark.parametrize("args", [dict(poses={}), dict(poses={"x": {"typo": move(1)}}),
                                  dict(poses={"x": {"a": move(math.inf)}}), dict(faces=[(0, 2, -1)])])
def test_invalid_inspection_inputs_fail_closed(args):
    with pytest.raises(ValueError):
        skin.inspect_skin_poses(broken(), **{**CHECK, **args})



def test_pose_requires_real_movement_and_detects_triangle_flattening():
    sliding = broken()
    stationary = skin.inspect_skin_poses(sliding, vertices=POINTS, faces=FACES, poses={"still": {"b": move(0)}})
    assert not stationary["ok"] and stationary["issues"] == ["no_movement:still"]
    fold = move(-.5)
    fold[13] = .5
    flattened = skin.inspect_skin_poses(sliding, vertices=POINTS, faces=FACES, poses={"bend": {"b": fold}})
    assert not flattened["ok"]
    assert flattened["poses"]["bend"]["collapsed_edges"] == 0
    assert flattened["poses"]["bend"]["collapsed_triangles"] == 1


def test_rig_transfer_reloads_and_respects_painted_regions(tmp_path):
    result = skin.auto_skin_cluster(mesh_id="plate", vertices=POINTS, faces=FACES, influences=broken().influences,
                                    region_influences={0: ["a"], 1: ["b"], 2: ["a"], 3: ["a"]})
    output = tmp_path / "skin.tcskin"
    skin.save_skin_weights_file(output, result.cluster, vertex_positions=POINTS, faces=FACES)
    state = skin.load_skin_weights_file(output).cluster
    assert not skin.repair_skin_weights(state, **CHECK).ok
    with pytest.raises(ValueError, match="bind surface"):
        skin.inspect_skin_poses(state, **{**CHECK, "vertices": list(reversed(POINTS))})


def test_native_bind_parent_segment_and_limb_rotation_do_not_move_across_gap():
    points = [(x, y, 0) for x in [0, 1, 2, 3, 4] for y in [-.1, .1]]
    quads = [(i, i+1, i+3, i+2) for i in range(0, 8, 2)]
    joints = [{"name": "shoulder", "position": points[0]},
              {"name": "wrist", "position": points[-2], "parent": "shoulder"}]
    result = skin.auto_skin_cluster(mesh_id="limb", vertices=points, faces=quads, influences=joints)
    assert result.cluster.vertex_weights[6].weights["shoulder"] > .5
    assert result.cluster.vertex_weights[8].weights["wrist"] > .5
    # Rotate around an axis through the last joint.
    matrix = [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 3.9, -4.1, 0, 1]
    report = skin.inspect_skin_poses(result.cluster, vertices=points, faces=quads, poses={"turn": {"wrist": matrix}})
    assert report["ok"] and 0 < report["poses"]["turn"]["max_displacement"] < 1


@pytest.mark.parametrize("bad", [[], [{"name": "empty"}], [{"name": "typo", "position": [0, 0]}],
                                 [{"name": "bad", "position": [0, math.inf, 0]}]])
def test_surface_bind_rejects_missing_joint_positions(bad):
    with pytest.raises(ValueError):
        skin.auto_skin_cluster(mesh_id="plate", vertices=POINTS, influences=bad, faces=FACES)


def test_manual_paint_preserves_locked_influences_and_unselected_vertices():
    cluster = skin.SkinClusterState("part", (skin.SkinInfluence("frozen", locked=True),
                                            skin.SkinInfluence("variable"), skin.SkinInfluence("extra")),
                                    tuple(skin.SkinVertexWeights(i, {"frozen": .3, "variable": .7}) for i in range(4)))
    for invalid in ("frozen", "typo"):
        blocked = skin.paint_skin_weight(cluster, vertex_indices=[1], influence=invalid, value=.9)
        assert not blocked.ok and blocked.cluster is cluster
    painted = skin.paint_skin_weight(cluster, vertex_indices=[1], influence="extra", value=.9)
    assert painted.ok
    assert painted.cluster.vertex_weights[1].weights["frozen"] == .3
    assert painted.cluster.vertex_weights[2] == cluster.vertex_weights[2]
    assert sum(painted.cluster.vertex_weights[1].weights.values()) == pytest.approx(1)
