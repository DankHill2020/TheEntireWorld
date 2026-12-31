"""GPU mask contract checks. Set TC_MASK_GPU_BACKENDS for hardware readback runs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from tech_connector.game_engine.rendering import material_mask_gpu as gpu
from tech_connector.game_engine.rendering.material_layer_examples import layer_example
from tech_connector.game_engine.rendering.material_layers import effective_layer


def test_compiled_mask_packet_contains_animation_volume_and_painted_source():
    layer = {"mask": "field(v,u) + mix(volume_density, volume_heat, q)",
             "parameters": {"q": .4}, "state": {"source": "1-u", "resolution": 2, "initial": [0., .4, .7, 1.]},
             "animation": {"tracks": {"parameters.q": [[0., .8], [2., 0.]]}}}
    header, stride = gpu._program_rows(layer, .5)
    assert stride == 3
    rows = header[3:-1]
    assert {26, 27, 28}.issubset(rows[:, 0])
    assert np.any(np.isclose(rows[rows[:, 0] == 0, 1], .6))
    assert np.allclose(header[-1], [0., .4, .7, 1.])
    inputs = gpu._coordinates([.25, .75], .5, {"volume_density": [.8, .4], "volume_heat": .7})
    packet = gpu._packet(header, stride, inputs, 0, 2)
    assert np.allclose(packet[-4], [.8, .7, 0., 0.])
    assert np.allclose(packet[-1], [.4, .7, 0., 0.])


@pytest.mark.parametrize("payload", [
    b"", np.zeros(4, np.float32).tobytes(), np.float32([1, .25, 2, np.nan]).tobytes(),
    np.float32([1, 2., 2, .25]).tobytes(), np.float32([1, .2, 1, .3]).tobytes(),
])
def test_partial_or_invalid_gpu_readbacks_never_verify(payload):
    with pytest.raises(gpu.GpuComputeUnavailable):
        gpu._readback(payload, 2, 0)


def test_black_mask_requires_current_dispatch_stamp():
    prior = np.float32([1, 0, 2, 0]).tobytes()
    assert not gpu._readback(prior, 2, 0).any()
    with pytest.raises(gpu.GpuComputeUnavailable):
        gpu._readback(prior, 2, gpu._CHUNK)


def test_verifier_rejects_real_shape_but_wrong_result(monkeypatch):
    monkeypatch.setattr(gpu, "sample_mask_gpu", lambda *args, **kwargs: (np.zeros((5, 7)), {"backend": "stub"}))
    result = gpu.verify_material_mask_gpu({"mask": "u"}, width=7, height=5)
    assert not result["verified"]
    assert result["mismatches"] == 35


def test_device_unavailable_is_visible_before_sampling():
    with pytest.raises(ValueError, match="backend"):
        gpu.verify_material_mask_gpu({"mask": "u"}, backend="nonexistent")
    with pytest.raises(ValueError, match="finite"):
        gpu.verify_material_mask_gpu({"mask": "x"}, x=np.inf)
    with pytest.raises(ValueError, match="broadcast"):
        gpu.verify_material_mask_gpu({"mask": "v"}, width=17, y=[0., 1.])
    with pytest.raises(ValueError, match="input"):
        gpu.verify_material_mask_gpu({"mask": "u"}, mystery=1.)


def test_mask_shader_is_present_and_readable():
    from PySide6.QtGui import QShader
    assert gpu._SHADER.with_suffix("").is_file()
    shader = QShader.fromSerialized(gpu._SHADER.read_bytes())
    assert shader.isValid() and shader.stage() == QShader.ComputeStage


_BACKENDS = [s for s in os.getenv("TC_MASK_GPU_BACKENDS", "").split(",") if s]


@pytest.mark.parametrize("backend", _BACKENDS or [
    pytest.param("", marks=pytest.mark.skip(reason="Set TC_MASK_GPU_BACKENDS to test a physical adapter.")),
])
def test_physical_gpu_matches_mask_interpreter(backend):
    material = layer_example("shoreline")
    layer = effective_layer(material, material["material_layers"][-1])
    payload = dict(layer=layer, width=191, height=117, backend=backend, seconds=.7)
    env = os.environ.copy()
    if sys.platform == "win32":
        env["QT_QPA_PLATFORM"] = "windows"
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "tech_connector.game_engine.rendering.material_mask_gpu"],
        cwd=Path(__file__).resolve().parents[2], env=env, input=json.dumps(payload), text=True,
        timeout=60, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    report = json.loads(proc.stdout)
    assert report["backend"] == backend and report["device"]
    assert report["verified"] and report["mismatches"] == 0
    assert report["readback_bytes"] == 191 * 117 * 8
    assert report["maximum"] > report["minimum"]


def test_frozen_gpu_worker_rejects_invalid_paths_and_preserves_prior_results(tmp_path, monkeypatch):
    from tech_connector.services.frozen_worker_service import module_worker_command, run_requested_frozen_worker
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(gpu.tempfile, "tempdir", str(tmp_path))
    folder = tmp_path / "tc-mask-a1234567"
    folder.mkdir()
    # The invalid backend should reach the same validation as the in-process API,
    # with no Qt context or console streams in a windowed desktop executable.
    (folder / "request.json").write_text(json.dumps({"layer": {"mask": "u"}, "backend": "invalid"}))
    cmd = module_worker_command(gpu.__name__, ["--job", folder.name])
    assert cmd[1:4] == ["--tech-connector-worker", gpu.__name__, "--"]
    assert run_requested_frozen_worker(cmd[1:]) == 1
    result = folder / "result.json"
    payload = json.loads(result.read_text())
    assert payload["verified"] is False and "backend" in payload["error"]
    result.write_text("previous result")
    assert run_requested_frozen_worker(cmd[1:]) == 2
    assert result.read_text() == "previous result"
    for args in ([], ["--job", "../unrelated"], ["--job", str(folder)], ["--job", "tc-mask-not/found"]):
        assert gpu.main(args) == 2


def test_editor_package_bundles_compute_shaders_and_hlsl_compiler():
    from tech_connector.packaging.stage_package import load_manifest, matches_any
    package = Path(__file__).resolve().parents[1] / "packaging"
    script = (package / "windows" / "build_windows_package.ps1").read_text(encoding="utf8")
    assert r'"--add-binary", "$nativeShaderCompiler;tech_connector\game_engine\native\bin"' in script
    assert r'"bin\tech_connector\game_engine\native\bin\tc_bake_shaders.exe"' in script
    shader_folder = Path("tech_connector/game_engine/runtime/shaders")
    assert (str(shader_folder.as_posix()).replace("/", "\\") + r"\*.comp.qsb;") in script
    for name in ("tc_material_mask.comp.qsb", "tc_particle_integrate.comp.qsb"):
        shader = shader_folder / name
        assert (package.parents[1] / shader).is_file()
        assert 'bin\\' + shader.as_posix().replace("/", "\\") in script
        for tier in ("core", "combined"):
            rules = load_manifest()["tiers"][tier]
            assert any(Path(root) in shader.parents for root in rules["include"])
            assert not matches_any(shader.as_posix(), rules["exclude"])
