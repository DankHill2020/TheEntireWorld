"""Responsiveness contracts for live DCC-to-TC conversion."""

from __future__ import annotations

from types import SimpleNamespace

from tech_connector.game_engine.scene import native_fbx_service, tc_scene_conversion_service
from tech_connector.ui.dcc_viewer.mesh_painter import geometry
from tech_connector.ui.dcc_viewer.mesh_painter.workers import TCSceneConversionWorker


def test_conversion_worker_prepares_expensive_viewport_state_before_finishing(monkeypatch):
    result = SimpleNamespace(
        scene_snapshot={"provider_id": "tech_connector", "objects": []},
        document=SimpleNamespace(rig_graph=object()),
        blobs={"rig.bin": b"rig"},
    )
    convert_progress = []

    def fake_convert_to_tc(**kwargs):
        kwargs["progress_callback"](50, "Capturing source rig")
        convert_progress.append(kwargs)
        return result

    prepared_mesh = object()
    prepared_binding = object()
    monkeypatch.setattr(tc_scene_conversion_service, "convert_to_tc", fake_convert_to_tc)
    monkeypatch.setattr(
        geometry.FBXMeshModel,
        "from_scene_snapshot",
        lambda *args, **kwargs: prepared_mesh,
    )
    monkeypatch.setattr(
        native_fbx_service,
        "build_rig_graph_deformation_binding",
        lambda *args, **kwargs: prepared_binding,
    )

    worker = TCSceneConversionWorker(
        "maya", 7001,
        {"scope": "scene", "embed_original_source": True, "max_embedded_source_bytes": 4096},
    )
    progress = []
    finished = []
    worker.progress.connect(lambda value, label: progress.append((value, label)))
    worker.finished.connect(lambda ok, payload, message: finished.append((ok, payload, message)))

    worker.run()

    assert finished == [(True, result, "Live DCC conversion complete.")]
    assert result.prepared_mesh is prepared_mesh
    assert result.prepared_deformation_binding is prepared_binding
    assert convert_progress[0]["cancel_event"] is worker._cancel_event
    assert convert_progress[0]["embed_original_source"] is True
    assert convert_progress[0]["max_embedded_source_bytes"] == 4096
    assert any(value == 44 and label == "Capturing source rig" for value, label in progress)
    assert progress[-1] == (100, "Converted scene ready")


def test_conversion_worker_honors_cancel_before_display_compile(monkeypatch):
    called = []

    def fake_convert_to_tc(**kwargs):
        kwargs["cancel_event"].set()
        return SimpleNamespace(scene_snapshot={}, document=SimpleNamespace(rig_graph=object()), blobs={})

    monkeypatch.setattr(tc_scene_conversion_service, "convert_to_tc", fake_convert_to_tc)
    monkeypatch.setattr(
        geometry.FBXMeshModel,
        "from_scene_snapshot",
        lambda *args, **kwargs: called.append(True),
    )
    worker = TCSceneConversionWorker("maya", 7001, {})
    finished = []
    worker.finished.connect(lambda ok, payload, message: finished.append((ok, payload, message)))

    worker.run()

    assert called == []
    assert finished == [(False, None, "TC scene conversion canceled.")]
