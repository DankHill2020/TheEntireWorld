"""Exercise the bundled character's production mesh and side-facing editor view."""

from array import array
from pathlib import Path

import numpy as np

from tech_connector.game_engine.assets import AssetDatabase
from tech_connector.game_engine.assets.default_character_service import _build_character_binding, _john_outfit_body_faces
from tech_connector.game_engine.scene.native_fbx_service import NativeFbxAsset
from tech_connector.game_engine.authoring.game_template_service import GameTemplateService
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene


def _sectioned_character():
    # One section has lost the armature's units and axis. Its vertices have
    # different blends, including a deliberately unnormalized influence.
    identity = np.eye(4)
    basis = np.array([[.01, 0, 0, 0], [0, 0, -.01, 0], [0, .01, 0, 0], [0, 0, 0, 1]])
    tip = identity.copy()
    tip[1, 3] = 100
    rig = {"native_id": "A", "world_matrix": basis.ravel().tolist(),
           "bones": [{"name": "base", "matrix_local": identity.ravel().tolist()},
                     {"name": "end", "matrix_local": tip.ravel().tolist(), "parent": "base"}]}
    meshes = [
        {"native_id": name, "armature_id": "A", "vertex_count": 3, "influence_count": 4,
         "max_influences_per_vertex": 2, "joint_index_offset": 4, "weight_float_offset": 9,
         "world_matrix": matrix.ravel().tolist()}
        for name, matrix in (("sleeve", basis), ("rim", basis), ("buttons", identity))
    ]
    return NativeFbxAsset(
        "sample.fbx", {"armatures": [rig], "meshes": meshes, "unit_scale": 1.0},
        array("f", [0, 100, 0, 1, 75, 0, -1, 100, 0, 2, .25, .75, 1]),
        array("I", [0, 1, 3, 4, 1, 0, 1, 1]),
    )


def test_lost_bind_matrix_recovers_from_sibling_and_skin_evidence():
    native = _sectioned_character()
    binding = _build_character_binding(native, {"sleeve", "rim", "buttons"})
    repair, = binding["bind_space_repairs"]
    assert repair["mesh"] == "buttons" and repair["agreeing_sections"] == 2
    assert repair["median_joint_distance_cm_after"] < 2
    expected = binding["meshes"][0]["bind_geometry_matrix"]
    assert binding["meshes"][2]["bind_geometry_matrix"] == expected
    assert binding["initial_pose"]["objects"][2]["world_matrix"] == expected
    assert native.manifest["meshes"][2]["world_matrix"] == np.eye(4).ravel().tolist()


def test_bind_recovery_rejects_ambiguous_or_intentional_sections():
    def unchanged(native, names=("sleeve", "rim", "buttons")):
        original = native.build_deformation_binding()
        checked = _build_character_binding(native, set(names))
        assert not checked["bind_space_repairs"]
        np.testing.assert_equal(checked["meshes"], original["meshes"])
        np.testing.assert_equal(checked["initial_pose"], original["initial_pose"])

    unchanged(_sectioned_character(), ("buttons", "rim"))
    native = _sectioned_character()
    native.manifest["meshes"][0]["world_matrix"][3] = 1  # Other sections disagree.
    unchanged(native)
    native = _sectioned_character()
    native.manifest["meshes"][2]["tech_connector_transform"] = {"scale": [1, 1, 1]}
    unchanged(native)
    native = _sectioned_character()
    native.manifest["meshes"][2]["world_matrix"][3] = .1  # Authored non-identity.
    unchanged(native)
    native = _sectioned_character()
    native.floats[1] = 1  # One vertex is already near the rig.
    unchanged(native)
    native = _sectioned_character()
    native.floats[1] = 160  # Conversion alone still leaves the vertex far away.
    unchanged(native)
    native = _sectioned_character()
    native.floats[9] = 0  # No weighted bind center for this vertex.
    unchanged(native)


def test_unusable_skin_evidence_cannot_repair_an_identity_section(monkeypatch):
    native = _sectioned_character()
    build = native.build_deformation_binding
    # Simulate damaged packed buffers even if a producer marked them exact.
    for broken in ("empty", "trailing", "singular"):
        binding = build()
        if broken == "singular":
            binding["skeletons"][0]["inverse_bind_matrices_f32"] = np.zeros((2,4,4), dtype="f4").tobytes()
        else:
            offsets = [0, 1, 1, 4] if broken == "empty" else [0, 1, 4, 4]
            binding["meshes"][2]["influence_offsets_u32"] = np.asarray(offsets, dtype="u4").tobytes()
        monkeypatch.setattr(NativeFbxAsset, "build_deformation_binding", lambda self: binding)
        assert not _build_character_binding(native, {"sleeve", "rim", "buttons"})["bind_space_repairs"]


def test_outfit_visibility_preserves_cuffs_and_exposed_skin():
    names = ["l_upperarm", "l_lowerarm", "r_upperarm", "r_lowerarm", "r_thigh", "hipswing", "head"]
    matrices = np.tile(np.eye(4, dtype=np.float32), (len(names), 1, 1))
    matrices[1, 3, 0] = -10
    matrices[3, 3, 0] = 10
    skeleton = {
        "joints": [{"name": "character:" + name} for name in names],
        "inverse_bind_matrices_f32": matrices.tobytes(),
    }

    def mesh(locations, indices):
        return {
            "positions": np.asarray([(x, 0, 0) for x in locations]),
            "joint_indices": np.asarray(indices),
            "weights": np.ones(len(indices), dtype="f4"),
            "offsets": np.arange(len(indices) + 1, dtype="u4"),
        }

    shirt = mesh((5, -5), (0, 2))
    body = mesh((0, 2, 3, 4.9, -2, -3, -1, 0, 0, 0, 0), (0, 0, 0, 0, 2, 2, 2, 4, 4, 5, 6))
    body["triangles"] = np.array([[0, 1, 2], [1, 2, 3], [4, 5, 6], [7, 8, 9], [6, 0, 10]])
    assert _john_outfit_body_faces(body, shirt, skeleton).tolist() == [[1, 2, 3], [6, 0, 10]]
    assert len(body["triangles"]) == 5


def test_new_starter_preserves_legacy_mesh_and_native_side_camera_direction(tmp_path):
    legacy = tmp_path / "Assets" / "Characters" / "John" / "JohnCombined.obj"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"existing project mesh")
    legacy_section = legacy.with_name("John_surface_eyelashes.obj")
    legacy_section.write_bytes(b"existing section")
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    receipt = GameTemplateService(tmp_path, database).create_project(
        template_id="third_person", variant_id="side_scroller", project_name="Runner",
    )
    document, _ = load_federated_scene(database.asset(receipt.level_asset_id).source_path)
    assert legacy.read_bytes() == b"existing project mesh"
    entities = document.metadata["runtime_world"]["entities"]
    camera = document.viewport["camera"]
    runtime = next(row for row in entities if row.get("camera", {}).get("active"))
    assert camera["eye"][2] < camera["target"][2]
    assert runtime["transform"]["position"][2] < runtime["camera"]["look_at"][2]
    character = document.metadata["default_character"]
    assert legacy_section.read_bytes() == b"existing section"
    repair, = character["bind_space_repairs"]
    assert repair["median_joint_distance_cm_after"] < 1
    corrected = [s for s in character["surface_components"] if repair["mesh"] in s["mesh_ids"]]
    assert corrected and corrected[0]["surface"] == "eyelashes"
    fixed = Path(corrected[0]["geometry"])
    assert fixed != legacy_section and fixed.name in character["runtime_sources"]
    points = np.array([line.split()[1:] for line in fixed.read_text(encoding="ascii").splitlines()
                       if line.startswith("v ")], dtype=float)
    assert len(points) and np.all((points[:, 2] > 160) & (points[:, 2] < 180))
    assert np.max(np.abs(points[:, :2])) < 20
    geometry = Path(character["geometry"])
    assert geometry != legacy and geometry.name in character["runtime_sources"]
    lines = geometry.read_text(encoding="ascii").splitlines()
    # Source FBX coordinates are Z-up centimetres. Both thighs are fully
    # covered between hip and knee, while fingers and head remain visible.
    heights = [float(line.split()[-1]) for line in lines if line.startswith("v ")]
    assert len(heights) == character["facial_morph_vertex_count"]
    used = {int(token.split("/")[0]) - 1 for line in lines if line.startswith("f ") for token in line.split()[1:]}
    thigh = {index for index, z in enumerate(heights) if 65 < z < 85}
    head = {index for index, z in enumerate(heights) if z > 162}
    assert thigh and thigh.isdisjoint(used)
    assert head and head.issubset(used)
    clothes = [row["render"] for row in entities if row.get("render", {}).get("surface_role") in {"cloth_upper", "cloth_lower"}]
    assert len(clothes) == 2 and all(row["maximum_draw_distance"] == 0 for row in clothes)
