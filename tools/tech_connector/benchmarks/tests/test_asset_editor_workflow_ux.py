from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.assets import AssetDatabase, RIG_ASSET_TYPES, builtin_asset_type_registry
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.asset_editor_workspace import (
    AssetWorkflowGuide,
    DedicatedAssetEditor,
    EDITOR_PAGES,
)
from tech_connector.ui.game_engine.asset_specialized_editors import (
    EffectTimelineEditorWidget, EmitterStackEditorWidget, InventoryLoadoutEditorWidget,
    RigAssetRelationshipViewportWidget, RigAssetStructuredEditorWidget,
)


class AssetEditorWorkflowUxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_every_registered_asset_type_has_plain_language_workflow(self) -> None:
        registry = builtin_asset_type_registry()
        guide = AssetWorkflowGuide()
        try:
            for descriptor in registry.all():
                guide.load_asset(descriptor, "authored")
                purpose = guide.purpose_label.text()
                steps = guide.steps_label.text()
                outcome = guide.outcome_label.text()
                self.assertTrue(purpose.strip(), descriptor.type_id)
                self.assertIn("WORKFLOW", steps, descriptor.type_id)
                self.assertGreaterEqual(steps.count("→"), 2, descriptor.type_id)
                self.assertIn("RESULT", outcome, descriptor.type_id)
                self.assertIn("Readiness:", outcome, descriptor.type_id)
                self.assertIn("Runtime update:", outcome, descriptor.type_id)
        finally:
            guide.close()

    def test_imported_and_read_only_assets_explain_ownership(self) -> None:
        descriptor = builtin_asset_type_registry().require("tc.static_mesh")
        guide = AssetWorkflowGuide()
        try:
            guide.load_asset(descriptor, "import")
            self.assertIn("Reimport Source", guide.purpose_label.text())
            guide.load_asset(descriptor, "readonly")
            self.assertIn("read-only", guide.purpose_label.text())
            self.assertIn("convert a TC asset", guide.purpose_label.text())
        finally:
            guide.close()

    def test_inventory_loadout_has_structured_item_and_ability_slot_editor(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            api = TCEditorAPI(root, database=database)
            sword = api.create_item_definition("Sword", item_id="sword", category="sword")
            ability = api.create_gameplay_system_asset(
                "tc.gameplay_ability", "Dash", properties={"events": [{"name": "Dash"}]},
            )
            inventory = api.create_inventory_definition("Player Loadout")
            widget = InventoryLoadoutEditorWidget(database)
            try:
                widget.load_settings(api.get_gameplay_system_asset(inventory.asset_id))
                self.assertEqual(widget.table.rowCount(), 10)
                self.assertTrue(any(
                    widget.table.cellWidget(row, 4).findData(sword.asset_id) >= 0
                    for row in range(widget.table.rowCount())
                ))
                ability_rows = [
                    row for row in range(widget.table.rowCount())
                    if widget.table.item(row, 0).text() == "ability_slots"
                ]
                self.assertTrue(ability_rows)
                self.assertTrue(all(widget.table.cellWidget(row, 4).findData(ability.asset_id) >= 0 for row in ability_rows))
                self.assertEqual(widget.validation_issues(), [])
            finally:
                widget.close()

    def test_effect_modules_have_editable_structured_parameters(self) -> None:
        widget = EmitterStackEditorWidget()
        try:
            widget.load_emitters([{
                "id": "sparks", "name": "Sparks", "spawn_rate": 10.0, "capacity": 128,
                "modules": [{
                    "id": "gravity", "type": "gravity", "phase": "particle_update",
                    "enabled": True, "parameters": {"vector": [0.0, -9.81, 0.0]},
                }],
                "renderers": [{"type": "sprite"}],
            }])
            self.assertEqual(widget.module_parameters.rowCount(), 1)
            widget.module_parameters.item(0, 1).setText("[0,-4,0]")
            values = widget.emitters()
            self.assertEqual(values[0]["modules"][0]["parameters"]["vector"], [0, -4, 0])
        finally:
            widget.close()

    def test_effect_emitters_expose_and_preserve_a_renderer_stack(self) -> None:
        widget = EmitterStackEditorWidget()
        try:
            widget.load_emitters([{
                "id": "sparks", "name": "Sparks", "spawn_rate": 10.0, "capacity": 128,
                "modules": [{"id": "init", "type": "initialize", "phase": "particle_spawn", "parameters": {}}],
                "renderers": [
                    {"id": "sprite", "type": "sprite", "blend_mode": "additive", "material_asset_id": "mat.spark"},
                    {"id": "ribbon", "type": "ribbon", "blend_mode": "alpha", "material_asset_id": "mat.trail"},
                ],
            }])
            self.assertEqual(2, widget.renderers.count())
            widget.renderers.setCurrentRow(1)
            widget.renderer_blend.setCurrentText("refractive")
            values = widget.emitters()
            self.assertEqual("sprite", values[0]["renderers"][0]["type"])
            self.assertEqual("ribbon", values[0]["renderers"][1]["type"])
            self.assertEqual("refractive", values[0]["renderers"][1]["blend_mode"])
            self.assertEqual("mat.trail", values[0]["renderers"][1]["material_asset_id"])
        finally:
            widget.close()

    def test_effect_timeline_controls_target_live_garden_playback(self) -> None:
        widget = EffectTimelineEditorWidget()
        requests: list[tuple[str, dict]] = []
        widget.playbackRequested.connect(lambda action, payload: requests.append((action, dict(payload))))
        try:
            widget.preview_fps.setValue(60.0)
            widget.time_scale.setValue(0.5)
            widget.play_button.click()
            self.assertEqual("play", requests[-1][0])
            self.assertEqual(60.0, requests[-1][1]["frame_rate"])
            self.assertEqual(0.5, requests[-1][1]["time_scale"])
            self.assertTrue(requests[-1][1]["fixed_step"])
            self.assertIn("existing Garden viewport", widget.live_status.text())
            widget.record_cache_button.click()
            self.assertEqual("start_cache", requests[-1][0])
            widget.stop_cache_button.click()
            self.assertEqual("stop_cache", requests[-1][0])
            self.assertIn("bake/export", widget.live_status.text())
        finally:
            widget.close()

    def test_every_declared_editor_page_has_actionable_guidance(self) -> None:
        registry = builtin_asset_type_registry()
        self.assertEqual(
            {descriptor.type_id for descriptor in registry.all()},
            set(EDITOR_PAGES),
            "Every registered asset type must have an intentional editor journey.",
        )
        for type_id, pages in EDITOR_PAGES.items():
            family = registry.require(type_id).family
            for index, page in enumerate(pages):
                guidance = DedicatedAssetEditor._page_task_guidance(
                    type_id, family, page, index, len(pages),
                )
                self.assertIn(f"STEP {index + 1} OF {len(pages)}", guidance)
                self.assertGreater(len(guidance), 60)
                self.assertTrue(guidance.endswith("."), (type_id, page, guidance))

    def test_rig_editor_uses_structured_rows_instead_of_raw_json_as_primary_control(self) -> None:
        widget = RigAssetStructuredEditorWidget("tc.rig_definition")
        try:
            widget.load_settings({
                "match_mode": "custom",
                "joints": [{"name": "root", "parent": ""}],
                "controls": [{"name": "root_ctrl", "type": "transform"}],
                "custom_attributes": [], "unsupported_nodes": [],
            })
            self.assertEqual(widget.tree.topLevelItemCount(), 4)
            self.assertIn("2 authored entries", widget.summary.text())
            controls = widget.tree.topLevelItem(1)
            widget.tree.setCurrentItem(controls)
            widget._add()
            values = widget.settings()
            self.assertEqual(len(values["controls"]), 2)
            self.assertNotIn("{\"", widget.summary.text())
        finally:
            widget.close()

    def test_every_rig_asset_has_relationship_viewport_with_frameable_content(self) -> None:
        payloads = {
            "tc.rig_definition": {"joints": [{"name": "root"}, {"name": "pelvis", "parent": "root"}]},
            "tc.rig_mapping": {"roles": {"hips": "pelvis"}},
            "tc.rig_module": {"modules": [{"name": "Spine", "nodes": ["pelvis", "chest"]}]},
            "tc.control_shape_library": {"shapes": [{"name": "circle"}]},
            "tc.constraint_graph": {"constraints": [{"name": "parent", "driver": "ctrl", "driven": "joint"}]},
            "tc.deformer_graph": {"deformers": [{"name": "skin"}], "evaluation_order": ["skin", "corrective"]},
            "tc.corrective_shape_set": {"shapes": [{"name": "elbow_fix", "driver": "elbow"}]},
            "tc.pose_library": {"poses": [{"name": "Bind"}]},
            "tc.rig_test_pose_set": {"tests": [{"name": "Shoulder Range"}]},
            "tc.rig_calibration_profile": {"measurements": {"height": 1.8}},
            "tc.blend_shape_rig": {"channels": [{"name": "smile", "driver": "mouth_ctrl"}]},
            "tc.pose_space_deformer": {"deformers": [{"name": "shoulder_psd", "driver": "shoulder"}]},
            "tc.muscle_rig": {"muscles": [{"name": "bicep", "attachments": ["upperarm", "forearm"]}]},
            "tc.facial_rig": {"controls": [{"name": "jaw_ctrl", "target": "jaw"}]},
            "tc.body_rig": {"modules": [{"name": "Body", "nodes": ["hips", "spine"]}]},
            "tc.retarget_profile": {"chain_mapping": [{"name": "Left Arm", "source": "src_arm", "target": "dst_arm"}]},
        }
        self.assertEqual(set(payloads), set(RIG_ASSET_TYPES))
        for type_id, values in payloads.items():
            widget = RigAssetRelationshipViewportWidget(type_id)
            try:
                widget.load_settings(values)
                self.assertGreater(widget.node_count, 0, type_id)
                self.assertIn("nodes", widget.summary.text(), type_id)
            finally:
                widget.close()

    def test_blend_shape_editor_exposes_corrective_transfer_action(self) -> None:
        widget = RigAssetStructuredEditorWidget("tc.blend_shape_rig")
        try:
            widget.load_settings({"channels": [{"name": "elbow_fix", "frames": [{"weight": 1.0, "deltas": {"3": [0.1, 0.0, 0.0]}}]}]})
            self.assertFalse(widget.transfer_button.isHidden())
            self.assertIn("Unreal", widget.transfer_button.toolTip())
        finally:
            widget.close()


if __name__ == "__main__":
    unittest.main()
