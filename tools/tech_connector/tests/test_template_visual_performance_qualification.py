from __future__ import annotations

from PIL import Image, ImageDraw

from tech_connector.game_engine.integration.template_visual_performance_qualification_service import (
    _image_metrics,
    _meaningful_image,
    _run_unreal_reference,
)


def test_visual_metrics_reject_flat_frames_and_accept_composed_frames(tmp_path):
    flat = tmp_path / "flat.png"
    Image.new("RGB", (1280, 720), (62, 62, 62)).save(flat)
    assert not _meaningful_image(_image_metrics(flat))

    composed = tmp_path / "composed.png"
    image = Image.new("RGB", (1280, 720), (35, 90, 160))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 360, 1279, 719), fill=(190, 190, 180))
    draw.ellipse((280, 180, 660, 600), fill=(220, 60, 20))
    draw.polygon(((900, 140), (1180, 620), (720, 620)), fill=(30, 220, 80))
    image.save(composed)
    metrics = _image_metrics(composed)
    assert _meaningful_image(metrics)
    assert metrics["luminance_stddev"] >= 8.0
    assert metrics["luminance_entropy"] >= 0.5


def test_visual_performance_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    operation = native_editor_operation_catalog()["native.qualify_template_visual_performance"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "qualify template visual performance"
    ) == "native.qualify_template_visual_performance"


def test_visual_reference_uses_writable_memory_ddc(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.template_visual_performance_qualification_service as service

    captured = {}

    class Completed:
        returncode = 1
        stdout = ""
        stderr = "stopped after command capture"

    def run(command, **_kwargs):
        captured["command"] = list(command)
        return Completed()

    editor = tmp_path / "UnrealEditor-Cmd.exe"
    editor.write_bytes(b"fixture")
    worker = tmp_path / "tech_connector" / "game_engine" / "integration" / "unreal_visual_performance_fixture_worker.py"
    worker.parent.mkdir(parents=True)
    worker.write_text("# fixture\n", encoding="utf-8")
    monkeypatch.setattr(service.subprocess, "run", run)

    result = _run_unreal_reference(tmp_path, tmp_path / "run", editor, timeout_seconds=30.0)

    assert result["result"]["status"] == "failed"
    assert "-DDC-ForceMemoryCache" in captured["command"]
