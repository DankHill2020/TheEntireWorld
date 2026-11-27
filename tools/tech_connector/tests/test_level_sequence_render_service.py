from pathlib import Path
from types import SimpleNamespace
import struct
import subprocess

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.level_sequence_render_service import LevelSequenceRenderService


def _write_bmp(path: Path, width: int, height: int) -> None:
    row_size = (width * 3 + 3) & ~3
    pixels = bytes((40, 90, 160)) * width + bytes(row_size - width * 3)
    payload = pixels * height
    header = bytearray(54)
    header[:2] = b"BM"
    struct.pack_into("<I", header, 2, 54 + len(payload))
    struct.pack_into("<I", header, 10, 54)
    struct.pack_into("<I", header, 14, 40)
    struct.pack_into("<ii", header, 18, width, height)
    struct.pack_into("<HH", header, 26, 1, 24)
    struct.pack_into("<I", header, 34, len(payload))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(header) + payload)


def test_native_level_sequence_render_executes_renderer_and_commits_validated_frames(tmp_path, monkeypatch):
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(tmp_path, database=database)
    sequence = api.create_level_sequence("RenderProof", duration_frames=3, fps=30)
    scene = tmp_path / "proof.tcscene"
    scene.write_text("{\"schema\":\"tech_connector.scene.v1\",\"entities\":[]}", encoding="utf-8")

    def fake_build(_scene, output, **_kwargs):
        package = Path(output)
        manifest = package / "Content" / "main.tcruntime"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("TCRUNTIME\t1\nSCENEID\tproof\n", encoding="utf-8")
        executable = package / "TCPlayer.exe"
        executable.write_bytes(b"player")
        return SimpleNamespace(player_executable=executable, runtime_manifest=manifest)

    calls = []
    def fake_run(command, **_kwargs):
        calls.append(command)
        width = int(command[command.index("--window-width") + 1])
        height = int(command[command.index("--window-height") + 1])
        _write_bmp(Path(command[command.index("--screenshot") + 1]), width, height)
        return subprocess.CompletedProcess(command, 0, "TC_PLAYER_OK", "")

    monkeypatch.setattr(
        "tech_connector.game_engine.runtime.level_sequence_render_service.build_windows_player",
        fake_build,
    )
    result = LevelSequenceRenderService(tmp_path, database, runner=fake_run).render(
        sequence.asset_id, tmp_path / "Renders", scene_path=scene,
        resolution=[320, 240], timeout_seconds=5,
    )

    assert result["status"] == "completed"
    assert result["real_frames"] is True
    assert result["frame_count"] == 3
    assert len(calls) == 3
    assert all(Path(row["path"]).is_file() and len(row["sha256"]) == 64 for row in result["frames"])
    assert Path(result["manifest"]).is_file()

    with pytest.raises(FileExistsError):
        LevelSequenceRenderService(tmp_path, database, runner=fake_run).render(
            sequence.asset_id, tmp_path / "Renders", scene_path=scene,
            resolution=[320, 240], timeout_seconds=5,
        )
