from __future__ import annotations

import json

from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
    summarize_cpu_skinning_profile,
    summarize_renderer_visibility_profile,
    write_renderer_visibility_stress_manifest,
)


def test_renderer_visibility_manifest_crosses_job_grain_and_has_culled_objects(tmp_path):
    manifest = write_renderer_visibility_stress_manifest(
        tmp_path / "visibility.tcruntime", visible_count=32, culled_count=32,
    )
    lines = manifest.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "TCRUNTIME\t1"
    assert sum(line.startswith("RENDER\tVisibilityStress::") for line in lines) == 64
    assert any("\t0.0\t0.5\t-1000.0\t" in line for line in lines)
    assert any(line.startswith("CAMERA\tRuntimeCamera\t") for line in lines)


def test_renderer_visibility_profile_requires_completed_jobs_culling_draw_parity_and_capture(tmp_path):
    profile = tmp_path / "profile.jsonl"
    rows = []
    for frame in range(1, 36):
        culled = 0 if frame == 1 else 32
        visible = 64 - culled
        rows.append({
            "type": "frame", "frame": frame, "draw_calls": 64,
            "render_job_worker_count": 4,
            "render_jobs_submitted": frame * 2,
            "render_jobs_completed": frame * 2,
            "visible_draws": visible, "culled_draws": culled,
            "submitted_geometry_draws": visible,
            "visibility_preparation_ms": 0.2 + frame * 0.001,
        })
    profile.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    screenshot = tmp_path / "capture.bmp"
    screenshot.write_bytes(b"BM" + bytes(128))

    receipt = summarize_renderer_visibility_profile(profile, screenshot_path=screenshot)
    assert receipt["qualified"] is True
    assert all(receipt["checks"].values())
    assert receipt["jobs_completed"] == 70
    assert receipt["culled_draws"] == 32


def test_renderer_visibility_profile_fails_closed_on_incomplete_or_mismatched_work(tmp_path):
    profile = tmp_path / "profile.jsonl"
    row = {
        "type": "frame", "frame": 1, "draw_calls": 64,
        "render_job_worker_count": 4, "render_jobs_submitted": 2,
        "render_jobs_completed": 1, "visible_draws": 32, "culled_draws": 32,
        "submitted_geometry_draws": 31, "visibility_preparation_ms": 0.1,
    }
    profile.write_text(json.dumps(row) + "\n", encoding="utf-8")

    receipt = summarize_renderer_visibility_profile(profile, minimum_frames=1)
    assert receipt["qualified"] is False
    assert receipt["checks"]["all_jobs_completed"] is False
    assert receipt["checks"]["geometry_matches_visibility"] is False


def test_renderer_visibility_qualification_is_exposed_through_public_and_editor_apis(tmp_path, monkeypatch):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.runtime import tc_renderer_visibility_qualification_service as service

    calls = []

    def fake(package_directory, **kwargs):
        calls.append((package_directory, kwargs))
        return {"qualified": True, "report": str(kwargs.get("output_directory", ""))}

    monkeypatch.setattr(service, "qualify_renderer_visibility_runtime", fake)
    direct = api.qualify_renderer_visibility_runtime(tmp_path / "package", frames=40)
    editor = TCEditorAPI(tmp_path / "project")
    exposed = editor.qualify_renderer_visibility_runtime(tmp_path / "package", frames=45)

    assert direct["qualified"] is True
    assert exposed["qualified"] is True
    assert calls[0][1]["frames"] == 40
    assert calls[1][1]["frames"] == 45
    assert str(calls[1][1]["output_directory"]).endswith("renderer_visibility")


def test_renderer_visibility_qualification_is_available_from_natural_editor_prompts():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    operation = native_editor_operation_catalog()["native.qualify_renderer_visibility_runtime"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "Qualify D3D11 visibility preparation"
    ) == "native.qualify_renderer_visibility_runtime"


def test_cpu_skinning_profile_requires_forced_parallel_deformation_and_shared_scheduler_completion(tmp_path):
    profile = tmp_path / "cpu_skin.jsonl"
    rows = []
    for frame in range(1, 36):
        rows.append({
            "type": "frame", "frame": frame,
            "cpu_skinned_draws": 2, "gpu_skinned_draws": 0,
            "cpu_skin_jobs_submitted": 142, "cpu_skin_jobs_completed": 142,
            "cpu_skin_source_vertices": 9018, "cpu_skin_render_vertices": 54096,
            "cpu_skin_wall_ms": 12.0 if frame == 1 else 0.8,
            "render_jobs_submitted": frame * 142,
            "render_jobs_completed": frame * 142,
        })
    profile.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    screenshot = tmp_path / "cpu_skin.bmp"
    screenshot.write_bytes(b"BM" + bytes(128))

    receipt = summarize_cpu_skinning_profile(profile, screenshot_path=screenshot)
    assert receipt["qualified"] is True
    assert all(receipt["checks"].values())
    assert receipt["skin_jobs_completed"] == 142
    assert receipt["skinning_p95_ms"] == 0.8


def test_cpu_skinning_profile_rejects_gpu_or_incomplete_fallback_work(tmp_path):
    profile = tmp_path / "cpu_skin.jsonl"
    profile.write_text(json.dumps({
        "type": "frame", "cpu_skinned_draws": 0, "gpu_skinned_draws": 1,
        "cpu_skin_jobs_submitted": 2, "cpu_skin_jobs_completed": 1,
        "cpu_skin_source_vertices": 9018, "cpu_skin_render_vertices": 54096,
        "cpu_skin_wall_ms": 0.8, "render_jobs_submitted": 2,
        "render_jobs_completed": 1,
    }) + "\n", encoding="utf-8")

    receipt = summarize_cpu_skinning_profile(profile, minimum_frames=1, warmup_frames=0)
    assert receipt["qualified"] is False
    assert receipt["checks"]["cpu_skinning_forced"] is False
    assert receipt["checks"]["all_skin_jobs_completed"] is False
    assert receipt["checks"]["shared_scheduler_complete"] is False


def test_cpu_skinning_qualification_is_exposed_to_apis_and_prompts(tmp_path, monkeypatch):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    from tech_connector.game_engine.runtime import tc_renderer_visibility_qualification_service as service

    calls = []

    def fake(package_directory, **kwargs):
        calls.append((package_directory, kwargs))
        return {"qualified": True, "report": str(kwargs.get("output_directory", ""))}

    monkeypatch.setattr(service, "qualify_cpu_skinning_runtime", fake)
    assert api.qualify_cpu_skinning_runtime(tmp_path / "package", frames=40)["qualified"] is True
    editor = TCEditorAPI(tmp_path / "project")
    assert editor.qualify_cpu_skinning_runtime(tmp_path / "package", frames=45)["qualified"] is True
    operation = native_editor_operation_catalog()["native.qualify_cpu_skinning_runtime"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "Qualify CPU skinning runtime"
    ) == "native.qualify_cpu_skinning_runtime"
    assert calls[0][1]["frames"] == 40
    assert calls[1][1]["frames"] == 45
