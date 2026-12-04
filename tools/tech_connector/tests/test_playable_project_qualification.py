from datetime import datetime, timezone
import hashlib
from pathlib import Path

from tech_connector.game_engine.integration import playable_project_qualification_service as qualification
from tech_connector.game_engine.authoring.game_template_service import available_game_templates
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    PLAYABLE_PROJECT_QUALIFICATION_SCHEMA,
    native_player_binary_provenance,
    playable_project_source_fingerprint,
    validate_playable_project_qualification,
)


def test_native_player_provenance_rejects_a_binary_older_than_native_source(tmp_path):
    native = tmp_path / "tech_connector" / "game_engine" / "native"
    native.mkdir(parents=True)
    player = tmp_path / "build" / "tc_player.exe"
    player.parent.mkdir()
    player.write_bytes(b"old-player")
    (player.parent / "tc_graph_runtime.dll").write_bytes(b"old-runtime")
    source = native / "src" / "tc_player.cpp"
    source.parent.mkdir()
    source.write_text("// current source\n", encoding="utf-8")
    runtime_source = native / "src" / "tc_graph_runtime.cpp"
    runtime_source.write_text("// current runtime source\n", encoding="utf-8")
    future = max(player.stat().st_mtime_ns, source.stat().st_mtime_ns) + 10_000_000
    import os
    os.utime(source, ns=(future, future))
    os.utime(runtime_source, ns=(future, future))

    result = native_player_binary_provenance(tmp_path, player)

    assert result["valid"] is False
    assert set(result["gates"]) == {
        "player_older_than_native_source", "runtime_dll_older_than_native_source",
    }


def test_pie_player_window_is_shown_without_stealing_editor_focus():
    source = (
        Path(__file__).parents[1]
        / "game_engine" / "native" / "src" / "tc_player.cpp"
    ).read_text(encoding="utf-8")
    pie_branch = source[source.index("if (options.pie) {"):]

    assert "ShowWindow(window, SW_SHOWNOACTIVATE);" in pie_branch
    assert "SWP_NOACTIVATE | SWP_SHOWWINDOW" in pie_branch
    assert "WS_EX_NOACTIVATE" not in pie_branch


def _receipt(tmp_path):
    player = tmp_path / "tc_player.exe"
    player.write_bytes(b"qualified-player")
    variants = []
    for template in available_game_templates():
        template_id = template["template_id"]
        variants.append({
            "qualified_id": template["qualified_id"],
            "status": "passed",
            "device_runtime_pending": template_id in {"virtual_reality", "handheld_ar"},
            "qualified_runtime": (
                "desktop_fallback" if template_id in {"virtual_reality", "handheld_ar"} else "native"
            ),
            "checks": {
                "native_runtime": True,
                "windowed_d3d11": True,
                "gpu_budget": True,
                "starter_character_rendered": True,
            },
        })
    return {
        "schema": PLAYABLE_PROJECT_QUALIFICATION_SCHEMA,
        "status": "passed",
        "matrix_status": "passed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "source_fingerprint": playable_project_source_fingerprint(tmp_path),
        "player_executable": str(player),
        "player_sha256": hashlib.sha256(player.read_bytes()).hexdigest(),
        "variants": variants,
    }


def test_qualification_requires_every_catalog_template_to_execute(tmp_path):
    receipt = _receipt(tmp_path)
    assert validate_playable_project_qualification(tmp_path, receipt, max_age_seconds=60.0)["valid"] is True

    receipt["variants"].pop()
    validation = validate_playable_project_qualification(tmp_path, receipt, max_age_seconds=60.0)
    assert validation["valid"] is False
    assert "template_matrix_coverage" in validation["gates"]


def test_qualification_rejects_a_catalog_row_without_native_execution(tmp_path):
    receipt = _receipt(tmp_path)
    receipt["variants"][0]["checks"]["native_runtime"] = False
    validation = validate_playable_project_qualification(tmp_path, receipt, max_age_seconds=60.0)
    assert validation["valid"] is False
    assert "template_matrix_execution" in validation["gates"]


def test_qualification_rejects_a_catalog_row_over_gpu_budget(tmp_path):
    receipt = _receipt(tmp_path)
    receipt["variants"][0]["checks"]["gpu_budget"] = False
    validation = validate_playable_project_qualification(tmp_path, receipt, max_age_seconds=60.0)
    assert validation["valid"] is False
    assert "template_matrix_execution" in validation["gates"]


def test_xr_rows_are_explicitly_desktop_fallback_not_device_parity(tmp_path):
    receipt = _receipt(tmp_path)
    pending = [row for row in receipt["variants"] if row["device_runtime_pending"]]
    assert {row["qualified_id"] for row in pending} == {
        "virtual_reality/standard", "handheld_ar/standard",
    }
    assert {row["qualified_runtime"] for row in pending} == {"desktop_fallback"}


def test_source_fingerprint_tracks_runtime_but_not_unrelated_scorecard_code(tmp_path):
    runtime = tmp_path / "tech_connector" / "game_engine" / "runtime"
    integration = tmp_path / "tech_connector" / "game_engine" / "integration"
    runtime.mkdir(parents=True)
    integration.mkdir(parents=True)
    runtime_file = runtime / "player.py"
    scorecard_file = integration / "unreal_parity_scorecard_service.py"
    runtime_file.write_text("VERSION = 1\n", encoding="utf-8")
    scorecard_file.write_text("SCORECARD = 1\n", encoding="utf-8")
    first = playable_project_source_fingerprint(tmp_path)

    scorecard_file.write_text("SCORECARD = 2\n", encoding="utf-8")
    assert playable_project_source_fingerprint(tmp_path) == first
    runtime_file.write_text("VERSION = 2\n", encoding="utf-8")
    assert playable_project_source_fingerprint(tmp_path) != first


def test_source_fingerprint_is_stable_across_checkout_line_endings(tmp_path):
    runtime = tmp_path / "tech_connector" / "game_engine" / "runtime"
    runtime.mkdir(parents=True)
    source = runtime / "player.py"
    source.write_bytes(b"VERSION = 1\r\nENABLED = True\r\n")
    windows_fingerprint = playable_project_source_fingerprint(tmp_path)

    source.write_bytes(b"VERSION = 1\nENABLED = True\n")
    assert playable_project_source_fingerprint(tmp_path) == windows_fingerprint


def test_source_fingerprint_and_player_provenance_ignore_native_tests(tmp_path):
    native = tmp_path / "tech_connector" / "game_engine" / "native"
    source = native / "src" / "tc_player.cpp"
    test_source = native / "tests" / "tc_player_tests.cpp"
    source.parent.mkdir(parents=True)
    test_source.parent.mkdir(parents=True)
    source.write_text("// player\n", encoding="utf-8")
    test_source.write_text("// test one\n", encoding="utf-8")
    player = tmp_path / "build" / "tc_player.exe"
    player.parent.mkdir()
    player.write_bytes(b"player")
    (player.parent / "tc_graph_runtime.dll").write_bytes(b"runtime")
    import os
    newer = max(source.stat().st_mtime_ns, player.stat().st_mtime_ns) + 10_000_000
    os.utime(player, ns=(newer, newer))
    os.utime(player.parent / "tc_graph_runtime.dll", ns=(newer, newer))
    first = playable_project_source_fingerprint(tmp_path)

    test_source.write_text("// test two\n", encoding="utf-8")
    future = newer + 10_000_000
    os.utime(test_source, ns=(future, future))

    assert playable_project_source_fingerprint(tmp_path) == first
    assert native_player_binary_provenance(tmp_path, player)["valid"] is True


def test_variant_failure_is_bounded_and_later_rows_still_run(tmp_path, monkeypatch):
    templates = (
        {"qualified_id": "first/one", "template_id": "first", "variant_id": "one", "maturity": "preview"},
        {"qualified_id": "second/two", "template_id": "second", "variant_id": "two", "maturity": "preview"},
    )
    monkeypatch.setattr(qualification, "available_game_templates", lambda: templates)
    visited = []

    def qualify(variant, *_args):
        visited.append(variant["qualified_id"])
        passed = variant["qualified_id"] == "second/two"
        return {
            "qualified_id": variant["qualified_id"], "status": "passed" if passed else "blocked",
            "checks": {"native_runtime": passed, "windowed_d3d11": passed,
                       "starter_character_rendered": passed},
            "created_asset_types": [], "device_runtime_pending": False,
            "failure_stage": "cook" if not passed else "", "failure": "bad material" if not passed else "",
        }

    monkeypatch.setattr(qualification, "_qualify_template_variant", qualify)
    player = tmp_path / "player.exe"
    player.write_bytes(b"player")
    receipt = qualification.qualify_playable_project(tmp_path, tmp_path / "out", player, frames=3)
    assert visited == ["first/one", "second/two"]
    assert receipt["status"] == "blocked"
    assert receipt["completed_variants"] == receipt["total_variants"] == 2
    assert receipt["variants"][0]["failure_stage"] == "cook"
    assert (tmp_path / "out" / "playable_project_qualification.json").is_file()


def test_interrupted_matrix_resumes_from_verified_completed_prefix(tmp_path, monkeypatch):
    templates = (
        {"qualified_id": "first/one", "template_id": "first", "variant_id": "one", "maturity": "preview"},
        {"qualified_id": "second/two", "template_id": "second", "variant_id": "two", "maturity": "preview"},
    )
    monkeypatch.setattr(qualification, "available_game_templates", lambda: templates)
    player = tmp_path / "player.exe"
    player.write_bytes(b"player")
    output = tmp_path / "out"
    output.mkdir()
    fingerprint = playable_project_source_fingerprint(tmp_path)
    prior_row = {
        "qualified_id": "first/one", "status": "passed", "created_asset_types": [],
        "checks": {"native_runtime": True, "windowed_d3d11": True,
                   "gpu_budget": True, "starter_character_rendered": True},
    }
    partial = qualification._qualification_receipt(
        tmp_path, player, "run-resume", 3, qualification.DEFAULT_BUDGETS_MS,
        [prior_row], len(templates), fingerprint,
        qualification.native_player_binary_provenance(tmp_path, player), complete=False,
    )
    qualification._write_qualification_report(
        output / "playable_project_qualification.json", partial,
    )
    visited = []

    def qualify(variant, *_args):
        visited.append(variant["qualified_id"])
        return {
            "qualified_id": variant["qualified_id"], "status": "passed",
            "created_asset_types": [],
            "checks": {"native_runtime": True, "windowed_d3d11": True,
                       "gpu_budget": True, "starter_character_rendered": True},
        }

    monkeypatch.setattr(qualification, "_qualify_template_variant", qualify)
    receipt = qualification.qualify_playable_project(
        tmp_path, output, player, frames=3,
    )

    assert visited == ["second/two"]
    assert receipt["run_id"] == "run-resume"
    assert receipt["status"] == "passed"
    assert [row["qualified_id"] for row in receipt["variants"]] == ["first/one", "second/two"]


def test_qualification_prunes_stale_generated_runs_but_keeps_active_run(tmp_path):
    runs = tmp_path / "runs"
    active = runs / "run-active"
    stale = runs / "run-stale"
    active.mkdir(parents=True)
    stale.mkdir()
    (active / "active.txt").write_text("keep", encoding="utf-8")
    (stale / "copied-player.bin").write_bytes(b"obsolete")

    qualification._prune_stale_run_directories(runs, keep_run_id="run-active")

    assert active.is_dir()
    assert (active / "active.txt").is_file()
    assert not stale.exists()


def test_unexpected_generation_error_becomes_a_variant_receipt(tmp_path, monkeypatch):
    class BrokenAPI:
        def __init__(self, *_args, **_kwargs):
            raise ValueError("generation failed")

    monkeypatch.setattr(qualification, "TCEditorAPI", BrokenAPI)
    row = qualification._qualify_template_variant(
        {"qualified_id": "third_person/none", "template_id": "third_person",
         "variant_id": "none", "maturity": "production"},
        tmp_path, tmp_path / "player.exe", 3, qualification.DEFAULT_BUDGETS_MS,
    )
    assert row["status"] == "blocked"
    assert row["failure_stage"] == "generate"
    assert row["failure"] == "ValueError: generation failed"

