"""Check Garden's native camera convention without changing linked DCC views."""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF, QSizeF, Qt
from PySide6.QtQuick import QQuickItem
from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
from tech_connector.ui.dcc_viewer.gpu_viewport import ThreeDGpuViewport
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import MayaViewportCamera
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_03 import ThreeDMeshPainterViewportMixin03
from tech_connector.ui.dcc_viewer.mesh_painter.widget import ThreeDMeshPainterViewport


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_loading_level_and_then_dcc_document_resets_camera_convention(app, tmp_path):
    viewer = ThreeDMeshPainterViewport()
    try:
        level = FederatedSceneDocument(name="Overlook")
        level.metadata["runtime_world"] = {"entities": [
            {"name": "Sign", "transform": {"position": [2, 0, 0]}, "render": {"mesh": "builtin:cube"}},
            {"name": "Camera", "transform": {"position": [0, 3, -9]},
             "camera": {"active": True, "look_at": [0, 0, 0], "field_of_view": 60}},
        ]}
        source = tmp_path / "Overlook.tcscene"
        save_federated_scene(source, level)
        loaded, message = viewer.load_federated_scene_file(str(source), interactive=False)
        assert loaded, message
        camera = viewer.viewport_camera
        assert camera.project_world_to_screen((2, 0, 0), 800, 600)[0] > 400
        handle = viewer.transform_gizmo_screen_handles(viewer.mesh.scene_proxy_objects[0])["X"]
        assert handle["end"].x() > handle["start"].x()

        dcc = FederatedSceneDocument(name="Model")
        dcc.viewport["camera"] = {"eye": list(camera.eye), "target": list(camera.target), "up": list(camera.up)}
        dcc.metadata["runtime_world"] = {"entities": [], "physics_joints": []}
        asset = tmp_path / "Model.tcscene"
        save_federated_scene(asset, dcc)
        loaded, message = viewer.load_federated_scene_file(str(asset), interactive=False)
        assert loaded, message
        assert viewer.viewport_camera.project_world_to_screen((2, 0, 0), 800, 600)[0] < 400
    finally:
        viewer.close()


def test_gpu_letterboxed_scene_and_hit_test_switch_together(app):
    viewport = ThreeDGpuViewport()
    try:
        viewport.resize(800, 600)
        assert viewport.ready, [error.toString() for error in viewport.errors()]
        root = viewport.rootObject()
        root.setSize(QSizeF(viewport.size()))
        scene = root.findChild(QQuickItem, "sceneView")
        camera = MayaViewportCamera(eye=(0, 0, -6), up=(0, 1, 0), fov_degrees=60, aspect_ratio=16/9)
        owner = SimpleNamespace(gpu_viewport=viewport, gpu_viewport_enabled=True, viewport_camera=camera)
        viewport._scene_mesh = SimpleNamespace(
            vertices=[SimpleNamespace(x=x, y=y, z=0) for x, y in ((1, 0), (3, 0), (2, 2))],
            faces=[(0, 1, 2)],
            scene_proxy_objects=[{"entity_id": "sign", "visible": True, "center": (2, 0.65, 0),
                                  "mesh_data": {"face_start": 0, "face_count": 1}}],
        )
        viewport.set_editor_selection("sign")
        viewport.set_editor_mode("translate")
        for garden in (False, True, False):
            camera.left_handed = garden
            ThreeDMeshPainterViewportMixin03.sync_gpu_camera(owner)
            assert scene.mapToScene(QPointF(0, 0)) == QPointF(800 if garden else 0, 75)
            point = (2, 0.65, 0)
            x, y, depth = camera.project_world_to_screen(point, 800, 450)
            assert viewport._project_point(point) == pytest.approx((x, y + 75, depth))
            assert viewport.actor_at(QPointF(x, y + 75)) == "sign"
            assert not viewport.actor_at(QPointF(800 - x, y + 75))
            center, handles = viewport._selected_gizmo_geometry()
            assert (handles["x"].x() > center.x()) == garden
        camera.left_handed = True
        ThreeDMeshPainterViewportMixin03.sync_gpu_camera(owner)
        viewport._fly(Qt.Key_D)
        assert viewport._camera_eye[0] > 0
        assert viewport._last_camera_state[3] == camera.aspect_ratio
    finally:
        viewport.close()


def test_oblique_camera_reverses_only_the_horizontal_axis():
    camera = MayaViewportCamera(eye=(8, 4, -6), up=(0, 1, 0))
    point = (2, 2, 1)
    dcc = camera.project_world_to_screen(point, 900, 500)
    camera.left_handed = True
    x, y, depth = camera.project_world_to_screen(point, 900, 500)
    assert x > 450 and x == pytest.approx(900 - dcc[0])
    assert (y, depth) == pytest.approx(dcc[1:])
    camera.track(10, 0, 900, 500)
    assert camera.project_world_to_screen(point, 900, 500)[0] > x

def test_grid_hints_roundtrip_and_only_draw_for_tagged_boxes(app, tmp_path):
    from tech_connector.game_engine.authoring.presentation_profile_service import create_presentation_profile

    level = FederatedSceneDocument(name="Workshop")
    level.metadata["runtime_world"] = {"template_contract": {}, "entities": [
        {"name": "Shelf", "transform": {"position": [0, 0, 0], "scale": [6, 3, 1]},
         "render": {"mesh": "builtin:cube", "surface_role": "metric_grid", "base_color": [0.1, 0.2, 0.3]}},
        {"name": "Plain", "transform": {"position": [7, 0, 0]}, "render": {"mesh": "builtin:cube"}},
        {"name": "Ball", "transform": {"position": [-7, 0, 0]},
         "render": {"mesh": "builtin:sphere", "surface_role": "metric_grid"}},
        {"name": "Camera", "transform": {"position": [0, 0, -7]},
         "camera": {"active": True, "look_at": [0, 0, 0], "field_of_view": 60}},
    ]}
    source = tmp_path / "Workshop.tcscene"
    save_federated_scene(source, level)
    viewer = ThreeDMeshPainterViewport()
    try:
        viewer.gpu_viewport_enabled = False
        viewer.viewport_shading_mode = "Shaded"
        viewer.canvas.setFixedSize(800, 600)
        loaded, message = viewer.load_federated_scene_file(str(source), interactive=False)
        assert loaded, message
        for doc in (viewer.build_federated_scene_document(), viewer.build_play_in_editor_document()):
            assert doc.metadata["runtime_world"]["entities"][0]["render"]["surface_role"] == "metric_grid"
        saved = tmp_path / "WorkshopCopy.tcscene"
        save_federated_scene(saved, viewer.build_federated_scene_document())
        loaded, message = viewer.load_federated_scene_file(str(saved), interactive=False)
        assert loaded, message
        props = viewer.mesh.scene_proxy_objects
        assert [p.get("name") for p in props if p.get("surface_role") == "metric_grid"] == ["Shelf"]
        viewer.viewport_mode = "Selection"
        image = viewer.canvas.grab().toImage()
        # A frontal wall has the zero major mark at the center and a minor mark
        # one world unit over. The unmarked surface retains its shaded color.
        sample = lambda x: image.pixelColor(x, 320).lightness()
        assert sample(400) > sample(480) > sample(440)
        viewer.game_experience_profile = SimpleNamespace(
            presentation=create_presentation_profile("retro", "pixel_8bit")
        )
        assert not viewer.canvas.grab().isNull()
    finally:
        viewer.close()


def test_grid_marks_follow_the_surface_and_stop_at_the_near_plane():
    from tech_connector.ui.dcc_viewer.mesh_painter.geometry import _metric_grid_lines

    triangle = [(-2, 0, -1), (2, 0, -1), (0, 1, 4)]
    minor, major = _metric_grid_lines(triangle, (0, 5, -1), lambda p: (p[0], p[2], p[2]), 0.25)
    assert minor and len(major) == 1
    assert major[0].x1() == major[0].x2() == 0
    assert major[0].y1() == pytest.approx(0.25)
    assert major[0].y2() == pytest.approx(4)
    assert all(min(line.y1(), line.y2()) >= 0.25 for line in minor)
