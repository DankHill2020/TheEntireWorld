from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tech_connector.services.unreal.unreal_cpp_wrapper_service import (
    create_unreal_cpp_wrapper_plan,
    diagnose_unreal_cpp_build_environment,
    set_unreal_plugin_enabled_transactionally,
)


class TestUnrealCppWrapperRuntimeValidation(unittest.TestCase):
    def test_selection_context_is_importable_from_the_package(self):
        from tech_connector.services.unreal.contexts import UnrealSelectedContextService
        from tech_connector.services.unreal.contexts.selected_context import (
            UnrealSelectedContextService as implementation,
        )

        self.assertIs(UnrealSelectedContextService, implementation)

    def test_wrapper_context_previews_without_writing_to_the_project(self):
        from tech_connector.services.context_providers import CppWrapperContextProvider

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            request = "Expose a C++ animation function to Unreal Python"
            provider = CppWrapperContextProvider()
            items = provider.collect(request, project_root=tmp)
            self.assertEqual([item.kind for item in items], ["wrapper_plan"])
            self.assertIn("python_call", items[0].body)
            self.assertEqual(provider.collect("Inspect the current mesh"), [])
            self.assertEqual(list(root.iterdir()), [])

    def test_transactional_enable_refuses_source_only_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Probe.uproject").write_text('{"EngineAssociation":"5.8","Plugins":[]}', encoding="utf-8")
            create_unreal_cpp_wrapper_plan(root, "Expose runtime validation to Python", apply=True)
            diagnostic = diagnose_unreal_cpp_build_environment(root, root / "MissingEngine")
            result = set_unreal_plugin_enabled_transactionally(
                root,
                enabled=True,
                engine_root=root / "MissingEngine",
                apply=True,
            )
            descriptor = (root / "Probe.uproject").read_text(encoding="utf-8")

        self.assertFalse(diagnostic["gates"]["safe_to_enable"])
        self.assertFalse(result["ok"])
        self.assertNotIn("AIStudioBridge", descriptor)

    def test_runtime_montage_request_generates_pie_validation_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Probe.uproject").write_text("{}", encoding="utf-8")
            plan = create_unreal_cpp_wrapper_plan(
                root,
                "Expose PIE runtime montage validation to Python.",
                apply=True,
            ).to_dict()

        self.assertEqual(plan["capability"], "validate_character_montages_in_pie")
        self.assertEqual(plan["function_name"], "ValidateCharacterMontagesInPIE")
        self.assertIn("validate_character_montages_in_pie", plan["python_call"])

    def test_auto_placement_reuses_existing_project_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Probe.uproject").write_text("{}", encoding="utf-8")
            existing = root / "Plugins" / "AIStudioBridge"
            existing.mkdir(parents=True)
            plan = create_unreal_cpp_wrapper_plan(root, "Expose to Python", apply=False).to_dict()
        self.assertEqual(Path(plan["plugin_root"]), existing)

    def test_runtime_wrapper_contains_anim_instance_montage_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Probe.uproject").write_text("{}", encoding="utf-8")
            plan = create_unreal_cpp_wrapper_plan(
                root,
                "Expose runtime play anim montage validation in PIE.",
                apply=True,
            ).to_dict()
            plugin_root = Path(plan["plugin_root"])
            descriptor = (plugin_root / "AIStudioBridge.uplugin").read_text(encoding="utf-8")
            cpp = (plugin_root / "Source" / "AIStudioBridge" / "Private" / "AIStudioBridgeLibrary.cpp").read_text(
                encoding="utf-8"
            )
            header = (plugin_root / "Source" / "AIStudioBridge" / "Public" / "AIStudioBridgeLibrary.h").read_text(
                encoding="utf-8"
            )

        self.assertIn("ValidateCharacterMontagesInPIE", header)
        self.assertIn('"EnabledByDefault": false', descriptor)
        self.assertIn("InspectAnimationSequence", header)
        self.assertIn("InspectCharacterInPIE", header)
        self.assertIn("GEditor->PlayWorld", cpp)
        self.assertIn("Montage_Play", cpp)
        self.assertIn("Montage_IsActive", cpp)
        self.assertIn("ExpectedAnimClassContains", cpp)
        self.assertIn("GetNumberOfSampledKeys", cpp)
        self.assertIn("GetMovementName", cpp)
        self.assertIn("GetCurrentActiveMontage", cpp)
        self.assertIn("FindFProperty", cpp)

    def test_apply_writes_reflected_wrapper_when_body_is_functional(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Probe.uproject").write_text("{}", encoding="utf-8")
            plan = create_unreal_cpp_wrapper_plan(
                root,
                "add anim graph state to anim blueprint",
                apply=True,
            ).to_dict()
            plugin_root = Path(plan["plugin_root"])
            cpp = (plugin_root / "Source" / "AIStudioBridge" / "Private" / "AIStudioBridgeLibrary.cpp").read_text(
                encoding="utf-8"
            )
            self.assertTrue((plugin_root / "AIStudioBridge.uplugin").exists())

            self.assertTrue(plan["ok"])
            self.assertEqual("functional", plan["functional_body_contract"]["status"])
            self.assertTrue(all(row["action"] == "write" for row in plan["files"]))
            self.assertNotIn("cpp_body_required", cpp)
            self.assertIn("FEdGraphSchemaAction_NewStateNode::SpawnNodeFromTemplate<UAnimStateNode>", cpp)


class TestWrapperReview(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        from tech_connector.services.unreal import unreal_cpp_wrapper_service as service

        self.service = service
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "Probe.uproject"
        self.project.write_text('{"Plugins":[{"Name":"AIStudioBridge","Enabled":true}]}', encoding="utf-8")
        self.prompt = "add anim graph state to anim blueprint"
        for name in ("_existing_plugin_function_status", "_domain_operation_coverage_for_request"):
            mock = patch.object(service, name, return_value=None)
            mock.start()
            self.addCleanup(mock.stop)

    def plan(self, **kwargs):
        return create_unreal_cpp_wrapper_plan(self.root, self.prompt, **kwargs)

    def test_wrapper_updates_require_matching_preview_even_when_other_files_are_new(self):
        preview = self.plan()
        self.assertTrue(preview.ok)
        descriptor = Path(preview.files[0]["path"])
        descriptor.parent.mkdir(parents=True)
        descriptor.write_text("user edit", encoding="utf-8")
        self.assertFalse(self.plan(apply=True, review_signature=preview.review_signature).ok)
        self.assertFalse(self.plan(apply=True).ok)
        self.assertEqual(descriptor.read_text(encoding="utf-8"), "user edit")
        self.assertEqual(list(descriptor.parent.iterdir()), [descriptor])
        fresh = self.plan()
        self.assertEqual(fresh.files[0]["change"], "update")
        result = self.plan(apply=True, review_signature=fresh.review_signature)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(all(Path(row["path"]).is_file() for row in result.files))
        source = descriptor.parent / "Source" / "AIStudioBridge" / "Private"
        self.assertTrue((source / "AIStudioBridgeReflection.h").is_file())
        self.assertTrue((source / "AIStudioBridgeLibraryPhysics.inl").is_file())

    def test_preview_also_pins_generated_content_and_requested_action(self):
        from unittest.mock import patch

        preview = self.plan()
        with patch.object(self.service, "_build_cs_text", return_value="new source"):
            self.assertFalse(self.plan(apply=True, review_signature=preview.review_signature).ok)
        changed = create_unreal_cpp_wrapper_plan(
            self.root, self.prompt + " now", apply=True, review_signature=preview.review_signature)
        self.assertFalse(changed.ok)
        self.assertFalse(Path(preview.plugin_root).exists())

    def test_late_conflict_rolls_back_earlier_changes_without_overwriting_a_competitor(self):
        from unittest.mock import patch

        initial = self.plan()
        first, second = (Path(row["path"]) for row in initial.files[:2])
        first.parent.mkdir(parents=True)
        first.write_text("original", encoding="utf-8")
        preview = self.plan()
        publish = self.service.write_reviewed_file

        def concurrent_writer(path, before, after):
            if path == second:
                second.parent.mkdir(parents=True)
                second.write_text("other writer", encoding="utf-8")
            publish(path, before, after)

        with patch.object(self.service, "write_reviewed_file", concurrent_writer):
            result = self.plan(apply=True, review_signature=preview.review_signature)
        self.assertFalse(result.ok)
        self.assertEqual(first.read_text(encoding="utf-8"), "original")
        self.assertEqual(second.read_text(encoding="utf-8"), "other writer")

    def test_rollback_conflict_preserves_late_edits_and_requires_inspection(self):
        from unittest.mock import patch

        initial = self.plan()
        first, second = (Path(row["path"]) for row in initial.files[:2])
        publish = self.service.write_reviewed_file

        def concurrent_writer(path, before, after):
            if path == second:
                first.write_text("edited after publish", encoding="utf-8")
                raise OSError("busy")
            publish(path, before, after)

        with patch.object(self.service, "write_reviewed_file", concurrent_writer):
            result = self.plan(apply=True, review_signature=initial.review_signature)
        self.assertFalse(result.ok)
        self.assertTrue(result.requires_reconciliation)
        self.assertEqual(first.read_text(encoding="utf-8"), "edited after publish")

    def test_editor_applies_exact_preview_and_reports_conflict(self):
        from unittest.mock import Mock, patch
        from tech_connector.app import unreal_editor_actions as actions

        initial = self.plan()
        existing = Path(initial.files[0]["path"])
        existing.parent.mkdir(parents=True)
        existing.write_text("before", encoding="utf-8")
        editor = Mock(settings={"active_project": str(self.root)})
        editor.input.text.return_value = self.prompt

        def save_during_review(*_):
            existing.write_text("different", encoding="utf-8")
            return actions.QMessageBox.Yes

        show = actions.UnrealEditorActionsMixin.direct_unreal_create_cpp_wrapper_from_text
        with patch.object(actions.QMessageBox, "question", side_effect=save_during_review):
            show(editor)
        editor.set_card.assert_called_with("unreal", "bad", "Wrapper blocked")
        self.assertEqual(existing.read_text(encoding="utf-8"), "different")
        with patch.object(actions.QMessageBox, "question", return_value=actions.QMessageBox.Yes):
            show(editor)
        editor.set_card.assert_called_with("unreal", "ok", "Wrapper files created")
        self.assertNotEqual(existing.read_text(encoding="utf-8"), "different")

    def test_descriptor_preview_conflict_and_concurrent_save_preserve_winner(self):
        from unittest.mock import patch

        preview = set_unreal_plugin_enabled_transactionally(self.project, enabled=False)
        self.project.write_text('{"Plugins":[]}', encoding="utf-8")
        blocked = set_unreal_plugin_enabled_transactionally(
            self.project, enabled=False, apply=True, review_signature=preview["review_signature"])
        self.assertFalse(blocked["ok"])
        publish = self.service.write_reviewed_file

        def concurrent_writer(path, before, after):
            self.project.write_text('{"Other":true}', encoding="utf-8")
            publish(path, before, after)

        with patch.object(self.service, "write_reviewed_file", concurrent_writer):
            result = set_unreal_plugin_enabled_transactionally(self.project, enabled=False, apply=True)
        self.assertFalse(result["ok"])
        self.assertEqual(self.project.read_text(encoding="utf-8"), '{"Other":true}')

    def test_explicit_descriptor_never_replaces_another_project_or_shared_temp_file(self):
        import json

        other = self.root / "A.uproject"
        other.write_text("{}", encoding="utf-8")
        temporary = self.project.with_suffix(".uproject.aistudio.tmp")
        temporary.write_text("busy", encoding="utf-8")
        self.assertFalse(set_unreal_plugin_enabled_transactionally(self.root, enabled=False, apply=True)["ok"])
        preview = set_unreal_plugin_enabled_transactionally(self.project, enabled=False)
        result = set_unreal_plugin_enabled_transactionally(
            self.project, enabled=False, apply=True, review_signature=preview["review_signature"])
        self.assertTrue(result["ok"] and result["changed"])
        self.assertFalse(json.loads(self.project.read_text(encoding="utf-8"))["Plugins"][0]["Enabled"])
        self.assertEqual(temporary.read_text(encoding="utf-8"), "busy")
        self.assertEqual(other.read_text(encoding="utf-8"), "{}")


if __name__ == "__main__":
    unittest.main()
