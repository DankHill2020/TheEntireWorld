from __future__ import annotations

import json
import gc
import math
import os
from pathlib import Path
import struct
import tracemalloc

from tech_connector.game_engine.assets.groom_asset_service import (
    automatic_groom_lods,
    compile_groom_binding_payload,
    compile_groom_payload,
    decode_groom_runtime_payload,
    groom_group_preset,
    validate_groom_properties,
    validate_runtime_groom_geometry,
)
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument


def _playable_groom() -> dict:
    preset = groom_group_preset("scalp")
    curves = [
        [[-0.02, 1.70, 0.0], [-0.03, 1.78, 0.01], [-0.04, 1.86, 0.02]],
        [[0.02, 1.70, 0.0], [0.03, 1.78, 0.01], [0.04, 1.86, 0.02]],
    ]
    geometry = {
        "group": "Scalp", "lod": 3,
        "vertices": [[-0.1, 1.7, 0.0], [0.1, 1.7, 0.0], [0.0, 1.9, 0.02]],
        "indices": [0, 1, 2], "uvs": [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]],
    }
    return {
        "groups": [{
            "name": "Scalp", "curve_count": 2, "point_count": 6,
            "guide_count": 2, "width_mm": preset["width_mm"], "curves": curves,
            "simulation": {"enabled": True, "solver": preset["solver"]},
        }],
        "lods": automatic_groom_lods(count=5, include_cards=True, include_mesh=True),
        "cards": {"entries": [geometry]},
        "meshes": {"entries": [{**geometry, "lod": 4}]},
    }


def test_counts_only_groom_remains_authorable_but_does_not_claim_runtime_geometry() -> None:
    properties = {
        "groups": [{
            "name": "Scalp", "curve_count": 100, "point_count": 800,
            "guide_count": 10, "width_mm": 0.07,
            "simulation": {"enabled": True, "solver": "angular_spring"},
        }],
        "lods": automatic_groom_lods(count=5),
        "cards": {"entries": [{"group": "Scalp", "atlas": "hair_atlas"}]},
        "meshes": {"entries": []},
    }

    authoring_issues = validate_groom_properties(properties)
    runtime_issues = validate_runtime_groom_geometry(properties)
    payload = json.loads(compile_groom_payload(properties))

    assert not any(issue.severity == "error" for issue in authoring_issues)
    assert any(issue.code == "strand_data_not_embedded" for issue in authoring_issues)
    assert any(issue.code == "runtime_strands_missing" for issue in runtime_issues)
    assert payload["geometry"]["geometry_complete"] is False
    assert payload["geometry"]["curve_count"] == 0


def test_runtime_groom_cook_preserves_real_strands_cards_and_meshes() -> None:
    properties = _playable_groom()

    assert validate_runtime_groom_geometry(properties) == []
    cooked = compile_groom_payload(properties)
    payload = json.loads(cooked)
    decoded = decode_groom_runtime_payload(cooked)

    assert payload["schema"] == "tech_connector.groom_runtime.v2"
    assert payload["geometry"] == {
        "geometry_complete": True,
        "group_count": 1,
        "simulation_group_count": 1,
        "simulation_batch_count": 1,
        "simulation_groups": [{
            "name": "Scalp", "solver": "angular_spring", "curve_count": 2, "cluster_count": 1,
        }],
        "curve_count": 2,
        "point_count": 6,
        "card_vertex_count": 3,
        "card_index_count": 3,
        "mesh_vertex_count": 3,
        "mesh_index_count": 3,
        "runtime_issues": [],
    }
    assert "curves" not in payload["properties"]["groups"][0]
    assert "vertices" not in payload["properties"]["cards"]["entries"][0]
    assert decoded["geometry"]["strands"][0]["curves"][1][-1] == [0.04, 1.86, 0.02]
    assert decoded["geometry"]["cards"][0]["indices"] == [0, 1, 2]
    assert decoded["geometry"]["meshes"][0]["uvs"][-1] == [0.5, 1.0]


def test_runtime_groom_rejects_mismatched_or_invalid_geometry() -> None:
    properties = _playable_groom()
    properties["groups"][0]["point_count"] = 5
    properties["cards"]["entries"][0]["indices"] = [0, 1, 9]
    properties["meshes"]["entries"][0]["vertices"][1] = ["bad", 1.0, 2.0]
    properties["groups"][0]["simulation"]["damping"] = float("inf")
    properties["groups"][0]["simulation"]["cluster_count"] = 9

    codes = {issue.code for issue in validate_runtime_groom_geometry(properties)}

    assert "point_count_mismatch" in codes
    assert "invalid_card_topology" in codes
    assert "invalid_mesh_vertex" in codes
    assert "invalid_simulation_setting" in codes
    assert "invalid_simulation_cluster_count" in codes


def test_editor_api_exposes_measured_groom_runtime_geometry(tmp_path: Path) -> None:
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    api = TCEditorAPI(tmp_path / "project")
    properties = _playable_groom()
    receipt = api.create_groom("HeroHair", groups=properties["groups"], lod_count=5)
    api.set_properties(receipt.asset_id, {
        "cards": properties["cards"], "meshes": properties["meshes"],
    })

    result = api.qualify_groom_runtime_geometry(receipt.asset_id)

    assert result["geometry_complete"] is True
    assert result["curve_count"] == 2
    assert result["point_count"] == 6
    assert result["simulation_group_count"] == 1
    assert result["simulation_batch_count"] == 1
    assert result["issues"] == []
    configured = api.configure_groom_simulation(
        receipt.asset_id, "Scalp", cluster_count=2,
        bend_stiffness=0.24, damping=0.31,
    )
    assert configured["simulation"]["cluster_count"] == 2
    assert configured["runtime_summary"]["simulation_batch_count"] == 2
    descriptor = api.create_runtime_groom_descriptor(
        receipt.asset_id, name="HeroHair", representation="cards",
        gravity_scale=0.25, maximum_displacement=0.14, collision_radius=0.06,
        collision_spheres=({"joint_id": "head", "center": [0.0, 1.8, 0.0], "radius": 0.1},),
        collision_sdfs=({
            "joint_id": "head", "center": [0.0, 1.8, 0.0],
            "half_extents": [0.1, 0.1, 0.1], "dimensions": [2, 2, 2],
            "distances": [-0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05],
        },),
    )
    assert descriptor["name"] == "HeroHair"
    assert descriptor["representation"] == "cards"
    assert descriptor["gravity_scale"] == 0.25
    assert descriptor["maximum_displacement"] == 0.14
    assert descriptor["collision_radius"] == 0.06
    assert descriptor["collision_spheres"] == [
        {"joint_id": "head", "center": [0.0, 1.8, 0.0], "radius": 0.1},
    ]
    assert descriptor["collision_sdfs"] == [{
        "joint_id": "head", "center": [0.0, 1.8, 0.0],
        "half_extents": [0.1, 0.1, 0.1], "dimensions": [2, 2, 2],
        "distances": [-0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05],
    }]
    assert Path(descriptor["source"]).is_file()
    assert "qualify_groom_runtime_geometry" in api.capability_contract()["groom_operations"]
    assert "create_runtime_groom_descriptor" in api.capability_contract()["groom_operations"]
    assert "configure_groom_simulation" in api.capability_contract()["groom_operations"]
    body = api.assets.create_asset(
        "tc.skeletal_mesh", "HeroBody", folder="Assets/Characters", properties={},
    )
    binding = api.create_groom_binding(
        "HeroHairBinding", groom_id=receipt.asset_id, target_skeletal_mesh_id=body.asset_id,
    )
    api.project_groom_binding(
        binding.asset_id,
        roots=((-0.02, 0.0, 0.0), (0.02, 0.0, 0.0)),
        vertices=((-0.1, 0.0, -0.1), (0.1, 0.0, -0.1), (0.0, 0.0, 0.1)),
        triangles=((0, 1, 2),),
        root_joint_weights=({"neck": 1.0, "head": 3.0}, {"head": 1.0}),
    )
    root_influences = api.properties(binding.asset_id)["root_influences"]
    assert root_influences[0]["weights"] == {"neck": 0.25, "head": 0.75}
    try:
        api.create_runtime_groom_descriptor(receipt.asset_id, maximum_displacement=float("inf"))
    except ValueError as exc:
        assert "finite" in str(exc)
    else:
        raise AssertionError("Non-finite Groom motion settings were accepted.")
    try:
        api.create_runtime_groom_descriptor(
            receipt.asset_id,
            collision_sdfs=({
                "half_extents": [0.1, 0.1, 0.1], "dimensions": [2, 2, 2],
                "distances": [0.0],
            },),
        )
    except ValueError as exc:
        assert "sample" in str(exc).lower()
    else:
        raise AssertionError("A Groom collision SDF with the wrong sample count was accepted.")


def test_groom_runtime_buffer_integrity_rejects_corruption() -> None:
    payload = json.loads(compile_groom_payload(_playable_groom()))
    payload["geometry_streams"]["strands"][0]["positions_xyz"]["data"] = "AAAA"

    try:
        decode_groom_runtime_payload(json.dumps(payload))
    except ValueError as exc:
        assert "integrity" in str(exc) or "byte count" in str(exc)
    else:
        raise AssertionError("Corrupt Groom geometry was accepted.")


def test_dense_groom_cook_is_compact_deterministic_and_does_not_retain_working_sets() -> None:
    curves = [
        [[index * 0.0001, 1.5 + point * 0.01, math.sin(index + point) * 0.01] for point in range(8)]
        for index in range(250)
    ]
    properties = {
        "groups": [{
            "name": "Scalp", "curve_count": 250, "point_count": 2_000,
            "guide_count": 25, "width_mm": 0.07, "curves": curves,
            "simulation": {"enabled": True, "solver": "angular_spring"},
        }],
        "lods": [{
            "lod": 0, "screen_size": 1.0, "geometry_type": "strands",
            "binding_type": "skinning",
        }],
        "cards": {"entries": []}, "meshes": {"entries": []},
    }
    verbose_size = len(json.dumps(properties, separators=(",", ":")).encode("utf-8"))
    first = compile_groom_payload(properties)
    assert first == compile_groom_payload(properties)
    assert len(first) < verbose_size

    gc.collect()
    tracemalloc.start()
    retained_before, _ = tracemalloc.get_traced_memory()
    for _ in range(20):
        payload = compile_groom_payload(properties)
        decoded = decode_groom_runtime_payload(payload)
        assert len(decoded["geometry"]["strands"][0]["curves"]) == 250
        del payload, decoded
    gc.collect()
    retained_after, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert max(0, retained_after - retained_before) < 256 * 1024
    assert peak < 8 * 1024 * 1024


def test_runtime_scene_materializes_playable_groom_geometry_for_native_player(tmp_path: Path) -> None:
    groom_source = tmp_path / "hero.tcgroombin"
    groom_source.write_bytes(compile_groom_payload(_playable_groom()))
    binding_source = tmp_path / "hero_binding.tcgroombin"
    binding_source.write_bytes(compile_groom_binding_payload({
        "groom_id": "hero", "target_skeletal_mesh_id": "hero_body", "root_count": 2,
        "root_projections": [
            {"root": 0, "triangle": 0, "barycentric": [1.0, 0.0, 0.0], "surface_position": [-0.08, 1.7, 0.0], "distance": 0.0},
            {"root": 1, "triangle": 0, "barycentric": [0.0, 1.0, 0.0], "surface_position": [0.08, 1.7, 0.0], "distance": 0.0},
        ],
        "maximum_projection_distance": 0.05, "binding_mode": "skinning",
    }))
    document = FederatedSceneDocument(name="Groom Runtime")
    document.metadata["runtime_world"] = {
        "entities": [{"name": "CharacterRoot", "transform": {"position": [1.0, 0.0, 0.0]}}],
        "grooms": [{
            "name": "HeroHair", "source": str(groom_source), "representation": "auto",
            "binding_source": str(binding_source),
            "attachment": {"parent": "CharacterRoot", "position_offset": [0.0, 0.0, 0.0]},
            "material": {"base_color": [0.06, 0.02, 0.01], "anisotropy": 0.9},
        }],
    }

    receipt = compile_tcscene_for_runtime(
        tmp_path / "groom.tcscene", tmp_path / "main.tcruntime", _document=document,
    )
    manifest = receipt.runtime_manifest.read_text(encoding="utf-8")
    asset_rows = [row.split("\t") for row in manifest.splitlines() if row.startswith("ASSET\t")]
    groom_meshes = [Path(row[3]) for row in asset_rows if row[2] == "mesh" and row[3].endswith(".obj")]

    assert len(groom_meshes) == 3
    assert all(path.is_file() for path in groom_meshes)
    geometry_counts = {
        (path.read_text(encoding="utf-8").count("\nv "), path.read_text(encoding="utf-8").count("\nf "))
        for path in groom_meshes
    }
    assert geometry_counts == {(12, 8), (3, 1)}
    assert "ROLE\tHeroHair\tgroom" in manifest
    assert "ROLE\tHeroHair__LOD1_cards\tgroom" in manifest
    assert "ROLE\tHeroHair__LOD2_mesh\tgroom" in manifest
    assert "ATTACH\tHeroHair\tCharacterRoot" in manifest
    assert "ATTACH\tHeroHair__LOD1_cards\tCharacterRoot" in manifest
    assert "ATTACH\tHeroHair__LOD2_mesh\tCharacterRoot" in manifest
    groom_simulation_rows = [row for row in manifest.splitlines() if row.startswith("GROOMSIM\t")]
    assert len(groom_simulation_rows) == 1
    assert groom_simulation_rows[0].startswith("GROOMSIM\tHeroHair\tangular_spring\t")
    render_row = next(row for row in manifest.splitlines() if row.startswith("RENDER\tHeroHair\t"))
    card_render_row = next(row for row in manifest.splitlines() if row.startswith("RENDER\tHeroHair__LOD1_cards\t"))
    mesh_render_row = next(row for row in manifest.splitlines() if row.startswith("RENDER\tHeroHair__LOD2_mesh\t"))
    assert render_row.split("\t").count("hair") == 2
    assert render_row.split("\t")[-1] == "0"
    assert card_render_row.split("\t")[-1] == "6"
    assert mesh_render_row.split("\t")[-1] == "20"
    assert any("uses strands from 0m to 6m" in warning for warning in receipt.warnings)

    for groom_mesh in groom_meshes:
        os.utime(groom_mesh, (1_000_000_000, 1_000_000_000))
    compile_tcscene_for_runtime(
        tmp_path / "groom.tcscene", tmp_path / "main.tcruntime", _document=document,
    )
    assert all(int(path.stat().st_mtime) == 1_000_000_000 for path in groom_meshes)

    changed = _playable_groom()
    changed["groups"][0]["curves"][0][1][0] = -0.031
    groom_source.write_bytes(compile_groom_payload(changed))
    compile_tcscene_for_runtime(
        tmp_path / "groom.tcscene", tmp_path / "main.tcruntime", _document=document,
    )
    refreshed_meshes = list((tmp_path / ".tc_grooms" / "main").glob("*.obj"))
    assert len(refreshed_meshes) == 3
    assert not any(path.exists() for path in groom_meshes)


def test_runtime_scene_preserves_independent_simulated_groom_groups(tmp_path: Path) -> None:
    properties = _playable_groom()
    scalp = dict(properties["groups"][0])
    scalp.update({
        "curve_count": 1, "point_count": 3, "guide_count": 1,
        "curves": [scalp["curves"][0]],
        "simulation": {
            "enabled": True, "solver": "angular_spring",
            "bend_stiffness": 0.16, "damping": 0.21,
        },
    })
    ponytail_curve = [[0.08, 1.7, 0.0], [0.12, 1.76, -0.04], [0.18, 1.79, -0.10]]
    ponytail_curve_right = [[0.18, 1.7, 0.0], [0.22, 1.75, -0.05], [0.29, 1.77, -0.12]]
    ponytail = {
        "name": "Ponytail", "curve_count": 2, "point_count": 6,
        "guide_count": 2, "width_mm": scalp["width_mm"],
        "curves": [ponytail_curve, ponytail_curve_right],
        "simulation": {
            "enabled": True, "solver": "position_based",
            "bend_stiffness": 0.42, "damping": 0.33,
            "gravity_scale": 0.3, "maximum_displacement": 0.24,
            "cluster_count": 2,
        },
    }
    properties["groups"] = [scalp, ponytail]
    groom_source = tmp_path / "grouped.tcgroombin"
    groom_source.write_bytes(compile_groom_payload(properties))
    document = FederatedSceneDocument(name="Grouped Groom")
    document.metadata["runtime_world"] = {"grooms": [{
        "name": "HeroHair", "source": str(groom_source), "representation": "auto",
        "collision_spheres": [{"center": [0.0, 1.8, 0.0], "radius": 0.12}],
        "collision_sdfs": [{
            "center": [0.0, 1.8, 0.0], "half_extents": [0.1, 0.1, 0.1],
            "dimensions": [2, 2, 2], "distances": [-0.05] * 8,
        }],
    }]}

    receipt = compile_tcscene_for_runtime(
        tmp_path / "grouped.tcscene", tmp_path / "grouped.tcruntime", _document=document,
    )
    manifest = receipt.runtime_manifest.read_text(encoding="utf-8")
    simulations = [row.split("\t") for row in manifest.splitlines() if row.startswith("GROOMSIM\t")]

    assert [row[1] for row in simulations] == [
        "HeroHair", "HeroHair__Group_Ponytail_C1", "HeroHair__Group_Ponytail_C2",
    ]
    assert [row[2] for row in simulations] == ["angular_spring", "position_based", "position_based"]
    assert [float(row[3]) for row in simulations] == [0.16, 0.42, 0.42]
    assert [float(row[4]) for row in simulations] == [0.21, 0.33, 0.33]
    assert float(simulations[1][5]) == 0.3
    assert float(simulations[1][6]) == 0.24
    assert [float(value) for value in simulations[1][9:12]] == ponytail_curve[-1]
    assert [float(value) for value in simulations[2][9:12]] == ponytail_curve_right[-1]
    assert manifest.count("GROOMCOLLIDER\t") == 3
    assert manifest.count("GROOMSDF\t") == 3
    sdf_rows = [row.split("\t") for row in manifest.splitlines() if row.startswith("GROOMSDF\t")]
    assert len({row[3] for row in sdf_rows}) == 1
    assert len(list((tmp_path / "RuntimeAssets" / "grooms" / "grouped").glob("groom_sdf_*.f32"))) == 1
    assert "ROLE\tHeroHair__LOD1_cards\tgroom" in manifest
    assert "ROLE\tHeroHair__LOD2_mesh\tgroom" in manifest
    generated = list((tmp_path / ".tc_grooms" / "grouped").glob("*.obj"))
    assert len(generated) == 5  # three strand clusters plus shared card and mesh LODs


def test_groom_root_joint_influences_compile_to_native_skin_binding(tmp_path: Path) -> None:
    groom_source = tmp_path / "animated.tcgroombin"
    groom_source.write_bytes(compile_groom_payload(_playable_groom()))
    binding_source = tmp_path / "animated_binding.tcgroombin"
    binding_source.write_bytes(compile_groom_binding_payload({
        "groom_id": "animated", "target_skeletal_mesh_id": "body", "root_count": 2,
        "root_projections": [
            {"root": 0, "triangle": 0, "barycentric": [1.0, 0.0, 0.0], "surface_position": [-0.02, 1.7, 0.0], "distance": 0.0},
            {"root": 1, "triangle": 0, "barycentric": [0.0, 1.0, 0.0], "surface_position": [0.02, 1.7, 0.0], "distance": 0.0},
        ],
        "root_influences": [
            {"root": 0, "weights": {"neck": 0.25, "head": 0.75}},
            {"root": 1, "weights": {"head": 1.0}},
        ],
        "maximum_projection_distance": 0.05, "binding_mode": "skinning",
    }))
    document = FederatedSceneDocument(name="Animated Groom")
    identity = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    document.rig_graph.add_joint("Neck", joint_id="neck", local_matrix=identity)
    document.rig_graph.add_joint("Head", joint_id="head", parent_id="neck", local_matrix=identity)
    document.rig_graph.metadata["runtime_skeleton_id"] = "hero_skeleton"
    source_skin_id = document.rig_graph.add_skin(
        "body_mesh", ("neck", "head"), skin_id="body_skin",
        inverse_bind_blob="rig/body/inverse.f32", weights_blob="rig/body/weights.f32",
    )
    document.rig_graph.skins[source_skin_id].update({
        "vertex_count": 1, "max_influences_per_vertex": 1,
        "rest_positions_blob": "rig/body/rest.f32",
        "influence_offsets_blob": "rig/body/offsets.u32",
        "joint_indices_blob": "rig/body/joints.u32",
    })
    inverse = struct.pack("<32f", *(identity + identity))
    blobs = {
        "rig/body/inverse.f32": inverse,
        "rig/body/rest.f32": struct.pack("<3f", 0.0, 0.0, 0.0),
        "rig/body/offsets.u32": struct.pack("<2I", 0, 1),
        "rig/body/joints.u32": struct.pack("<I", 0),
        "rig/body/weights.f32": struct.pack("<f", 1.0),
    }
    document.metadata["runtime_world"] = {
        "entities": [{"name": "CharacterRoot", "transform": {}}],
        "grooms": [{
            "name": "AnimatedHair", "source": str(groom_source),
            "binding_source": str(binding_source), "representation": "strands",
            "attachment": {"parent": "CharacterRoot"},
        }],
    }

    receipt = compile_tcscene_for_runtime(
        tmp_path / "animated.tcscene", tmp_path / "animated.tcruntime",
        _document=document, _blobs=blobs,
    )
    manifest = receipt.runtime_manifest.read_text(encoding="utf-8")
    render = next(row.split("\t") for row in manifest.splitlines() if row.startswith("RENDER\tAnimatedHair\t"))
    groom_skin_id = render[15]
    groom_skin = next(row.split("\t") for row in manifest.splitlines() if row.startswith(f"SKIN\t{groom_skin_id}\t"))

    assert groom_skin_id.startswith("tc.groom.skin.")
    assert groom_skin[3] == "hero_skeleton"
    assert groom_skin[5] == "12"  # two 3-point curves become paired ribbon vertices
    assert groom_skin[6] == "2"
    assert groom_skin[7] == "2"
    assert groom_skin[8:10] == ["neck", "head"]
    asset_sources = {
        row[1]: row[3]
        for row in (line.split("\t") for line in manifest.splitlines())
        if row[0] == "ASSET"
    }
    generated_sidecars = [tmp_path / asset_sources[asset_id] for asset_id in groom_skin[-4:]]
    assert all(path.is_file() for path in generated_sidecars)
    for path in generated_sidecars:
        os.utime(path, (1_000_000_000, 1_000_000_000))
    stale_sidecar = tmp_path / "RuntimeAssets" / "grooms" / "animated" / "stale.f32"
    stale_sidecar.write_bytes(b"stale")
    compile_tcscene_for_runtime(
        tmp_path / "animated.tcscene", tmp_path / "animated.tcruntime",
        _document=document, _blobs=blobs,
    )
    assert all(int(path.stat().st_mtime) == 1_000_000_000 for path in generated_sidecars)
    assert not stale_sidecar.exists()
