"""The public DCC script path uses a connected host bridge."""

import unittest
from types import SimpleNamespace

from tech_connector.api import DccHostAPINamespace
from tech_connector.services.official_api_reference_service import reference_execution_hint
from tech_connector.game_engine.integration.dcc_operation_service import (
    build_dcc_operation_params,
    dcc_prompt_to_operation,
    maya_operation_code,
)


class _Entitlement:
    def to_dict(self):
        return {"license": "test"}


class _MayaBridge:
    def __init__(self, response=(True, '["|group|mesh"]')):
        self.response = response
        self.calls = []

    def execute(self, source, timeout=0):
        self.calls.append((source, timeout))
        return self.response


class _UnrealBridge:
    def execute_python(self, source, timeout=0, reset_globals=False):
        assert source == "print('hello')" and reset_globals
        return {"ok": True, "python_stdout": "hello"}


class DccHostPythonAPITests(unittest.TestCase):
    def _namespace(self, host="maya", bridge=None):
        router = SimpleNamespace(
            unreal=bridge if host == "unreal" else None,
            _host_bridge_for_operation=lambda selected: bridge,
        )
        api = SimpleNamespace(
            _require_unlocked=lambda: _Entitlement(),
            command_router=router,
            _tag=lambda entitlement, operation: {"operation": operation},
            project_root="",
        )
        return DccHostAPINamespace(api, host)

    def test_maya_script_stays_in_bridge_and_returns_output(self):
        bridge = _MayaBridge()
        result = self._namespace(bridge=bridge).execute_python(
            "import maya.api.OpenMaya as om", timeout=7
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.result["output"], '["|group|mesh"]')
        self.assertEqual(bridge.calls, [("import maya.api.OpenMaya as om", 7)])
        self.assertEqual(result.provenance["operation"], "dcc.execute_python:maya")

    def test_bridge_failure_is_reported(self):
        result = self._namespace(bridge=_MayaBridge((False, "Maya error"))).execute_python(
            "raise RuntimeError()"
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Maya error")

    def test_public_transaction_reuses_facade_and_preserves_failed_receipt(self):
        from unittest.mock import patch

        bridge = _MayaBridge()
        steps = [{"action": "get", "path": "maya.cmds", "member": "ls"}]
        with patch("tech_connector.services.host_mcp_facade_service.HostMcpFacade") as factory:
            facade = factory.return_value
            facade.select_session.return_value = {"ok": True}
            facade.run_native_transaction.return_value = {
                "ok": False, "error": "Postcondition failed", "failed_step": {"step": 3},
                "recovery": {"status": "restored"},
            }
            result = self._namespace(bridge=bridge).run_native_transaction(
                steps, approved=True, session_port=7001, timeout=9,
            )
        factory.assert_called_once_with("maya", bridge=bridge)
        facade.select_session.assert_called_once_with(7001)
        facade.run_native_transaction.assert_called_once_with(steps, approved=True, timeout=9)
        self.assertFalse(result.ok)
        self.assertEqual(result.result["recovery"]["status"], "restored")
        self.assertEqual(result.result["failed_step"]["step"], 3)

    def test_missing_bridge_and_invalid_source(self):
        namespace = self._namespace()
        self.assertIn("No connected maya bridge", namespace.execute_python("print(1)").error)
        self.assertIn("non-empty", namespace.execute_python(" ").error)

    def test_non_python_host_is_rejected(self):
        result = self._namespace(host="unity", bridge=_MayaBridge()).execute_python("print(1)")
        self.assertFalse(result.ok)
        self.assertIn("not configured", result.error)

    def test_unreal_script_uses_its_python_bridge(self):
        result = self._namespace(host="unreal", bridge=_UnrealBridge()).execute_python(
            "print('hello')"
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.result["output"]["python_stdout"], "hello")

    def test_maya_planner_keeps_fenced_openmaya_script_together(self):
        prompt = "Run in Maya:\n```python\nimport maya.api.OpenMaya as om\nprint(om.MGlobal.getActiveSelectionList())\n```"
        operation = dcc_prompt_to_operation(
            "maya", prompt,
            problem_formulation={"action_mode": "execute", "deliverables": []},
        )
        self.assertEqual(operation, "script.run")
        params = build_dcc_operation_params("maya", operation, prompt)
        self.assertTrue(params["code"].startswith("import maya.api.OpenMaya"))
        self.assertIn("getActiveSelectionList", maya_operation_code(operation, params))

    def test_maya_planner_resolves_nested_openmaya_member(self):
        prompt = "Call maya.api.OpenMaya.MGlobal.getActiveSelectionList in Maya"
        self.assertEqual(
            dcc_prompt_to_operation(
                "maya", prompt,
                problem_formulation={"action_mode": "execute", "deliverables": []},
            ), "api.call",
        )
        params = build_dcc_operation_params("maya", "api.call", prompt)
        self.assertEqual(params["function"], "maya.api.OpenMaya.MGlobal.getActiveSelectionList")

    def test_maya_scene_query_does_not_parse_plural_types_as_type_s(self):
        params = build_dcc_operation_params(
            "maya",
            "scene.ls",
            "List the currently selected objects in Maya and report their exact node types.",
        )
        self.assertEqual(params["selection"], True)
        self.assertNotIn("type", params)

    def test_maya_scene_query_preserves_explicit_type_filter(self):
        params = build_dcc_operation_params(
            "maya",
            "scene.ls",
            "List the selected Maya nodes with type=joint.",
        )
        self.assertEqual(params["type"], "joint")

    def test_reference_hints_distinguish_python_and_other_hosts(self):
        maya = reference_execution_hint("maya", "maya.api.OpenMaya.MGlobal")
        self.assertEqual(maya["kind"], "python_bridge_route")
        self.assertIn("api.dcc.maya.execute_python", maya["script"])
        unreal = reference_execution_hint("unreal", "unreal.EditorAssetLibrary")
        self.assertIn("api.dcc.unreal.call", unreal["call"])
        self.assertIn("api.dcc.unreal.execute_python", unreal["script"])
        unity = reference_execution_hint("unity", "UnityEngine.GameObject")
        self.assertEqual(unity["kind"], "documentation_only")
        self.assertFalse(unity["call"])
        gimp = reference_execution_hint("gimp", "Gimp")
        self.assertEqual(gimp["kind"], "python_script_bridge_route")
        self.assertFalse(gimp["call"])
        self.assertIn('api.dcc.host("gimp").execute_python', gimp["script"])


if __name__ == "__main__":
    unittest.main()
