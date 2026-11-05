"""An explicit no-bool integer contract survives Python's bool/int inheritance."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_02 import _enforce_explicit_bool_rejection_for_int_guards


class ExplicitBoolIntGuardTests(unittest.TestCase):
    def test_bool_is_rejected_before_integer_branch(self) -> None:
        source = (
            "def frames(start, end=None):\n"
            "    if not isinstance(start, int) or end is not None and not isinstance(end, int):\n"
            "        raise TypeError('integer only')\n"
            "    return start if end is None else end\n"
        )
        normalized = _enforce_explicit_bool_rejection_for_int_guards(source)
        self.assertEqual(_enforce_explicit_bool_rejection_for_int_guards(normalized), normalized)
        namespace: dict = {}
        exec(normalized, namespace)
        self.assertEqual(namespace["frames"](2), 2)
        for arguments in ((True,), (2, False)):
            with self.assertRaises(TypeError):
                namespace["frames"](*arguments)

    def test_existing_bool_guard_is_left_unchanged(self) -> None:
        source = (
            "def frames(start):\n"
            "    if isinstance(start, bool) or not isinstance(start, int):\n"
            "        raise TypeError('integer only')\n"
            "    return start\n"
        )
        self.assertEqual(_enforce_explicit_bool_rejection_for_int_guards(source), source)


if __name__ == "__main__":
    unittest.main()
