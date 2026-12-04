import hashlib
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.integration.crash_reporting_service import (
    CRASH_REPORT_SCHEMA,
    SYMBOL_MANIFEST_SCHEMA,
    create_symbol_manifest,
    qualify_crash_reporting_runtime,
    write_local_crash_report,
)
from tech_connector.game_engine.runtime.tc_temporal_debug_service import TemporalDebugRecorder


def test_local_crash_report_redacts_secrets_and_includes_bounded_breadcrumbs(tmp_path):
    recorder = TemporalDebugRecorder()
    recorder.record(
        frame=4, subsystem="physics", event_type="contact", name="Floor",
        payload={"normal": [0, 1, 0]},
    )
    result = write_local_crash_report(
        tmp_path, exception_type="RuntimeError",
        message="Bearer private-token-value",
        traceback_text=r"C:\Users\Aaron\project\main.py token=secret-token",
        context={"password": "secret-password", "level": "Arena"},
        temporal_recorder=recorder,
    )

    payload = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
    rendered = json.dumps(payload)
    assert payload["schema"] == CRASH_REPORT_SCHEMA
    assert payload["context"]["password"] == "[REDACTED]"
    assert payload["breadcrumbs"][0]["name"] == "Floor"
    assert payload["upload"] == {"attempted": False, "requires_explicit_consent": True}
    assert all(value not in rendered for value in ("private-token-value", "secret-token", "secret-password", "Aaron"))


def test_symbol_manifest_hashes_only_symbols_and_rejects_symlinks(tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    (build / "player.pdb").write_bytes(b"symbols")
    (build / "player.exe").write_bytes(b"binary")
    result = create_symbol_manifest(
        build, tmp_path / "symbols.json", product_id="game", version="1.0.0", build_id="build-1",
    )

    assert result["schema"] == SYMBOL_MANIFEST_SCHEMA
    assert result["symbol_count"] == 1
    assert result["symbols"][0]["sha256"] == hashlib.sha256(b"symbols").hexdigest()
    assert result["upload"]["attempted"] is False

    link = build / "linked.pdb"
    try:
        link.symlink_to(build / "player.pdb")
    except OSError:
        pytest.skip("Symbolic links are unavailable in this Windows test environment.")
    with pytest.raises(ValueError, match="symbolic links"):
        create_symbol_manifest(build, tmp_path / "symbols-2.json", product_id="game", version="1.0.0", build_id="build-1")


def test_crash_reporting_qualification_is_fail_closed_and_local(tmp_path):
    receipt = qualify_crash_reporting_runtime(tmp_path)

    assert receipt["qualified"] is True
    assert receipt["blockers"] == []
    assert Path(receipt["crash_report"]).is_file()
    assert Path(receipt["symbol_manifest"]).is_file()
    assert Path(receipt["report"]).is_file()


def test_crash_reporting_public_editor_and_prompt_surfaces(tmp_path):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation,
        native_editor_operation_from_text,
    )

    public = api.capture_local_crash_report(
        tmp_path / "public", exception_type="ValueError", message="bad value",
    )
    assert Path(public["path"]).is_file()
    build = tmp_path / "package"
    build.mkdir()
    (build / "game.pdb").write_bytes(b"symbols")
    editor = TCEditorAPI(tmp_path)
    symbols = editor.create_symbol_manifest(
        build, product_id="game", version="1.0.0", build_id="build-1",
    )
    assert symbols["symbol_count"] == 1
    assert editor.qualify_crash_reporting_runtime()["qualified"] is True

    assert native_editor_operation_from_text("capture crash report") == "native.capture_local_crash_report"
    assert native_editor_operation_from_text("create symbol manifest") == "native.create_symbol_manifest"
    assert native_editor_operation_from_text("qualify crash reporting") == "native.qualify_crash_reporting_runtime"
    assert native_editor_operation("native.qualify_crash_reporting_runtime").mutates_project is False
    assert native_editor_operation("native.capture_local_crash_report").mutates_project is True
