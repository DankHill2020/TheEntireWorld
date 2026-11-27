from datetime import datetime, timezone
import hashlib
import json

from tech_connector.game_engine.integration.playable_project_qualification_service import (
    PLAYABLE_PROJECT_QUALIFICATION_SCHEMA,
    playable_project_source_fingerprint,
)
from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
    qualify_animation_runtime_parity,
    qualify_audio_ui_runtime_parity,
    qualify_physics_runtime_parity,
    qualify_production_asset_pipeline_parity,
    qualify_production_save_recovery_parity,
    qualify_rendering_runtime_parity,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import build_unreal_parity_scorecard


def _write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_animation_runtime_receipt_requires_real_character_stages(tmp_path):
    stages = {name: {"status": "passed"} for name in (
        "maya_carrier", "unreal_import", "golden_pose_comparison", "fresh_reopen",
        "motion_database_parity", "cook",
    )}
    artifact = _write(tmp_path / "animation.json", {
        "status": "passed",
        "systems": {name: {"status": "passed"} for name in ("animation", "motion_matching", "ik", "root_motion_network")},
        "unreal_5_8": {"status": "passed"},
        "unreal_character_fixture": {"status": "passed", "stages": stages},
    })
    result = qualify_animation_runtime_parity(tmp_path, tmp_path / "out", artifact)

    assert result["status"] == "passed"
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    runtime = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "core_runtime")
    assert next(row for row in runtime["gates"] if row["gate_id"] == "runtime.animation")["status"] == "passed"

    stages["cook"]["status"] = "failed"
    _write(artifact, {"status": "passed", "systems": {name: {"status": "passed"} for name in ("animation", "motion_matching", "ik", "root_motion_network")}, "unreal_5_8": {"status": "passed"}, "unreal_character_fixture": {"status": "passed", "stages": stages}})
    assert qualify_animation_runtime_parity(tmp_path, tmp_path / "failed", artifact)["status"] == "failed"


def test_physics_runtime_receipt_requires_stress_replay_chaos_and_vehicle_matrix(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.runtime_parity_qualification_service as service
    monkeypatch.setattr(service, "validate_playable_project_qualification", lambda *_args, **_kwargs: {"valid": True})
    scenarios = {name: {"qualified": True, "stable": True, "p95_physics_ms": 1.0, "job_system": {"qualified": True}} for name in ("chain", "bridge", "vehicle", "machinery", "ragdoll", "constraint_grid", "large_stack", "collision_torture")}
    world = _write(tmp_path / "world.json", {
        "status": "passed", "physics_products": [{"status": "passed"}],
        "runtime_checks": {name: {"ok": True} for name in ("vehicle", "destruction", "water_buoyancy", "streaming")},
        "native_physics": {"qualified": True, "scenarios": scenarios},
    })
    animation = _write(tmp_path / "animation.json", {
        "systems": {"physics": {"status": "passed", "checks": {"replay": True, "rollback": True, "record_hashes": True, "native_stress": True}}},
        "unreal_5_8": {"receipt": {"chaos_runtime": {"status": "passed", "ccd_prevented_tunneling": True}}},
    })
    templates = _write(tmp_path / "templates.json", {
        "variants": [{"qualified_id": f"vehicle/{name}", "status": "passed"} for name in ("none", "time_trial", "offroad")],
    })
    result = qualify_physics_runtime_parity(tmp_path, tmp_path / "out", world, animation, templates)

    assert result["status"] == "passed", result["failed_checks"]
    assert result["receipt"]["gate_id"] == "runtime.physics"


def test_audio_ui_runtime_executes_mixing_spatial_accessibility_and_responsive_suites(tmp_path):
    result = qualify_audio_ui_runtime_parity(tmp_path, tmp_path / "out")

    assert result["status"] == "passed", result
    assert result["receipt"]["gate_id"] == "runtime.audio_ui"
    assert all(result["checks"].values())
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    runtime = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "core_runtime")
    assert next(row for row in runtime["gates"] if row["gate_id"] == "runtime.audio_ui")["status"] == "passed"


def test_rendering_runtime_requires_content_d3d_repeat_golden_and_template_matrix(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.runtime_parity_qualification_service as service
    monkeypatch.setattr(service, "validate_content_production_qualification", lambda *_args, **_kwargs: {"valid": True})
    monkeypatch.setattr(service, "validate_playable_project_qualification", lambda *_args, **_kwargs: {"valid": True})
    content = _write(tmp_path / "content.json", {"assets": [
        {"type_id": type_id, "status": "passed"}
        for type_id in ("tc.material", "tc.material_instance", "tc.shader_graph")
    ]})
    first_shot = tmp_path / "first.bmp"; first_shot.write_bytes(b"BM" + bytes(range(128)))
    repeat_shot = tmp_path / "repeat.bmp"; repeat_shot.write_bytes(first_shot.read_bytes())
    renderer_row = {
        "status": "passed", "qualified": True, "checks": {"rendered": True},
        "renderables": 1024, "worker_count": 8, "preparation_p95_ms": 0.5,
        "visible_draws": 512, "culled_draws": 512,
    }
    renderer = _write(tmp_path / "renderer.json", {**renderer_row, "screenshot": str(first_shot)})
    repeat = _write(tmp_path / "repeat.json", {**renderer_row, "screenshot": str(repeat_shot)})
    run_id = "run-test"; variants = []
    for index in range(20):
        qualified_id = f"template/{index}"
        screenshot = tmp_path / "runs" / run_id / "packages" / qualified_id.replace("/", "_") / "Content" / "windowed-validation.bmp"
        screenshot.parent.mkdir(parents=True, exist_ok=True); screenshot.write_bytes(b"BM" + bytes(64))
        variants.append({"qualified_id": qualified_id, "status": "passed", "checks": {"windowed_d3d11": True, "gpu_budget": True}, "graphical_screenshot": "Content/windowed-validation.bmp"})
    templates = _write(tmp_path / "templates.json", {"run_id": run_id, "variants": variants})

    result = qualify_rendering_runtime_parity(tmp_path, tmp_path / "out", content, renderer, repeat, templates)
    assert result["status"] == "passed", result
    assert result["metrics"]["golden_frame_sha256"]


def test_production_save_recovery_requires_runtime_migration_and_editor_rollback(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.third_person_acceptance_service as acceptance
    import tech_connector.game_engine.integration.native_editor_undo_qualification_service as undo
    package = tmp_path / "package"; (package / "Content").mkdir(parents=True)
    monkeypatch.setattr(acceptance, "check_packaged_gameplay", lambda *_args, **_kwargs: {
        "save_roundtrip": True, "legacy_save_migrated": True, "legacy_v2_save_migrated": True,
        "malformed_legacy_rejected": True, "corrupt_save_rejected": True,
        "semantic_save_rejected": True, "malformed_legacy_recovered": True,
        "semantic_save_recovered": True, "partial_write_recovered": True,
        "pending_write_recovered": True, "backup_preserved": True,
        "save": "Content/save.tcsave", "profile": "Content/profile.jsonl", "frames": 120,
    })
    monkeypatch.setattr(undo, "qualify_native_editor_undo_recovery", lambda *_args, **_kwargs: {
        "status": "passed", "tasks": {"undo": True, "redo": True, "restart": True},
        "success_rate": 1.0, "report_path": str(tmp_path / "undo.json"),
    })
    result = qualify_production_save_recovery_parity(tmp_path, tmp_path / "out", package)
    assert result["status"] == "passed", result
    assert result["receipt"]["gate_id"] == "production.save_recovery"


def test_production_asset_pipeline_executes_incremental_reimport_and_large_depot_suites(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.runtime_parity_qualification_service as service
    monkeypatch.setattr(service, "validate_content_production_qualification", lambda *_args, **_kwargs: {"valid": True})
    content = _write(tmp_path / "content.json", {"qualified_asset_types": ["tc.material", "tc.shader_graph"]})

    result = qualify_production_asset_pipeline_parity(tmp_path, tmp_path / "out", content, asset_count=25)

    assert result["status"] == "passed", result
    assert result["metrics"]["authored_asset_count"] == 25
    assert result["metrics"]["large_depot_sample_count"] == 50_000
    assert result["receipt"]["gate_id"] == "production.asset_pipeline"
