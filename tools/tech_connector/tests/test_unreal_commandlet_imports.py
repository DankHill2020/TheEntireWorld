"""Exercise the exact scripts selected by the launcher in an isolated interpreter."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from unreal_tools import unreal_subprocess as launcher


# Only the editor API is simulated. The entry points, imports, manifest
# handling and job result files all run in a fresh process without PYTHONPATH.
_EDITOR = """
import runpy
import sys
from types import ModuleType
from unittest.mock import Mock

unreal = ModuleType("unreal")
unreal.log = unreal.log_error = lambda *_: None
unreal.TopLevelAssetPath = Mock()
unreal.RigVMGraph = Mock()
unreal.RigElementType = Mock()
unreal.Vector2D = Mock()
unreal.AssetRegistryHelpers = Mock()
registry = unreal.AssetRegistryHelpers.get_asset_registry()
registry.get_assets_by_class.return_value = []
registry.get_assets_by_path.return_value = []
sys.modules["unreal"] = unreal
assert "unreal_tools" not in sys.modules
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@pytest.fixture
def run_from_outside_the_depot(tmp_path, monkeypatch):
    work = tmp_path / "project with spaces"
    work.mkdir()
    project = work / "Scene.uproject"
    project.write_text("{}", encoding="utf-8")
    manifest = work / "No entries.json"
    manifest.write_text("{}", encoding="utf-8")
    run = subprocess.run

    def run_script(command, **options):
        assert command[2] == "-run=pythonscript"
        script = command[3].removeprefix("-script=")
        args = []
        if script.startswith('"'):
            script, _, tail = script[1:].partition('"')
            args = tail.split()
        entry = Path(script).resolve(strict=True)
        assert Path(launcher.__file__).resolve().parent in entry.parents
        return run([sys.executable, "-I", "-B", "-c", _EDITOR, str(entry), *args], cwd=work, **options)

    monkeypatch.setattr(launcher, "_post_unreal", Mock(side_effect=launcher.requests.ConnectionError))
    monkeypatch.setattr(launcher.subprocess, "run", run_script)
    return str(manifest), dict(
        unreal_project_path=str(project), unreal_command_path=sys.executable, log_file_path="",
    )


def test_cinematic_retry_can_import_without_an_earlier_job(run_from_outside_the_depot):
    manifest, options = run_from_outside_the_depot
    result = launcher.run_retry_failed_cinematic_sequence(
        manifest, {"failed": []}, "/Game/Preview", **options
    )
    assert result["skipped"] == [{"id": "retry", "reason": "no_failed_entries"}]


def test_empty_retry_never_restarts_full_import(run_from_outside_the_depot):
    manifest, options = run_from_outside_the_depot
    result = launcher.run_retry_failed_cinematic_sequence(manifest, {}, "/Game/Preview", **options)
    assert result["skipped"][0]["reason"] == "no_failed_entries"


def test_cinematic_import_rejects_empty_manifest(run_from_outside_the_depot):
    manifest, options = run_from_outside_the_depot
    result = launcher.run_create_cinematic_sequence(manifest, "/Game/Preview", **options)
    assert result["failed"]


def test_gameplay_import_rejects_empty_manifest(run_from_outside_the_depot):
    manifest, options = run_from_outside_the_depot
    assert launcher.run_import_gameplay_animations(manifest, **options)["failed"]


def test_preflight_reads_the_manifest(run_from_outside_the_depot):
    manifest, options = run_from_outside_the_depot
    result = launcher.run_preflight_sequence_import(manifest, **options)
    assert result["can_import"] is False
    assert result["entries"] == []


def test_registry_scan_reads_the_script_result(run_from_outside_the_depot):
    _, options = run_from_outside_the_depot
    assert launcher.run_get_skeletons(asset_type="Skeleton", **options) == {}


def test_rig_command_reaches_real_mesh_validation(run_from_outside_the_depot):
    _, options = run_from_outside_the_depot
    with pytest.raises(RuntimeError, match="No skeletal asset was selected"):
        launcher.run_create_modular_control_rig("", "Rig", {}, **options)


def test_quadruped_still_needs_the_live_bridge(run_from_outside_the_depot):
    _, options = run_from_outside_the_depot
    with pytest.raises(RuntimeError, match="connected Unreal Editor"):
        launcher.run_create_modular_control_rig("Mesh", "Rig", {}, quadruped_mapping={"hips": "Hip"}, **options)
