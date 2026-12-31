"""A connected Codex edit uses one staged agent turn and validates its diff."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tech_connector.services import project_edit_codex_preview_service as service


class CodexCloudPreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        owner = self.root / "blender_tools" / "mesh.py"
        owner.parent.mkdir(parents=True)
        owner.write_text("def count():\n    return 1\n", encoding="utf-8")
        self.owner = owner
        self.executable = self.root / "codex.exe"
        self.executable.write_text("fake", encoding="utf-8")
        self.workflow = SimpleNamespace(
            root=str(self.root),
            manifest=[{"path": "blender_tools/mesh.py", "is_test": False}],
            dry_run=True,
            approved_plan_id="approved",
            approval_id="approved",
            resolved_route=SimpleNamespace(
                provider="openai", transport="account",
                cloud_active=True, model="gpt-6.1-sol",
            ),
            requirement_ledger=[{"text": "count returns 2"}],
            user_prompt="Edit blender_tools/mesh.py so count returns 2",
            timeout=30,
            timings=[],
            implementation_plan={},
        )

    def _fake_run(self, command, **kwargs):
        staged_root = Path(command[command.index("-C") + 1])
        staged_owner = staged_root / "blender_tools" / "mesh.py"
        self.assertEqual(staged_owner.read_text(encoding="utf-8"),
                         self.owner.read_text(encoding="utf-8"))
        staged_owner.write_text("def count() -> int:\n    return 2\n", encoding="utf-8")
        self.assertEqual(kwargs["cwd"], staged_root)
        self.assertEqual(kwargs["env"]["CODEX_HOME"], "C:/codex-profile")
        self.assertIn("--approve-for-me", command)
        self.assertIn("--ignore-rules", command)
        self.assertIn("approved paths", kwargs["input"])
        self.assertIn(":param name:", kwargs["input"])
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"type": "turn.completed", "usage": {"input_tokens": 80}}),
            stderr="",
        )

    def test_reference_is_available_but_never_an_edit_target(self) -> None:
        helper = self.owner.with_name("units.py")
        helper.write_bytes(b"LIMIT = 2\r\n")
        self.workflow.user_prompt += ". Read blender_tools/units.py for context."
        other = self.owner.with_name("private.py")
        other.write_text("DO_NOT_STAGE = True", encoding="utf-8")

        def turn(command, **kwargs):
            staged = kwargs["cwd"] / "blender_tools"
            self.assertEqual((staged / helper.name).read_bytes(), helper.read_bytes())
            self.assertFalse((staged / other.name).exists())
            self.assertIn("Read-only project references", kwargs["input"])
            result = self._fake_run(command, **kwargs)
            if mode == "agent":
                (staged / helper.name).write_bytes(b"LIMIT = 4")
            elif mode == "editor":
                helper.write_bytes(b"LIMIT = 5")
            elif mode == "target":
                self.owner.write_bytes(b"# Concurrent edit")
            return result

        for mode in ("clean", "agent", "editor", "target"):
            with self.subTest(mode=mode), \
                 patch.object(service, "resolve_provider_executable", return_value=str(self.executable)), \
                 patch.object(service, "_provider_environment", return_value={"CODEX_HOME": "C:/codex-profile"}), \
                 patch.object(service.subprocess, "run", side_effect=turn):
                result = service.try_codex_cloud_preview(self.workflow)
                if mode == "clean":
                    self.assertTrue(result.ok)
                    self.assertEqual(len(result.preview.changes), 1)
                    self.assertEqual(result.timings[-1]["read_only_file_count"], 1)
                else:
                    self.assertIsNone(result)
                    reason = "read_only_dependency_changed" if mode == "agent" else "project_source_changed"
                    self.assertEqual(self.workflow.timings[-1]["failure_reason"], reason)

    def test_missing_or_conflicting_reference_does_not_start_turn(self) -> None:
        for path in ("blender_tools/missing.py", "blender_tools/mesh.py"):
            self.workflow.user_prompt = "Read-only: " + path + ". Update the count."
            with patch.object(service, "resolve_provider_executable", return_value=str(self.executable)), \
                 patch.object(service.subprocess, "run") as turn:
                self.assertIsNone(service.try_codex_cloud_preview(self.workflow))
                turn.assert_not_called()
                self.assertEqual(self.workflow.timings[-1]["failure_reason"], "invalid_read_only_dependency")

    def test_no_authorization_or_implicit_read_access(self) -> None:
        from tech_connector.services.read_only_dependency_evidence_service import read_only_project_sources
        for text in ("Do not read blender_tools/mesh.py", "Read ../blender_tools/mesh.py",
                     "Read C:/blender_tools/mesh.py", "Read blender_tools/mesh.py.bak",
                     "The module is blender_tools/mesh.py"):
            self.assertEqual(read_only_project_sources(self.root, text, set(), max_bytes=200), {})
        self.workflow.approval_id = self.workflow.approved_plan_id = ""
        with patch.object(service.subprocess, "run") as turn:
            self.assertIsNone(service.try_codex_cloud_preview(self.workflow))
            turn.assert_not_called()

    def test_validate_project_imports_without_loading_the_project(self) -> None:
        import ast
        import sys
        from tech_connector.services.project_edit.validation.hosts import _imported_call_api_contracts

        package = self.root / "meshes"
        package.mkdir()
        (package / "__init__.py").write_text(
            "from .formats import encode as dump\n", encoding="utf-8")
        (package / "formats.py").write_text(
            "raise RuntimeError('host only')\ndef encode(*, model): pass\nlimit = 2\n",
            encoding="utf-8")
        before = list(sys.path)
        source = ("from .formats import encode as save, missing, limit\n"
                  "from meshes import dump\n"
                  "save(model=None)\ndump(model=None)\nmissing()\nlimit()\n")
        errors, missing = _imported_call_api_contracts(
            ast.parse(source), current_module="meshes.output",
            candidate_module_trees={}, project_root=str(self.root))
        self.assertEqual(errors, ["meshes.formats.limit", "meshes.formats.missing"])
        self.assertEqual(missing, [])
        self.assertEqual(before, sys.path)

    def test_one_staged_turn_yields_reviewable_preview(self) -> None:
        with patch.object(service, "resolve_provider_executable", return_value=str(self.executable)), \
             patch.object(service, "_provider_environment", return_value={"CODEX_HOME": "C:/codex-profile"}), \
             patch.object(service.subprocess, "run", side_effect=self._fake_run) as run:
            result = service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result)
        self.assertTrue(result.ok)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.owner.read_text(encoding="utf-8"), "def count():\n    return 1\n")
        changes = json.loads(result.candidate)["changes"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["path"], str(self.owner))
        self.assertIn("return 2", changes[0]["new_content"])
        self.assertEqual(result.timings[-1]["stage"], "codex_single_turn_preview")

    def test_long_line_presentation_is_fixed_without_another_agent_turn(self) -> None:
        import subprocess
        original_run=subprocess.run
        calls=[]
        def run(command,**kwargs):
            if command[0]==sys.executable:
                calls.append('proof')
                return original_run(command,**kwargs)
            calls.append('agent')
            root=Path(command[command.index('-C')+1])
            source='def count() -> int:\n    """Return the valid total.\n\n    :return: Sum of valid values.\n    """\n    values=(2,0)\n    return sum(value for value in values if value >= 0 and value <= 100 and isinstance(value,int) and not isinstance(value,bool))\n'
            (root/'blender_tools/mesh.py').write_text(source,encoding='utf-8')
            proofs=root/'_tc_validation';proofs.mkdir()
            (proofs/'test_count.py').write_text('import unittest\nimport importlib.util\nspec=importlib.util.spec_from_file_location("staged_subject","blender_tools/mesh.py")\nmodule=importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\nclass Proof(unittest.TestCase):\n    def test_result(self): self.assertEqual(module.count(),2)\n',encoding='utf-8')
            return SimpleNamespace(returncode=0,stdout='{"type":"turn.completed","usage":{}}',stderr='')
        with patch.object(service,'resolve_provider_executable',return_value=str(self.executable)), patch.object(service,'_provider_environment',return_value=dict(__import__('os').environ)), patch.object(service.subprocess,'run',side_effect=run):
            result=service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result,str(self.workflow.timings))
        self.assertTrue(result.ok)
        self.assertEqual(['agent','proof','proof'],calls)
        self.assertTrue(result.timings[-1]['formatted_disposable_proof_passed'])
        self.assertTrue(result.timings[-1]['presentation_repairs'])
        self.assertIn('return 1',self.owner.read_text(encoding='utf-8'))

    def test_incomplete_turn_cannot_be_a_success(self) -> None:
        messages = []
        self.workflow.status_callback = messages.append
        with patch.object(service, "resolve_provider_executable", return_value=str(self.executable)), \
             patch.object(service.subprocess, "run", return_value=SimpleNamespace(
                 returncode=0, stdout='{"type":"turn.failed"}', stderr="")), \
             patch.object(service, "preview_project_edit_agent_response") as preview:
            self.assertIsNone(service.try_codex_cloud_preview(self.workflow))
        preview.assert_not_called()
        self.assertEqual(len(self.workflow.timings), 1)
        self.assertEqual(self.workflow.timings[0]["failure_reason"], "process_or_turn_incomplete")
        self.assertTrue(any("process_or_turn_incomplete" in message for message in messages))

    def test_later_failed_event_overrides_completed_event(self) -> None:
        self.assertFalse(service._turn_completed(
            '{"type":"turn.completed","usage":{}}\n'
            '{"type":"turn.failed","error":{"message":"failed"}}'
        ))

    def test_extra_staged_file_is_rejected_before_preview(self) -> None:
        def extra_file(command, **_kwargs):
            staged_root = Path(command[command.index("-C") + 1])
            (staged_root / "unapproved.py").write_text("x = 1\n", encoding="utf-8")
            return SimpleNamespace(
                returncode=0,
                stdout='{"type":"turn.completed","usage":{"input_tokens":80}}',
                stderr="",
            )

        with patch.object(service, "resolve_provider_executable", return_value=str(self.executable)), \
             patch.object(service.subprocess, "run", side_effect=extra_file), \
             patch.object(service, "preview_project_edit_agent_response") as preview:
            self.assertIsNone(service.try_codex_cloud_preview(self.workflow))
        preview.assert_not_called()
        self.assertFalse((self.root / "unapproved.py").exists())

    def test_two_dcc_files_are_previewed_together(self) -> None:
        maya = self.root / "maya_tools" / "rig.py"
        maya.parent.mkdir(parents=True)
        maya.write_text("def joint_count() -> int:\n    return 1\n", encoding="utf-8")
        self.workflow.manifest.append({"path": "maya_tools/rig.py", "is_test": False})
        self.workflow.user_prompt = (
            "Update blender_tools/mesh.py count and maya_tools/rig.py joint_count to return 2"
        )

        def edit_both(command, **_kwargs):
            staged_root = Path(command[command.index("-C") + 1])
            (staged_root / "blender_tools" / "mesh.py").write_text(
                "def count() -> int:\n    return 2\n", encoding="utf-8"
            )
            (staged_root / "maya_tools" / "rig.py").write_text(
                "def joint_count() -> int:\n    return 2\n", encoding="utf-8"
            )
            return SimpleNamespace(
                returncode=0,
                stdout='{"type":"turn.completed","usage":{"input_tokens":80}}',
                stderr="",
            )

        with patch.object(service, "resolve_provider_executable", return_value=str(self.executable)), \
             patch.object(service.subprocess, "run", side_effect=edit_both):
            result = service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result)
        self.assertTrue(result.preview.ok)
        self.assertEqual(len(json.loads(result.candidate)["changes"]), 2)
        self.assertIn("return 1", maya.read_text(encoding="utf-8"))

    def test_real_subprocess_event_and_staged_diff(self) -> None:
        stub = self.root / "codex_stub.py"
        stub.write_text(
            "import json, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "root = pathlib.Path(args[args.index('-C') + 1])\n"
            "(root / 'blender_tools' / 'mesh.py').write_text("
            "'def count() -> int:\\n    return 2\\n', encoding='utf-8')\n"
            "print(json.dumps({'type': 'turn.completed', "
            "'usage': {'input_tokens': 80}}))\n",
            encoding="utf-8",
        )
        with patch.object(service, "resolve_provider_executable", return_value=str(stub)), \
             patch.object(service, "_build_cmd", side_effect=lambda executable, args: [
                 sys.executable, executable, *args
             ]):
            result = service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result)
        self.assertTrue(result.preview.ok)
        self.assertIn("return 2", result.candidate)
        self.assertEqual(self.owner.read_text(encoding="utf-8"), "def count():\n    return 1\n")

    def test_disposable_proof_is_run_and_excluded_from_patch(self) -> None:
        original_run = service.subprocess.run
        def run(command, **kwargs):
            if command[0] == sys.executable:
                return original_run(command, **kwargs)
            result = self._fake_run(command, **kwargs)
            folder = Path(kwargs['cwd']) / '_tc_validation'
            folder.mkdir()
            (folder / 'test_count.py').write_text(
                'import unittest\nfrom blender_tools.mesh import count\n'
                'class Proof(unittest.TestCase):\n'
                '    def test_count(self): self.assertEqual(count(), 2)\n', encoding='utf-8')
            return result
        with patch.object(service, '_provider_environment', return_value={'CODEX_HOME': 'C:/codex-profile'}), \
             patch.object(service, 'resolve_provider_executable', return_value=str(self.executable)), \
             patch.object(service.subprocess, 'run', side_effect=run):
            result = service.try_codex_cloud_preview(self.workflow)
        self.assertTrue(result.ok)
        self.assertTrue(result.timings[-1]['disposable_proof_passed'])
        self.assertNotIn('_tc_validation', result.candidate)
        receipt = result.preview.validation[-1]['test_run']
        self.assertEqual(receipt['passed'], 1)
        self.assertTrue(receipt.verifies(result.preview.changes))

    def test_printed_unittest_summary_is_not_a_proof(self) -> None:
        def run(command, **kwargs):
            if command[0] == sys.executable:
                return SimpleNamespace(returncode=0, stdout='', stderr='Ran 2 tests in 0.01s\nOK')
            result = self._fake_run(command, **kwargs)
            folder = Path(kwargs['cwd']) / '_tc_validation'
            folder.mkdir()
            (folder / 'test_count.py').write_text('import unittest\n', encoding='utf-8')
            return result
        with patch.object(service, '_provider_environment', return_value={'CODEX_HOME': 'C:/codex-profile'}), \
             patch.object(service, 'resolve_provider_executable', return_value=str(self.executable)), \
             patch.object(service.subprocess, 'run', side_effect=run):
            self.assertIsNone(service.try_codex_cloud_preview(self.workflow))
        self.assertEqual(self.workflow.timings[-1]['failure_reason'], 'disposable_proof_failed')

    def test_non_codex_route_never_launches_agent(self) -> None:
        self.workflow.resolved_route.transport = "api_key"
        with patch.object(service, "resolve_provider_executable") as resolver:
            self.assertIsNone(service.try_codex_cloud_preview(self.workflow))
        resolver.assert_not_called()

    def test_missing_type_hint_is_repaired_without_a_second_model_call(self) -> None:
        self.workflow.user_prompt='Change count to return 2 and add complete type hints.'
        def run(command, **kwargs):
            result=self._fake_run(command,**kwargs)
            (Path(kwargs['cwd'])/'blender_tools'/'mesh.py').write_text('def count():\n    return 2\n',encoding='utf-8')
            return result
        with patch.object(service,'_provider_environment',return_value={'CODEX_HOME':'C:/codex-profile'}), \
             patch.object(service,'resolve_provider_executable',return_value=str(self.executable)), \
             patch.object(service.subprocess,'run',side_effect=run) as calls:
            result=service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result)
        self.assertTrue(result.ok)
        self.assertEqual(calls.call_count,1)
        self.assertIn('return 2',result.candidate)
        self.assertTrue(result.timings[-1].get('contract_surface_repairs'))


if __name__ == "__main__":
    unittest.main()
