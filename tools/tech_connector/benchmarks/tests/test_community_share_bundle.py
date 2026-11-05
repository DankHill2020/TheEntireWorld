"""Headless tests for the portable, non-executing Community bundle."""

import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from tech_connector.community_share_bundle import (
    export_workflow_bundle,
    import_workflow_bundle,
    inspect_workflow_bundle,
    review_workflow,
)


class CommunityShareBundleTests(unittest.TestCase):
    def test_export_inspect_import(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "sample.workflow.json"
            source.write_text('{"nodes": []}', encoding="utf-8")
            (root / "sample.py").write_text("print('manual only')\n", encoding="utf-8")
            bundle = root / "sample.tcshare"
            export_workflow_bundle(source, bundle)
            self.assertEqual(inspect_workflow_bundle(bundle)["name"], "sample")
            destination = root / "received"
            destination.mkdir()
            import_workflow_bundle(bundle, destination)
            self.assertEqual((destination / source.name).read_bytes(), source.read_bytes())
            self.assertEqual((destination / "sample.py").read_text(), "print('manual only')\n")
            with self.assertRaises(FileExistsError):
                import_workflow_bundle(bundle, destination)

    def test_secret_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "secret.workflow.json"
            source.write_text('{}', encoding="utf-8")
            (root / "secret.py").write_text("api_key='sk-testlongsecret0123456789'\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "credential"):
                review_workflow(source)

    def test_oversized_manifest_rejected_before_decompression(self):
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder) / "large.tcshare"
            with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", " " * 70000)
                archive.writestr("sample.workflow.json", "{}")
                archive.writestr("sample.py", "pass")
            with self.assertRaisesRegex(ValueError, "manifest is too large"):
                inspect_workflow_bundle(bundle)

    def test_archive_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder) / "traversal.tcshare"
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr("manifest.json", json.dumps({"schema_version": 1, "kind": "tech_connector.workflow", "execution": "manual_import_only", "name": "sample", "files": []}))
                archive.writestr("../sample.py", "pass")
                archive.writestr("sample.workflow.json", "{}")
            with self.assertRaisesRegex(ValueError, "unexpected paths"):
                inspect_workflow_bundle(bundle)


if __name__ == "__main__":
    unittest.main()
