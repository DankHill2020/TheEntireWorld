"""Offline checks for the Play in Editor particle readout."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from tech_connector.ui.game_engine import production_tools as tools


@pytest.fixture
def panel():
    app = QApplication.instance() or QApplication([])
    widget = tools.RuntimeProfilerPanel()
    yield widget
    widget.timer.stop()
    widget.close()
    app.processEvents()


def test_empty_and_older_captures_never_invent_particle_timings(panel, tmp_path):
    profile = tmp_path / "profile.jsonl"
    profile.write_text("", encoding="utf-8")
    panel.watch(profile)
    assert "Waiting" in panel.fx_status.text()
    assert panel.metrics.item(0, 1).text() == "—"
    profile.write_text('{"type":"frame","frame_ms":13.2}\nOK Graph ran\n', encoding="utf-8")
    panel.refresh()
    assert "No FX samples" in panel.fx_status.text()
    assert panel.metrics.item(0, 1).text() == "13.200"
    assert panel.metrics.isRowHidden(4)
    assert "OK Graph ran" in panel.details.toPlainText()


def test_effect_profile_exposes_rejections_and_skips_unchanged_captures(panel, tmp_path, monkeypatch):
    profile = tmp_path / "particles.jsonl"
    counters = {"active": 2, "accepted": 9, "rejected": 3, "spawned": 32,
                "dropped": 5, "render_overflow": 1, "buffer_bytes": 4096}
    trace = {"event": "Hit", "result": "instance_capacity", "target": "Robot",
             "seed": 42, "point": [1, 2, 3], "system": "Impact"}
    rows = [
        {"type": "frame", "frame": 7},
        {"type": "frame", "frame": 8, "effects": dict(counters, live=17, simulation_ms=.4, traces=[trace])},
        {"type": "frame", "frame": 9, "effects": dict(counters, live=6, simulation_ms=.6, render_entries=12),
         "fx_draws": 1, "fx_particles": 10},
    ]
    profile.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
    panel.watch(profile)
    assert not panel.metrics.isRowHidden(4)
    assert [panel.metrics.item(4, i).text() for i in (1, 2, 3)] == ["0.500", "0.600", "0.600"]
    assert tools.summarize_player_profile(profile, warmup_frames=2)["fx_simulation"]["average_ms"] == .6
    status = panel.fx_status.text()
    assert "3 rejected" in status and "5 dropped" in status and "6 live" in status
    detail = panel.details.toPlainText()
    assert "Peak live particles   17" in detail and "Particle draws   1" in detail
    assert "Frame 8" in detail and "Hit at Robot" in detail
    assert "instance capacity" in detail and "Seed   42" in detail and "Reduce burst" in detail
    monkeypatch.setattr(tools, "summarize_player_profile", lambda *_: pytest.fail("Reparsed an idle capture"))
    panel.refresh()


def test_legacy_fx_without_render_counts_does_not_report_zero_draws(panel, tmp_path):
    profile = tmp_path / "older.jsonl"
    profile.write_text('{"type":"frame","effects":{"live":12,"rejected":0}}\n', encoding="utf-8")
    panel.watch(profile)
    assert "12 live particles" in panel.fx_status.text()
    assert "Particle draws" not in panel.details.toPlainText()
    assert panel.metrics.isRowHidden(4)
    panel.watch(tmp_path / "absent.jsonl")
    assert "12 live particles" not in panel.fx_status.text()
    assert not panel.details.toPlainText()

