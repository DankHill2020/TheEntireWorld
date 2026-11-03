import os
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.runtime.runtime_participation_service import (
    runtime_entity_copy,
    runtime_participation,
)
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import ThreeDMeshPainterViewportMixin02
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_04 import ThreeDMeshPainterViewportMixin04
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance
from tech_connector.ui.game_engine.engine_workspace import ActorDetailsPanel


def test_external_reference_is_editor_only_until_promoted_to_tc_asset():
    external = {"name": "MayaBody", "source_link": {"provider": "maya:7001", "native_id": "|Body"}}
    assert runtime_participation(external)["play"] is False
    assert runtime_entity_copy(external) is None

    promoted = {
        **external,
        "asset_instance": {"asset_id": "tc.asset.body", "type_id": "tc.skeletal_mesh", "source": "Body.tcasset"},
        "participation": {"play": True, "build": True, "reason": "tc_asset"},
    }
    assert runtime_participation(promoted)["play"] is True
    promoted["components"] = [
        {"type": "skeletal_mesh", "enabled": True},
        {"type": "rig_control", "editor_only": True},
    ]
    runtime_copy = runtime_entity_copy(promoted)
    assert runtime_copy is not None
    assert [component["type"] for component in runtime_copy["components"]] == ["skeletal_mesh"]


def test_pie_filters_external_actors_and_authoring_controls():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        scene = root / "unified.tcscene"
        document = FederatedSceneDocument(name="Unified", metadata={"runtime_world": {"entities": [
            {
                "entity_id": "maya-ref", "name": "MayaReference",
                "source_link": {"provider": "maya:7001", "native_id": "|Rig|Body"},
                "source_reference": True,
            },
            {
                "entity_id": "tc-hero", "name": "TCHero",
                "asset_instance": {"asset_id": "tc.asset.hero", "type_id": "tc.skeletal_mesh", "source": "builtin:cube"},
                "participation": {"editor": True, "play": True, "build": True, "reason": "tc_asset"},
                "render": {"mesh": "builtin:cube", "material": "builtin:default_pbr"},
                "components": [
                    {"type": "skeletal_mesh", "enabled": True},
                    {"type": "rig_control", "editor_only": True},
                ],
            },
        ]}})
        save_federated_scene(scene, document)
        receipt = compile_tcscene_for_runtime(scene, root / "play.tcruntime")
        payload = receipt.runtime_manifest.read_text(encoding="utf-8")
        assert "TCHero" in payload
        assert "MayaReference" not in payload
        assert receipt.entities == 1
        assert any("Excluded 1 editor-only/source-reference actor" in warning for warning in receipt.warnings)


def test_selected_live_dcc_object_promotes_to_project_tc_asset_path():
    class ViewportHarness:
        promote_selected_dcc_object_to_tc_asset = ThreeDMeshPainterViewportMixin02.promote_selected_dcc_object_to_tc_asset

        def __init__(self):
            self._selected_scene_proxy = SceneProxyInstance(
                index=0, provider_id="maya:7001", native_id="|Character|Earrings_Geo", name="Earrings Geo"
            )
            self.request = None

        def execute_adaptive_scene_command(self, command, payload):
            self.request = (command, dict(payload))
            return {"started": True}

        def window(self):
            return self

    with TemporaryDirectory() as directory:
        viewport = ViewportHarness()
        result = viewport.promote_selected_dcc_object_to_tc_asset(directory)
        command, payload = viewport.request
        assert command == "scene.convert_selection_to_tc"
        assert payload["source_provider"] == "maya:7001"
        assert payload["source_native_id"] == "|Character|Earrings_Geo"
        assert Path(payload["output_path"]).relative_to(Path(directory)) == Path(
            "Assets/Converted/Maya/Earrings_Geo.tcscene"
        )
        assert result["started"] is True
        assert result["output_path"] == payload["output_path"]


def test_rig_node_proxy_uses_authoritative_snapshot_channels_not_zero_defaults():
    class RigProxyHarness:
        _scene_proxy_for_rig_node = ThreeDMeshPainterViewportMixin04._scene_proxy_for_rig_node

        def __init__(self):
            self.mesh = type("Mesh", (), {"scene_proxy_objects": [], "scene_center": (0.0, 0.0, 0.0), "scene_scale": 1.0})()
            self._dcc_scene_snapshots = {
                "maya:7001": {
                    "unit_linear": "centimeters",
                    "up_axis": "y",
                    "objects": [{
                        "native_id": "|Character|pelvis_ctrl",
                        "world_matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 14.743, 0, 0, 1],
                        "translation": [14.743, 0.0, 0.0],
                        "rotation": [0.0, 0.0, 0.0],
                        "scale": [1.0, 1.0, 1.0],
                    }],
                }
            }

    node = {
        "name": "pelvis_ctrl",
        "source_type": "transform",
        "source_ref": {"provider_id": "maya:7001", "native_id": "|Character|pelvis_ctrl"},
        "attributes": {"worldMatrix[0]": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 14.743, 0, 0, 1]},
    }
    proxy = RigProxyHarness()._scene_proxy_for_rig_node(node)
    assert proxy["name"] == "pelvis_ctrl"
    assert proxy["source_transform"]["translation"] == [14.743, 0.0, 0.0]
    assert proxy["local_transform"]["translation"] == [14.743, 0.0, 0.0]


def test_shared_details_shows_linked_dcc_name_and_authoritative_channels():
    QApplication.instance() or QApplication([])

    class Viewport:
        def __init__(self):
            self._selected_scene_proxy = SceneProxyInstance(
                index=0,
                provider_id="maya:7001",
                native_id="|Character|pelvis_ctrl",
                name="pelvis_ctrl",
                source_transform={"translation": [14.743, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
                local_transform={"translation": [14.743, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
            )

        def _runtime_entity_for_proxy(self, _proxy):
            return None

        def selected_level_actor_proxies(self):
            return []

    panel = ActorDetailsPanel(Viewport())
    assert panel.name.text() == "pelvis_ctrl"
    assert panel.position[1][0].value() == 14.743
    assert panel.promote_source.isVisibleTo(panel)
    panel.deleteLater()


def test_shared_details_treats_converted_proxy_as_embedded_tc_content():
    QApplication.instance() or QApplication([])

    class Viewport:
        def __init__(self):
            self._selected_scene_proxy = SceneProxyInstance(
                index=0,
                provider_id="tech_connector",
                native_id="tc:node:pelvis_ctrl",
                name="pelvis_ctrl",
                source_transform={"translation": [0.0, 0.0, 0.0]},
                local_transform={"translation": [0.0, 0.0, 0.0]},
            )

        def _runtime_entity_for_proxy(self, _proxy):
            return None

        def selected_level_actor_proxies(self):
            return []

    panel = ActorDetailsPanel(Viewport())
    assert panel.title.text() == "TC-native object — embedded"
    assert "without a DCC bridge" in panel.participation.text()
    assert not panel.promote_source.isVisibleTo(panel)
    panel.deleteLater()
