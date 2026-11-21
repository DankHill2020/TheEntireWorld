from __future__ import annotations

from tech_connector.app.main_window_editor import MainWindowEditorMixin


class _Service:
    def __init__(self):
        self.settings = {}
        self.save_count = 0

    def save_settings(self):
        self.save_count += 1


class _Panel:
    def __init__(self):
        self.visible = True

    def setVisible(self, visible):
        self.visible = bool(visible)


class _Splitter:
    def __init__(self, sizes):
        self._sizes = list(sizes)

    def sizes(self):
        return list(self._sizes)

    def setSizes(self, sizes):
        self._sizes = list(sizes)

    def height(self):
        return sum(self._sizes)


class _Toggle:
    def __init__(self, checked=False):
        self.checked = bool(checked)
        self.signals_blocked = False

    def isChecked(self):
        return self.checked

    def setChecked(self, checked):
        self.checked = bool(checked)

    def blockSignals(self, blocked):
        self.signals_blocked = bool(blocked)


class _Harness(MainWindowEditorMixin):
    def __init__(self, *, settings=None, sizes=(700, 200), checked=True):
        self.settings = dict(settings or {})
        self.service = _Service()
        self.engine_console_panel = _Panel()
        self.editor_vertical_splitter = _Splitter(sizes)
        self.engine_console_toggle = _Toggle(checked)
        self.window_save_count = 0

    def schedule_window_state_save(self):
        self.window_save_count += 1


def test_execution_panel_collapse_remembers_and_restores_height():
    harness = _Harness(
        settings={"engine_console_visible": True, "engine_console_height": 170},
        sizes=(700, 205),
    )

    harness.set_engine_console_visible(False)

    assert harness.settings["engine_console_visible"] is False
    assert harness.settings["engine_console_height"] == 205
    assert harness.editor_vertical_splitter.sizes()[1] == 0
    assert harness.engine_console_panel.visible is False

    harness.set_engine_console_visible(True)

    assert harness.settings["engine_console_visible"] is True
    assert harness.editor_vertical_splitter.sizes() == [700, 205]
    assert harness.engine_console_panel.visible is True
    assert harness.service.settings["engine_console_height"] == 205


def test_splitter_drag_updates_toggle_and_persisted_state():
    harness = _Harness(
        settings={"engine_console_visible": True},
        sizes=(720, 180),
    )

    harness._on_engine_console_splitter_moved()
    assert harness.settings["engine_console_height"] == 180
    assert harness.engine_console_toggle.isChecked() is True

    harness.editor_vertical_splitter.setSizes([900, 0])
    harness._on_engine_console_splitter_moved()

    assert harness.settings["engine_console_visible"] is False
    assert harness.engine_console_toggle.isChecked() is False
    assert harness.engine_console_panel.visible is False
    assert harness.service.settings["engine_console_visible"] is False


def test_auto_expand_output_and_error_are_independent_opt_ins():
    harness = _Harness(
        settings={
            "engine_console_visible": False,
            "engine_console_auto_expand_output": False,
            "engine_console_auto_expand_error": False,
        },
        sizes=(900, 0),
        checked=False,
    )

    assert harness._maybe_auto_expand_engine_console(has_output=True) is False
    assert harness.engine_console_toggle.isChecked() is False

    harness.set_engine_console_auto_expand_error(True)
    assert harness._maybe_auto_expand_engine_console(has_output=True) is False
    assert harness._maybe_auto_expand_engine_console(is_error=True) is True
    assert harness.engine_console_toggle.isChecked() is True
    assert harness.service.settings["engine_console_auto_expand_error"] is True
