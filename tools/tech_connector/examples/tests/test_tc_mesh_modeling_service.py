import pytest

from tech_connector.services.dcc.tc_mesh_modeling_service import (
    MeshTopology,
    bevel_edges,
    bridge_edge_loops,
    delete_faces,
    extrude_faces,
    merge_vertices,
    split_edge_loop,
    triangulate_faces,
)


def _quad() -> MeshTopology:
    return MeshTopology.from_data(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [(0, 1, 2, 3)],
    )


def test_region_extrude_creates_top_and_boundary_walls() -> None:
    result = extrude_faces(_quad(), [0], distance=2.0)

    assert len(result.topology.vertices) == 8
    assert len(result.topology.faces) == 5
    assert result.topology.vertices[4] == pytest.approx((0, 0, 2))
    assert result.topology.faces[0] == (4, 5, 6, 7)
    assert len(result.created_faces) == 4


def test_region_extrude_does_not_build_internal_walls() -> None:
    topology = MeshTopology.from_data(
        [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)],
        [(0, 1, 4, 3), (1, 2, 5, 4)],
    )
    result = extrude_faces(topology, [0, 1], distance=1.0)

    assert len(result.topology.vertices) == 12
    assert len(result.topology.faces) == 8


def test_triangulate_delete_merge_and_bridge_are_valid_topology_edits() -> None:
    triangulated = triangulate_faces(_quad())
    assert triangulated.topology.faces == ((0, 1, 2), (0, 2, 3))

    deleted = delete_faces(triangulated.topology, [1])
    assert deleted.topology.faces == ((0, 1, 2),)

    merged = merge_vertices(triangulated.topology, [0, 1])
    assert len(merged.topology.vertices) == 3
    assert len(merged.topology.faces) == 1

    bridge_source = MeshTopology.from_data(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 2), (1, 0, 2), (1, 1, 2), (0, 1, 2)],
        [(0, 1, 2, 3), (4, 7, 6, 5)],
    )
    bridged = bridge_edge_loops(bridge_source, [0, 1, 2, 3], [4, 5, 6, 7])
    assert len(bridged.topology.faces) == 6
    bridged.topology.validate()


def test_split_edge_loop_traverses_quad_strip_and_preserves_shared_vertices() -> None:
    topology = MeshTopology.from_data(
        [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)],
        [(0, 1, 4, 3), (1, 2, 5, 4)],
    )

    result = split_edge_loop(topology, (0, 3), divisions=2)

    assert len(result.topology.vertices) == 12
    assert len(result.topology.faces) == 6
    assert len(result.created_vertices) == 6
    assert result.metadata["divisions"] == 2
    assert set(map(tuple, result.metadata["ring_edges"])) == {(0, 3), (1, 4), (2, 5)}
    result.topology.validate()


def test_split_edge_loop_rejects_non_quad_seed() -> None:
    topology = MeshTopology.from_data([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])

    with pytest.raises(ValueError, match="quadrilateral strip"):
        split_edge_loop(topology, (0, 1))


def test_bevel_boundary_edge_creates_inset_strip() -> None:
    result = bevel_edges(_quad(), [(0, 1)], width=0.2)

    assert len(result.topology.vertices) == 6
    assert len(result.topology.faces) == 2
    assert result.topology.faces[1] == (0, 1, 5, 4)
    assert result.metadata["segments"] == 1
    result.topology.validate()


def test_bevel_manifold_edge_creates_center_strip_and_endpoint_caps() -> None:
    topology = MeshTopology.from_data(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1, 0, 1), (1, 1, 1)],
        [(0, 1, 2, 3), (1, 4, 5, 2)],
    )

    result = bevel_edges(topology, [(1, 2)], width=0.1)

    assert len(result.topology.vertices) == 10
    assert len(result.topology.faces) == 5
    assert len(result.created_faces) == 3
    result.topology.validate()


def test_bevel_requires_vertex_disjoint_edges_per_pass() -> None:
    with pytest.raises(ValueError, match="vertex-disjoint"):
        bevel_edges(_quad(), [(0, 1), (1, 2)], width=0.1)


@pytest.mark.parametrize("point", [(1, 2), (float("nan"), 0, 0), (0, float("inf"), 0)])
def test_mesh_rejects_incomplete_or_nonfinite_positions(point):
    with pytest.raises(ValueError):
        MeshTopology.from_data([point, (0, 1, 0), (1, 0, 0)], [(0, 1, 2)])


@pytest.mark.parametrize("indices", [(0, 1.5, 2), (0, True, 2), (0, 1, 2, 1)])
def test_mesh_rejects_corrupted_face_indices(indices):
    with pytest.raises(ValueError):
        MeshTopology.from_data(_quad().vertices, [indices])


def test_topology_separates_shells_and_preserves_source_ids_without_welding():
    from tech_connector.game_engine.authoring.tc_mesh_modeling_service import inspect_mesh_topology

    points = [(0, 0, 0), (2, 0, 0), (0, 1, 0), (0, 0, 4)]
    shell = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
    mesh = MeshTopology.from_data(points * 2 + [(9, 9, 9)],
                                  shell + [tuple(i + 4 for i in f) for f in shell])
    report = inspect_mesh_topology(mesh)
    assert report["unused_vertices"] == [8]
    assert not report["non_manifold_edges"] and not report["boundary_edges"]
    assert not report["winding_conflicts"] and not report["zero_area_faces"]
    assert len(report["components"]) == 2
    part = report["components"][1]
    assert part["vertex_indices"] == part["face_indices"] == [4, 5, 6, 7]
    assert part["collision"] == {"shape": "box", "center": [1, 0.5, 2], "half_extents": [1, 0.5, 2]}


def test_topology_diagnostics_distinguish_shared_edges_and_point_contacts():
    from tech_connector.game_engine.authoring.tc_mesh_modeling_service import inspect_mesh_topology

    mesh = MeshTopology.from_data([*_quad().vertices, (2, 2, 0), (3, 3, 0), (0, 1, 2)],
                                  [(0, 1, 2), (0, 2, 1), (1, 2, 6), (2, 4, 5)])
    report = inspect_mesh_topology(mesh)
    assert report["non_manifold_edges"] == [[1, 2]]
    assert report["duplicate_faces"] == [1]
    assert report["zero_area_faces"] == [3]
    assert report["shared_vertices"] == [2]
    assert len(report["components"]) == 2
    flipped = MeshTopology.from_data(_quad().vertices, [(0, 1, 2), (2, 0, 3)])
    assert inspect_mesh_topology(flipped)["winding_conflicts"] == [[0, 2]]


def test_split_mesh_components_preserves_source_mapping_without_welding_shared_positions():
    from tech_connector.game_engine.authoring.tc_mesh_modeling_service import split_mesh_components

    source = MeshTopology.from_data(_quad().vertices * 2, [(7, 6, 5, 4), (0, 1, 2, 3)])
    parts = split_mesh_components(source)
    assert len(parts) == 2
    first, second = parts
    assert first.topology.faces == ((3, 2, 1, 0),)
    assert first.face_sources == (0,)
    assert first.metadata["vertex_sources"] == [4, 5, 6, 7]
    assert second.topology == _quad()
    assert second.face_sources == (1,)
    assert first.metadata["collision"]["center"] == [0.5, 0.5, 0]
    assert len(source.vertices) == 8
