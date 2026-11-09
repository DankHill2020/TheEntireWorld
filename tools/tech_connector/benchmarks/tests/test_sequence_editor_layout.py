"""Sequence Editor behavior at desktop and long-timeline sizes."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow
from tech_connector.ui.game_engine.sequence_editor import SequenceEditorWidget


class SequenceEditorLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_sequence_dock_does_not_widen_garden(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                self.app.processEvents()
                window.sequence_dock.show()
                window.sequence_dock.raise_()
                self.app.processEvents()
                self.assertEqual(window.width(), 1400)
                self.assertGreater(window.viewport.width(), 700)
                self.assertGreater(window.viewport.height(), 400)
            finally:
                window.close()

    def test_long_timeline_scrolls_and_keeps_playhead_visible(self) -> None:
        editor = SequenceEditorWidget()
        try:
            editor.resize(900, 500)
            editor.show()
            self.app.processEvents()
            editor.load_settings({
                "playback_range": {"start": 0, "end": 24000},
                "tracks": [{"id": "track_camera", "name": "Camera", "type": "camera_cut",
                            "sections": [{"id": "shot", "name": "Shot", "start_frame": 23000,
                                          "end_frame": 23040}]}],
            })
            self.app.processEvents()
            self.assertLess(editor.minimumSizeHint().width(), 900)
            self.assertGreater(editor.canvas.minimumWidth(), 90000)
            self.assertGreater(editor.canvas_scroll.horizontalScrollBar().maximum(), 90000)
            editor.frame.setValue(23000)
            self.app.processEvents()
            self.assertGreater(editor.canvas_scroll.horizontalScrollBar().value(), 90000)
            self.assertFalse(editor.canvas_scroll.viewport().grab().isNull())
            controls = {area.accessibleName(): area for area in editor.findChildren(QScrollArea)}
            self.assertGreater(controls["Sequence authoring controls"].horizontalScrollBar().maximum(), 0)
            self.assertGreater(controls["Sequence blend controls"].horizontalScrollBar().maximum(), 0)
        finally:
            editor.close()

    def test_large_sequence_draws_only_visible_frames(self) -> None:
        editor = SequenceEditorWidget()
        try:
            editor.resize(900, 500)
            editor.show()
            self.app.processEvents()
            editor.load_settings({
                "playback_range": {"start": 0, "end": 100000},
                "tracks": [{"id": f"track_{index}", "name": f"Track {index}",
                            "type": "animation", "sections": []} for index in range(100)],
            })
            self.app.processEvents()
            editor.frame.setValue(90000)
            self.app.processEvents()
            frame_calls = 0
            original = editor.canvas._frame_x

            def counted(frame):
                nonlocal frame_calls
                frame_calls += 1
                return original(frame)

            editor.canvas._frame_x = counted
            self.assertFalse(editor.canvas_scroll.viewport().grab().isNull())
            self.assertLess(frame_calls, 50)
        finally:
            editor.close()

    def test_level_transition_controls_preserve_streaming_policy(self) -> None:
        editor = SequenceEditorWidget()
        try:
            editor.resize(1000, 700); editor.show(); self.app.processEvents()
            track_id = editor.add_track("level_blend", "Level Transitions")
            editor._select_track(track_id)
            section_id = editor.add_section("Enter Interior", 24, 72, "level_interior")
            editor._select_section(track_id, section_id)
            editor.level_streaming.setCurrentText("preloaded")
            editor.level_data_layers.setText("Interior, Gameplay")
            editor.level_preserve_persistent.setChecked(True)
            editor.level_unload_inactive.setChecked(False)
            editor._section_details_changed()
            section = editor._section(track_id, section_id)
            transition = section["level_transition"]
            self.assertEqual(transition["streaming"], "preloaded")
            self.assertEqual(transition["data_layers"], ["Interior", "Gameplay"])
            self.assertTrue(transition["preserve_persistent_actors"])
            self.assertFalse(transition["unload_when_inactive"])
        finally:
            editor.close()


if __name__ == "__main__":
    unittest.main()
