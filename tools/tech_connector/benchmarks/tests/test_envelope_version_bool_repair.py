"""A proved envelope-version defect is repaired without changing other guards."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from tech_connector.services.project_edit_workflow_part_05 import (
    _repair_explicit_bool_rejections,
)


SOURCE = '''def encode_envelope(envelope):
    if not isinstance(envelope.version, int) or envelope.version < 1:
        raise ValueError("invalid version")
    if not isinstance(envelope.kind, str):
        raise TypeError("invalid kind")
    return envelope.version


def unrelated(value):
    return isinstance(value, int)
'''


class EnvelopeVersionBoolRepairTests(unittest.TestCase):
    def test_rejects_bool_and_preserves_other_integer_checks(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "codec.py")
            diagnostic = (
                f"{path}:encode_envelope: approved integer version excludes bool; "
                "isinstance(value, int) alone accepts True and False."
            )
            files, repairs = _repair_explicit_bool_rejections(
                [(path, SOURCE, SOURCE)], [diagnostic]
            )
            self.assertEqual(len(repairs), 1)
            namespace: dict[str, object] = {}
            exec(compile(files[0][2], path, "exec"), namespace)
            make = lambda version: type("Envelope", (), {"version": version, "kind": "ok"})()
            with self.assertRaises(ValueError):
                namespace["encode_envelope"](make(True))
            self.assertEqual(namespace["encode_envelope"](make(2)), 2)
            self.assertEqual(namespace["encode_envelope"](make(type("MyInt", (int,), {})(3))), 3)
            self.assertTrue(namespace["unrelated"](True))

    def test_unrelated_diagnostic_does_not_rewrite_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "codec.py")
            other = str(Path(folder) / "other.py")
            files, repairs = _repair_explicit_bool_rejections(
                [(path, SOURCE, SOURCE)],
                [f"{other}:encode_envelope: approved integer version excludes bool; "
                 "isinstance(value, int) alone accepts True and False."],
            )
            self.assertEqual(files[0][2], SOURCE)
            self.assertEqual(repairs, [])


if __name__ == "__main__":
    unittest.main()
