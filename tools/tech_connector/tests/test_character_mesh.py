"""Use isolated registered assets for character input and seam checks."""
from hashlib import sha256
import json
import struct

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.mesh_lod_readback import inspect_glb
from tech_connector.game_engine.authoring.character_mesh import load_character_mesh


OBJ = b"""v 10 0 0
v 0 10 0
v 0 10 10
v 10 0 10
vt 0 0
vt 1 0
vt 1 1
vt 0 1
f 1/1 2/2 3/3
f 1/2 3/3 4/4
"""


def _register(root, name, contents, asset_type="tc.static_mesh"):
    db = AssetDatabase(root / "assets.sqlite3")
    folder = root / "Assets"
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(contents)
    return db, db.register_asset(path, asset_type)


def test_continuous_solve_keeps_both_uv_corners_and_converts_basis(tmp_path):
    db, rec = _register(tmp_path, "Body skin.obj", OBJ)
    data = load_character_mesh(tmp_path, db, rec.asset_id, scale=.1, up_axis="Z", forward_axis="-Y")
    assert data["vertices"] == [[1, 0, 0], [0, 0, -1], [0, 1, -1], [1, 1, 0]]
    assert data["faces"] == [[0, 1, 2], [0, 2, 3]]
    assert data["render_indices"] == [0, 1, 2, 0, 3]
    assert data["render_faces"] == [[0, 1, 2], [3, 2, 4]]
    assert data["uvs"] == [[0, 0], [1, 0], [1, 1], [1, 0], [0, 1]]
    assert data["name"] == "Body_skin" and data["source_hash"] == sha256(OBJ).hexdigest()
    assert rec.source_path.read_bytes() == OBJ and db.asset(rec.asset_id) == rec


def test_editable_mesh_drops_orphan_vertices_and_follows_native_triangulation(tmp_path):
    topology = dict(vertices=[[1, 0, 0], [2, 2, 2], [1, 1, 0], [1, 1, 1], [1, 0, 1]], faces=[[0, 2, 3, 4]])
    encoded = json.dumps(dict(properties=dict(topology=topology))).encode()
    db, rec = _register(tmp_path, "Body.editmesh.tcasset", encoded, "tc.editable_mesh")
    data = load_character_mesh(tmp_path, db, rec.asset_id, forward_axis="-Z")
    assert data["vertices"] == [[-1, 0, 0], [-1, 1, 0], [-1, 1, -1], [-1, 0, -1]]
    assert data["faces"] == data["render_faces"] == [[0, 1, 2], [0, 2, 3]]
    assert data["name"] == "Body" and data["uvs"] is None


def _glb(*, index=2, nodes=(0,), uv_length=6):
    # Interleave three float positions with padding and normalize byte UVs.
    binary = struct.pack("<12f", 1, 0, 0, 4, 0, 1, 0, 4, 0, 0, 1, 4)
    binary += bytes([0, 0, 255, 0, 255, 255, 0, 1, index])
    doc = dict(asset={"version": "2.0"}, buffers=[{"byteLength": len(binary)}],
               bufferViews=[dict(buffer=0, byteLength=48, byteStride=16),
                            dict(buffer=0, byteOffset=48, byteLength=uv_length),
                            dict(buffer=0, byteOffset=54, byteLength=3)],
               accessors=[dict(bufferView=0, componentType=5126, type="VEC3", count=3),
                          dict(bufferView=1, componentType=5121, type="VEC2", count=3, normalized=True),
                          dict(bufferView=2, componentType=5121, type="SCALAR", count=3)],
               scenes=[dict(nodes=nodes)], nodes=[dict(mesh=0), dict(mesh=0)],
               meshes=[dict(primitives=[dict(indices=2, attributes=dict(POSITION=0, TEXCOORD_0=1))])])
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    binary += bytes(-len(binary) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28+len(text)+len(binary), len(text), b"JSON")
            + text + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def test_glb_shares_checked_buffer_readback_and_preserves_uvs(tmp_path):
    db, rec = _register(tmp_path, "Body.glb", _glb(), "tc.skeletal_mesh")
    data = load_character_mesh(tmp_path, db, rec.asset_id)
    assert inspect_glb(rec.source_path) == (1, [])
    assert data["vertices"] == [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    assert data["uvs"] == [[0, 0], [1, 0], [1, 1]]
    assert data["render_faces"] == data["faces"] == [[0, 1, 2]]


@pytest.mark.parametrize("binary", [_glb(index=3), _glb(nodes=(0, 1)), _glb(uv_length=4), _glb()[:-1]])
def test_reject_untrusted_or_ambiguous_glb(tmp_path, binary):
    db, rec = _register(tmp_path, "Body.glb", binary)
    with pytest.raises(ValueError):
        load_character_mesh(tmp_path, db, rec.asset_id)


def test_stale_inputs_wrong_asset_and_outside_paths_are_rejected(tmp_path):
    db, rec = _register(tmp_path, "Body.obj", OBJ)
    outside = tmp_path / "Other.obj"
    outside.write_bytes(OBJ)
    other = db.register_asset(outside, "tc.static_mesh")
    _, wrong = _register(tmp_path, "NotAMesh.obj", OBJ, "tc.material")
    for key in (other.asset_id, wrong.asset_id, "missing"):
        with pytest.raises(ValueError):
            load_character_mesh(tmp_path, db, key)
    rec.source_path.write_bytes(OBJ + b"# altered")
    with pytest.raises(ValueError, match="Reimport"):
        load_character_mesh(tmp_path, db, rec.asset_id)


@pytest.mark.parametrize("options", [dict(scale=-1), dict(scale=float("nan")), dict(up_axis="Z"),
                                     dict(up_axis="R"), dict(forward_axis="-Y")])
def test_axis_and_scale_are_explicit(tmp_path, options):
    db, rec = _register(tmp_path, "Body.obj", OBJ)
    with pytest.raises(ValueError):
        load_character_mesh(tmp_path, db, rec.asset_id, **options)


def test_cleanup_only_discards_redundant_triangles_on_the_rig_copy(tmp_path):
    src = OBJ + b"f 2/2 3/3 1/1\nf 2/2 1/1 2/2\n"
    db, rec = _register(tmp_path, "Reconstructed.obj", src)
    mesh = load_character_mesh(tmp_path, db, rec.asset_id)
    assert mesh["cleanup"] == dict(duplicate_faces=1, zero_area_faces=1, unused_vertices=0,
                                   seam_corners=1, components=1, boundary_edges=4, winding_conflicts=0)
    assert mesh["render_indices"] == [0, 1, 2, 0, 3]
    assert mesh["render_faces"] == [[0, 1, 2], [3, 2, 4]]
    assert mesh["uvs"][0] != mesh["uvs"][3]
    assert rec.source_path.read_bytes() == src


@pytest.mark.parametrize(("extra", "message"), [
    (b"f 3/3 2/2 1/1\n", "Overlapping"),
    (b"v 0 0 0\nv 0 0 1\nv 10 0 0\nf 5 6 7\n", "Touching"),
    (b"v 0 0 0\nf 1/1 3/3 5\n", "non-manifold"),
])
def test_ambiguous_weld_or_overlapping_sheet_needs_modeling_cleanup(tmp_path, extra, message):
    db, rec = _register(tmp_path, "Layers.obj", OBJ + extra)
    with pytest.raises(ValueError, match=message):
        load_character_mesh(tmp_path, db, rec.asset_id)
    assert rec.source_path.read_bytes() == OBJ + extra
