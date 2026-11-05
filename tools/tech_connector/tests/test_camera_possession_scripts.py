"""Headless host-script checks for stable DCC camera possession."""

import sys
import types
import unittest
from unittest.mock import patch

from tech_connector.ui.dcc_viewer.camera_adapter_code_service import build_camera_possession_code


PAYLOAD = {
    "eye": [2.0, 3.0, 4.0],
    "target": [0.0, 0.0, 0.0],
    "up_target": [0.0, 1.0, 0.0],
    "fov_degrees": 45.0,
    "aspect_ratio": 16.0 / 9.0,
}


class CameraPossessionScriptTests(unittest.TestCase):
    def test_maya_creates_once_and_drives_model_panels(self):
        created = []
        panels = []
        cameras = []
        cmds = types.ModuleType("maya.cmds")
        cmds.ls = lambda *args, **kwargs: [node + "Shape" for node in cameras]
        cmds.listRelatives = lambda node, **kwargs: (
            [node.removesuffix("Shape")] if kwargs.get("parent") else
            [node + "Shape"] if node in cameras else []
        )

        def camera(*, name):
            created.append(name)
            transform = "|" + name + ("1" if cameras else "")
            cameras.append(transform)
            return transform, transform + "Shape"

        cmds.camera = camera
        cmds.xform = lambda *args, **kwargs: None
        cmds.getAttr = lambda *args, **kwargs: 1.0
        cmds.setAttr = lambda *args, **kwargs: None
        cmds.getPanel = lambda **kwargs: ["modelPanel1"]
        cmds.modelPanel = lambda panel, **kwargs: panels.append((panel, kwargs["camera"]))
        maya = types.ModuleType("maya")
        maya.cmds = cmds
        source = build_camera_possession_code("maya", PAYLOAD)
        with patch.dict(sys.modules, {"maya": maya, "maya.cmds": cmds}):
            exec(source, {})
            exec(source, {})
        self.assertEqual(created, ["TechConnector_Camera"])
        self.assertEqual(panels, [("modelPanel1", cameras[0])] * 2)

    def test_maya_reuses_a_preexisting_suffixed_camera(self):
        cameras = ["|TechConnector_Camera1"]
        cmds = types.ModuleType("maya.cmds")
        cmds.ls = lambda *args, **kwargs: [node + "Shape" for node in cameras]
        cmds.listRelatives = lambda node, **kwargs: (
            [node.removesuffix("Shape")] if kwargs.get("parent") else [node + "Shape"]
        )
        cmds.camera = lambda **kwargs: self.fail("camera should not be created")
        cmds.xform = lambda *args, **kwargs: None
        cmds.getAttr = lambda *args, **kwargs: 1.0
        cmds.setAttr = lambda *args, **kwargs: None
        cmds.getPanel = lambda **kwargs: []
        maya = types.ModuleType("maya")
        maya.cmds = cmds
        with patch.dict(sys.modules, {"maya": maya, "maya.cmds": cmds}):
            exec(build_camera_possession_code("maya", PAYLOAD), {})

    def test_blender_script_uses_scene_and_all_screens(self):
        source = build_camera_possession_code("blender", PAYLOAD)
        compile(source, "<blender camera drive>", "exec")
        self.assertIn("scene.collection.objects.link(obj)", source)
        self.assertIn("for screen in bpy.data.screens:", source)
        self.assertNotIn("bpy.context.screen.areas", source)

    def test_blender_reuses_camera_and_switches_open_views_without_active_screen(self):
        class Vector:
            def __init__(self, values):
                self.values = tuple(values)

            def __sub__(self, other):
                return self

            def to_track_quat(self, *args):
                return types.SimpleNamespace(to_euler=lambda: (0.0, 0.0, 0.0))

        camera_objects = {}
        scene_objects = {}

        def link(obj):
            scene_objects[obj.name] = obj

        scene = types.SimpleNamespace(
            collection=types.SimpleNamespace(objects=types.SimpleNamespace(link=link)),
            objects=scene_objects,
            render=types.SimpleNamespace(resolution_x=1920, resolution_y=1080),
            camera=None,
        )
        view = types.SimpleNamespace(camera=None, region_3d=types.SimpleNamespace(view_perspective="PERSP"))
        area = types.SimpleNamespace(type="VIEW_3D", spaces=types.SimpleNamespace(active=view))
        screen = types.SimpleNamespace(areas=[area])
        created = []

        def create_object(name, camera):
            created.append(name)
            obj = types.SimpleNamespace(name=name, type="CAMERA", data=camera)
            camera_objects[name] = obj
            return obj

        bpy = types.ModuleType("bpy")
        bpy.context = types.SimpleNamespace(scene=scene, window_manager=None, screen=None)
        bpy.data = types.SimpleNamespace(
            scenes=[scene], screens=[screen],
            cameras=types.SimpleNamespace(new=lambda name: types.SimpleNamespace()),
            objects=types.SimpleNamespace(get=camera_objects.get, new=create_object),
        )
        mathutils = types.ModuleType("mathutils")
        mathutils.Vector = Vector
        source = build_camera_possession_code("blender", PAYLOAD)
        with patch.dict(sys.modules, {"bpy": bpy, "mathutils": mathutils}):
            exec(source, {})
            exec(source, {})
        self.assertEqual(created, ["TechConnector_Camera"])
        self.assertIs(scene.camera, camera_objects["TechConnector_Camera"])
        self.assertIs(view.camera, scene.camera)
        self.assertEqual(view.region_3d.view_perspective, "CAMERA")


if __name__ == "__main__":
    unittest.main()
