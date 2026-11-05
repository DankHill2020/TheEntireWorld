"""Keep mutating Unreal calls from being repeated after operation errors."""

import unittest

from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge


class UnrealDynamicFallbackTest(unittest.TestCase):
    def test_operation_error_does_not_look_like_missing_helper(self):
        response = {
            "error": "FBX import saved the asset but validation failed",
            "raw": "unreal_dynamic_exec.run_python(import_fbx_verified(...))",
            "python_runner": {"error": "FBX import saved the asset but validation failed"},
        }
        self.assertFalse(UnrealBridge._looks_like_missing_dynamic_exec(response))

    def test_missing_helper_uses_compatibility_fallback(self):
        self.assertTrue(UnrealBridge._looks_like_missing_dynamic_exec(
            {"error": "ModuleNotFoundError: No module named 'unreal_dynamic_exec'"}
        ))
        self.assertTrue(UnrealBridge._looks_like_missing_dynamic_exec(
            {"error": "ModuleNotFoundError: No module named 'tech_connector'"}
        ))


if __name__ == "__main__":
    unittest.main()
