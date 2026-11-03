import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tech_connector.ui.game_engine.engine_workspace import ActorDetailsPanel
from tech_connector.ui.growing_prompt_edit import GrowingPromptEdit


def _app():
    return QApplication.instance() or QApplication([])


def test_chat_input_coalesces_rapid_text_notifications():
    app = _app()
    editor = GrowingPromptEdit()
    received = []
    editor.textChangedString.connect(received.append)

    editor.setText("o")
    editor.setText("on")
    editor.setText("one")
    QTest.qWait(160)

    assert received == ["one"]
    assert app is QApplication.instance()
    editor.deleteLater()


def test_details_panel_coalesces_rapid_refresh_requests():
    app = _app()

    class Viewport:
        _selected_scene_proxy = None

        def _runtime_entity_for_proxy(self, _proxy):
            return None

        def selected_level_actor_proxies(self):
            return []

    class CountingPanel(ActorDetailsPanel):
        def __init__(self, viewport):
            self.refresh_count = 0
            super().__init__(viewport)

        def refresh(self):
            self.refresh_count += 1
            return super().refresh()

    panel = CountingPanel(Viewport())
    assert panel.refresh_count == 1

    for _ in range(8):
        panel.request_refresh()
    QTest.qWait(60)

    assert panel.refresh_count == 2
    assert app is QApplication.instance()
    panel.deleteLater()
