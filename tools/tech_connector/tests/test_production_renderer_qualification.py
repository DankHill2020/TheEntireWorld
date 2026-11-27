from tech_connector.game_engine.integration.production_renderer_qualification_service import (
    append_streaming_cells,
)


def test_renderer_stress_streaming_cells_cover_every_entity_once(tmp_path):
    scene = tmp_path / "stress.tcruntime"
    scene.write_text("TCRUNTIME\t1\n", encoding="utf-8")

    count = append_streaming_cells(scene, entity_count=425, entities_per_cell=200)
    rows = scene.read_text(encoding="utf-8").splitlines()
    cells = [row.split("\t") for row in rows if row.startswith("STREAMCELL\t")]

    assert count == 3
    assert len(cells) == 3
    members = [value for row in cells for value in row[7:]]
    assert len(members) == 425
    assert len(set(members)) == 425
    assert members[0] == "VisibilityStress::000000"
    assert members[-1] == "VisibilityStress::000424"
