from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest import mock

from maya_tools.Rigging.rig_publish_validation import (
    validate_fbx_artifact,
    validate_rig_publish_source,
)
from unreal_tools.texture_import_adapter import import_textures_verified


class _FakeImportTask:
    def __init__(self) -> None:
        self.values = {}

    def set_editor_property(self, name, value) -> None:
        self.values[name] = value

    def get_editor_property(self, name):
        return self.values.get(name)


class _FakeTexture:
    pass


class PipelinePublishAdapterTests(unittest.TestCase):
    def test_unreal_texture_import_returns_registry_proof(self) -> None:
        imported = {}

        class AssetTools:
            @staticmethod
            def import_asset_tasks(tasks) -> None:
                for task in tasks:
                    stem = Path(task.values["filename"]).stem
                    path = f"{task.values['destination_path']}/{stem}"
                    task.values["imported_object_paths"] = [path]
                    imported[path] = _FakeTexture()

        editor = SimpleNamespace(
            does_asset_exist=lambda path: path in imported,
            load_asset=lambda path: imported.get(path),
        )
        unreal = SimpleNamespace(
            AssetImportTask=_FakeImportTask,
            AssetToolsHelpers=SimpleNamespace(get_asset_tools=lambda: AssetTools()),
            EditorAssetLibrary=editor,
            Texture=_FakeTexture,
        )
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory, "Hero_BaseColor.png")
            second = Path(directory, "Hero_Normal.png")
            first.write_bytes(b"png")
            second.write_bytes(b"png")
            with mock.patch.dict(sys.modules, {"unreal": unreal}):
                result = import_textures_verified(
                    [str(first), str(second)], "/Game/Materials/Hero"
                )
        self.assertTrue(result["ok"])
        self.assertEqual(result["asset_count"], 2)
        self.assertEqual(result["destination_path"], "/Game/Materials/Hero")

    def test_maya_rig_publish_source_validates_live_selection(self) -> None:
        node_types = {
            "|Hero": "transform",
            "|Hero|root_jnt": "joint",
            "|Hero|body_geo": "transform",
            "|Hero|body_geo|bodyShape": "mesh",
            "skinCluster1": "skinCluster",
        }
        cmds = SimpleNamespace(
            ls=lambda **kwargs: ["|Hero"],
            listRelatives=lambda *args, **kwargs: [
                "|Hero|root_jnt",
                "|Hero|body_geo",
                "|Hero|body_geo|bodyShape",
            ],
            nodeType=lambda node: node_types[node],
            getAttr=lambda plug: False,
            listHistory=lambda *args, **kwargs: ["skinCluster1"],
            file=lambda **kwargs: "C:/Project/Hero.ma",
        )
        maya_module = SimpleNamespace(cmds=cmds)
        with mock.patch.dict(sys.modules, {"maya": maya_module, "maya.cmds": cmds}):
            result = validate_rig_publish_source()
        self.assertTrue(result["ok"])
        self.assertEqual(result["publish_source_report"]["joint_count"], 1)
        self.assertEqual(result["publish_source_report"]["mesh_count"], 1)

    def test_fbx_artifact_validation_checks_header_and_size(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "Hero.fbx")
            path.write_bytes(b"Kaydara FBX Binary  \x00" + b"0" * 64)
            result = validate_fbx_artifact(str(path))
        self.assertTrue(result["ok"])
        self.assertGreater(result["publish_artifact_report"]["size_bytes"], 32)


if __name__ == "__main__":
    unittest.main()
