from __future__ import annotations

from tech_connector.game_engine.integration.dcc_source_parity_qualification_service import (
    qualify_dcc_source_parity,
)


class _BlenderSnapshotBridge:
    def __init__(self, scene: str) -> None:
        self.scene = scene
        self.received: dict[str, object] = {}

    def session_info(self, *, port: int, timeout: float):
        return {
            "ok": True,
            "port": port,
            "pid": 42,
            "session_id": "blender:42:scene",
            "scene": self.scene,
            "selection": ["Cube"],
            "frame": 1.0,
        }

    def get_scene_snapshot(
        self, *, port: int, selected_only: bool, include_geometry: bool,
        include_materials: bool, limit: int, timeout: float,
    ):
        self.received = {
            "port": port,
            "selected_only": selected_only,
            "include_geometry": include_geometry,
            "include_materials": include_materials,
            "limit": limit,
            "timeout": timeout,
        }
        return True, {
            "schema": "tech_connector.blender.scene_snapshot.v1",
            "provider_id": "blender",
            "process_id": 42,
            "scene": self.scene,
            "objects": [{
                "name": "Cube", "type": "mesh", "material_slots": ["Material"],
            }],
            "materials": {"Material": {"name": "Material"}},
            "material_assignments": [{"object": "Cube", "material": "Material"}],
        }


def test_source_parity_negotiates_bridge_snapshot_keywords(tmp_path) -> None:
    scene = tmp_path / "source.blend"
    scene.write_bytes(b"blend")
    bridge = _BlenderSnapshotBridge(str(scene))

    receipt = qualify_dcc_source_parity("blender", 7021, bridge=bridge)

    assert receipt["errors"] == []
    assert receipt["snapshot_schema"] == "tech_connector.blender.scene_snapshot.v1"
    assert receipt["snapshot_provider"] == "blender"
    assert bridge.received["port"] == 7021
    assert "include_faces" not in bridge.received
