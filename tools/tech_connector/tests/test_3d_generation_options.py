"""A resource estimate never authorizes a model operation or adds a dependency."""
from types import SimpleNamespace
import json
import sys

import pytest

from tech_connector.services import local_model_optimizer_service as local


def fake_memory(monkeypatch, outputs, ram=9000):
    def run(command, **options):
        assert "nvidia-smi" in str(command[0])
        assert options["timeout"] <= 2
        result = outputs.pop(0)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(stdout=result)

    monkeypatch.setattr(local.subprocess, "run", run)
    monkeypatch.setattr(local, "_free_system_ram_mib", lambda: ram)


def test_live_memory_is_rechecked_and_stages_are_independent(monkeypatch):
    fake_memory(monkeypatch, ["A, 24576, 300", "A, 24576, 22000"])
    first = local.inspect_3d_generation_options()
    assert first["stages"]["shape"]["vram_status"] == "busy"
    next_check = local.inspect_3d_generation_options()
    assert next_check["stages"]["texture"]["vram_status"] == "meets_estimate"
    assert next_check["stages"]["combined"]["vram_status"] == "insufficient_capacity"
    assert not next_check["available"]


@pytest.mark.parametrize("output", [FileNotFoundError(), local.subprocess.TimeoutExpired("gpu", 1),
                                    "", "A, 8192, 9001", "A, N/A, 8192"])
def test_unavailable_telemetry_is_unknown(monkeypatch, output):
    fake_memory(monkeypatch, [output], None)
    report = local.inspect_3d_generation_options()
    assert report["ram_status"] == "unknown"
    assert report["total_vram_mib"] is None
    assert report["stages"]["shape"]["vram_status"] == "unknown"
    assert not report["available"] and report["alternatives"]
    json.dumps(report, allow_nan=False)


def test_use_one_device_and_surface_memory_pressure(monkeypatch):
    fake_memory(monkeypatch, ["A, 8192, 8000\nB, 8192, 8100"], 230)
    report = local.inspect_3d_generation_options()
    assert report["ram_status"] == "low"
    assert report["gpu_name"] == "B"
    assert report["stages"]["shape"]["vram_status"] == "insufficient_capacity"


def test_visible_packages_do_not_imply_permission_or_a_working_provider(monkeypatch, tmp_path):
    for name in ("hy3dshape", "textureGenPipeline"):
        (tmp_path / (name + ".py")).write_text("raise AssertionError('module executed')")
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(tmp_path))
    fake_memory(monkeypatch, ["A, 49152, 48000"])
    report = local.inspect_3d_generation_options()
    assert all(report["installed_support"]["module_visibility"].values())
    assert not report["installed_support"]["executor"]
    assert report["policy"]["license_review_required"]
    assert not report["available"]
    assert report["stages"]["combined"]["vram_status"] == "meets_estimate"
    assert "hy3dshape" not in sys.modules and "textureGenPipeline" not in sys.modules
