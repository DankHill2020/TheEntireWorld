"""Regression checks for semantic, transform-only viewport updates."""

from __future__ import annotations

import types
import unittest

from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_05 import (
    ThreeDMeshPainterViewportMixin05,
)


class TransformOnlyGpuInvalidationTests(unittest.TestCase):
    def test_editor_transform_updates_only_selected_proxy_range(self):
        proxy = {
            "provider_id": "tech_connector",
            "native_id": "actor-1",
            "center": (0.0, 0.0, 0.0),
            "local_transform": {"translation": [0.0, 0.0, 0.0]},
        }
        calls: list[tuple] = []
        gpu = types.SimpleNamespace(
            update_proxy_positions=lambda mesh, changed: calls.append(("proxy", mesh, changed)) or True,
        )
        viewer = types.SimpleNamespace(
            _selected_scene_proxy=proxy,
            mesh=types.SimpleNamespace(scene_scale=1.0),
            gpu_viewport=gpu,
            gpu_viewport_enabled=True,
            push_viewer_undo_state=lambda _label: None,
            display_local_to_shared_local=lambda value: value,
            _offset_proxy_preview=lambda changed, delta: calls.append(("preview", changed, delta)),
            commit_selected_proxy_translation=lambda: (True, "done"),
            update_instance_details_panel=lambda: None,
            sync_gpu_editor_state=lambda: calls.append(("editor",)),
            sync_gpu_viewport=lambda **kwargs: calls.append(("scene", kwargs)),
        )

        ThreeDMeshPainterViewportMixin05.apply_gpu_editor_transform(
            viewer, "translate", (1.0, 2.0, 3.0)
        )

        self.assertTrue(any(call[0] == "proxy" for call in calls))
        self.assertFalse(any(call[0] == "scene" for call in calls))
        self.assertEqual(proxy["_pending_shared_delta"], (1.0, 2.0, 3.0))


if __name__ == "__main__":
    unittest.main()
