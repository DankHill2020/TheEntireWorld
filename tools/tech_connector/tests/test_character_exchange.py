"""Read the binary take and evaluate a skinned vertex without Garden's posing code."""
import json
import struct

import numpy as np
import pytest

from tech_connector.game_engine.authoring.character_exchange import character_glb_bytes
from tech_connector.game_engine.authoring.rig_evaluation_service import _column_matrix_from_quaternion


_POINTS = [[1., 1., 0.], [1., 2., 0.], [0., 1., 0.]]
_UVS = [[1., 0.], [1., 1.], [0., 0.]]


def _document():
    return dict(
        name="Hinge", capture_metadata={"family": "biped", "template_id": "example"}, mapping={},
        joints=[dict(name="root", parent="", position=[0, 0, 0],
                     local_bind_axes=[[1, 0, 0], [0, 0, 1], [0, -1, 0]]),
                dict(name="arm", parent="root", position=[0, 1, 0],
                     local_bind_axes=[[0, -1, 0], [1, 0, 0], [0, 0, 1]])],
        deformers=[dict(weights=[dict(root=.5, arm=.5), dict(arm=1.), dict(root=1.)])],
        blend_shapes=[dict(name="Bulge", target_id="Bulge", frames=[dict(deltas={"0": [.2, 0, 0]})])],
        pose_space_deformers=[dict(name="Flex", target_id="Bulge", center={"arm.0": -1.},
                                   kernel="wendland", radius=1.)],
        test_poses=[dict(name="Bend", pose=dict(fk=dict(arm=[0., 0., 90.]))),
                    dict(name="Move", pose=dict(translation=[1., 0., 0.]))])


def test_binary_take_reproduces_bend_and_corrected_skin():
    glb = character_glb_bytes(_document(), _POINTS, [[0, 1, 2]], uvs=_UVS)
    header, = struct.unpack_from("<I", glb, 12)
    scene = json.loads(glb[20:20 + header])

    def read(index):
        data = scene["accessors"][index]
        view = scene["bufferViews"][data["bufferView"]]
        dtype = {5126: "<f4", 5125: "<u4", 5123: "<u2"}[data["componentType"]]
        return np.frombuffer(glb, dtype=dtype, count=view["byteLength"] // np.dtype(dtype).itemsize,
                             offset=28+header+view["byteOffset"]).reshape(data["count"], -1)

    primitive = scene["meshes"][0]["primitives"][0]
    attr = primitive["attributes"]
    np.testing.assert_array_equal(read(primitive["indices"]).ravel(), [0, 1, 2])
    np.testing.assert_allclose(read(attr["TEXCOORD_0"]), _UVS)
    clip, = scene["animations"]
    assert [p["frame"] for p in clip["extras"]["poses"]] == [12, 36]
    tracks = {}
    for channel in clip["channels"]:
        target = channel["target"]
        sampler = clip["samplers"][channel["sampler"]]
        path = target["path"]
        times = read(sampler["input"]).ravel()
        np.testing.assert_allclose(times, np.linspace(0., 2., 49 if path == "weights" else 5))
        tracks[target["node"], path] = read(sampler["output"])
    weights = tracks[2, "weights"].ravel()
    np.testing.assert_allclose(weights[[0, 12, 24, 36, 48]], [0., 1., 0., 0., 0.])
    assert 0 < weights[6] < .2
    assert weights[6] == weights[18]

    inverse = read(scene["skins"][0]["inverseBindMatrices"]).reshape(-1, 4, 4)
    for step, expected in enumerate(([1., 1., 0.], [.6, 1.6, 0.], [1., 1., 0.],
                                      [2., 1., 0.], [1., 1., 0.])):
        world = []
        for i, node in enumerate(scene["nodes"][:2]):
            local = np.eye(4)
            q = tracks[i, "rotation"][step] if (i, "rotation") in tracks else node["rotation"]
            local[:3, :3] = _column_matrix_from_quaternion(q).T
            local[3, :3] = tracks[0, "translation"][step] if not i else node["translation"]
            world.append(local if not i else local @ world[0])
        offset = read(primitive["targets"][0]["POSITION"])[0] * weights[12*step]
        point = np.r_[read(attr["POSITION"])[0] + offset, 1.]
        skinned = sum(w * (point @ inverse[j] @ world[j])
                      for j, w in zip(read(attr["JOINTS_0"])[0], read(attr["WEIGHTS_0"])[0]))
        np.testing.assert_allclose(skinned[:3], expected, atol=1.e-6)


def test_export_rejects_lost_influences_or_driver_references():
    doc = _document()
    doc["deformers"][0]["weights"][1] = {"unknown": 1.}
    with pytest.raises(ValueError, match="influences"):
        character_glb_bytes(doc, _POINTS, [[0, 1, 2]])
    doc = _document()
    doc["pose_space_deformers"] = []
    with pytest.raises(ValueError, match="driver"):
        character_glb_bytes(doc, _POINTS, [[0, 1, 2]])
