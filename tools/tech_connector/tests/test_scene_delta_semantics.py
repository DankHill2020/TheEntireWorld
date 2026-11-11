"""Provider-neutral live scene delta classification."""

from types import SimpleNamespace

from tech_connector.game_engine.scene.scene_delta_contract import (
    normalize_frame_delta,
    remap_frame_delta_to_tc,
)
from tech_connector.bridges.blender.blender_bridge import BlenderBridge
from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03 import (
    ThreeDMeshPainterViewportMixin03,
)


def test_transform_only_packet_never_claims_geometry():
    packet = normalize_frame_delta({
        "objects": [{
            "native_id": "Cube",
            "parent_native_id": "Collection",
            "world_matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 3, 4, 5, 1],
            "visible": True,
        }]
    }, "blender:7021")
    assert packet["update_kinds"] == ["hierarchy", "transform", "visibility"]
    assert "geometry" not in packet["objects"][0]


def test_geometry_fallback_is_explicitly_classified():
    packet = normalize_frame_delta({
        "objects": [{
            "native_id": "customDeformedMesh",
            "geometry": {
                "vertex_count": 1,
                "vertices_f32": [0.0, 0.0, 0.0],
                "topology_included": False,
            },
        }]
    }, "houdini:9090")
    assert packet["update_kinds"] == ["deformation_points"]


def test_morph_weights_are_semantic_not_geometry():
    packet = normalize_frame_delta({
        "objects": [{"native_id": "face", "morph_weights": {"smile": 0.75}}]
    }, "unreal:17777")
    assert packet["update_kinds"] == ["morph_weights"]


def test_source_delta_remaps_stable_ids_and_flags_new_unmapped_objects():
    packet = normalize_frame_delta({
        "objects": [
            {"native_id": "root|mesh", "parent_native_id": "root", "translation": [1, 2, 3]},
            {"native_id": "root|newMesh", "translation": [4, 5, 6]},
        ],
        "topology_changed_native_ids": ["root|mesh"],
    }, "maya")
    contract = {
        "schema": "tech_connector.round_trip_contract.v1",
        "source_provider": "maya",
        "source_packet_sha256": "abc",
        "source_to_tc_object_ids": {
            "root": "tc.node.root",
            "root|mesh": "tc.node.mesh",
        },
    }

    remapped = remap_frame_delta_to_tc(packet, contract)

    assert remapped["provider_id"] == "tech_connector"
    assert remapped["source_provider_id"] == "maya"
    assert remapped["objects"][0]["native_id"] == "tc.node.mesh"
    assert remapped["objects"][0]["parent_native_id"] == "tc.node.root"
    assert remapped["objects"][0]["source_native_id"] == "root|mesh"
    assert remapped["objects"][1]["round_trip_status"] == "unmapped"
    assert remapped["unmapped_native_ids"] == ["root|newMesh"]
    assert remapped["requires_structure_refresh"] is True
    assert remapped["topology_changed_native_ids"] == ["tc.node.mesh"]


def test_resident_mesh_accepts_transform_only_delta_with_bounded_gpu_update():
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    moved = list(identity)
    moved[12] = 2.0
    proxy = {
        "provider_id": "maya:7001",
        "native_id": "mesh",
        "source_transform": {"world_matrix": identity, "translation": [0, 0, 0]},
        "mesh_data": {
            "topology_state": "mesh",
            "vertex_start": 0,
            "vertex_count": 1,
            "source_vertex_count": 1,
        },
    }
    uploads = []
    invalidations = []
    source = SimpleNamespace(
        mesh=SimpleNamespace(
            scene_center=(0.0, 0.0, 0.0),
            scene_scale=1.0,
            scene_proxy_objects=[proxy],
            vertices=[SimpleNamespace(x=1.0, y=0.0, z=0.0)],
        ),
        gpu_viewport=SimpleNamespace(
            update_proxy_positions=lambda mesh, changed: uploads.append((mesh, changed)) or True,
        ),
        gpu_surface_active=lambda: True,
        invalidate_paint_raycast_cache=lambda **kwargs: invalidations.append(kwargs),
    )
    changed = ThreeDMeshPainterViewportMixin03._apply_fast_transform_snapshot_updates(
        source,
        {"maya:7001": {"unit_linear": "cm", "up_axis": "y", "objects": [{
            "native_id": "mesh",
            "translation": [2, 0, 0],
            "world_matrix": moved,
        }]}},
    )
    assert changed
    assert source.mesh.vertices[0].x == 3.0
    assert uploads == [(source.mesh, proxy)]
    assert invalidations == [{"geometry_changed": False}]


def test_live_blender_and_houdini_code_can_omit_point_arrays():
    blender_code = BlenderBridge().get_fast_timeline_sample_code(
        target_native_ids=["Cube"], binary_path="frame.f32", include_geometry=False
    )
    houdini_code = HoudiniBridge().get_fast_timeline_sample_code(
        target_native_ids=["/obj/geo1"], binary_path="frame.f32", include_geometry=False
    )
    assert "include_geometry = False" in blender_code
    assert 'if include_geometry and source_obj.type == "MESH"' in blender_code
    assert "include_geometry = False" in houdini_code
    assert "if include_geometry and geometry is not None" in houdini_code
