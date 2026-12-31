"""Placement decisions use observed memory, never guesses from the model name."""
from types import SimpleNamespace

import pytest

from tech_connector.services import ollama_placement as policy, ollama_service
from tech_connector.services.ollama_resource_service import apply_runtime_placement


MODEL = "qwen2.5-coder:7b"
PROFILE = policy._PROFILES[MODEL]
OPTIONS = {"num_ctx": 16384, "num_predict": 640, "temperature": 0.0}


@pytest.fixture
def desktop(monkeypatch):
    desk = SimpleNamespace(free=6680, calls=[], ps=[], tags=[{"name": MODEL, "digest": PROFILE.digest}])
    monkeypatch.setattr(policy, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(policy, "_recent", {})
    monkeypatch.setattr(ollama_service, "OLLAMA_HOST", "127.0.0.1:11439")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("OLLAMA_NUM_PARALLEL", raising=False)

    def inventory(port, endpoint):
        assert port == 11439
        desk.calls.append(endpoint)
        return getattr(desk, endpoint)

    monkeypatch.setattr(policy, "_inventory", inventory)
    monkeypatch.setattr(policy, "_gpu_memory", lambda: desk.free)
    return desk


def place(**changes):
    return apply_runtime_placement(MODEL, {**OPTIONS, **changes})


def test_full_fit_includes_kv_and_headroom(desktop):
    assert place() == {**OPTIONS, "num_gpu": 29}
    desktop.free = 6591
    assert place()["num_gpu"] < 29
    desktop.free = 4334
    assert 0 < place()["num_gpu"] < 20
    desktop.free = 6650
    assert place()["num_gpu"] == 29


def test_warm_worker_preserved_without_cached_decision(desktop):
    desktop.ps = [dict(desktop.tags[0], size=5024964934, size_vram=5024964934, context_length=16384)]
    desktop.free = 1690
    assert place()["num_gpu"] == 29
    assert desktop.calls == ["ps"]
    assert "num_gpu" not in place(num_ctx=4096)
    # Another client changed the actual residency. Discard the old full-GPU decision.
    desktop.ps[0].update(size=5419711855, size_vram=3186066718)
    assert place()["num_gpu"] < 29


def test_pressure_reduces_offload_after_burst(desktop, monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 0)
    monkeypatch.setattr(policy, "time", clock)
    desktop.ps = [dict(desktop.tags[0], size=5024964934, size_vram=5024964934, context_length=16384)]
    desktop.free = 1690
    assert place()["num_gpu"] == 29
    desktop.free = 500
    clock.monotonic = lambda: 3
    assert place()["num_gpu"] < 29


def test_unknown_inventory_and_workers_use_runtime_policy(desktop):
    desktop.tags[0]["digest"] = "different"
    assert place() == OPTIONS
    desktop.ps = [desktop.tags[0]]
    assert place() == OPTIONS
    desktop.ps = [dict(desktop.tags[0], digest=PROFILE.digest, context_length=16384)]
    assert place() == OPTIONS
    desktop.ps *= 2
    assert place() == OPTIONS


def test_cannot_observe_memory_or_service(desktop, monkeypatch):
    desktop.free = None
    assert place() == OPTIONS

    def fail(*args):
        raise TimeoutError()

    monkeypatch.setattr(policy, "_inventory", fail)
    assert place() == OPTIONS


@pytest.mark.parametrize("host", ["remote:11434", "localhost:0", "localhost:90000", "[::]:1234"])
def test_non_local_or_invalid_endpoint_skips_inventory(desktop, monkeypatch, host):
    monkeypatch.setattr(ollama_service, "OLLAMA_HOST", host)
    assert place() == OPTIONS
    assert not desktop.calls


def test_overrides_and_unknown_profiles_do_not_probe(desktop, monkeypatch):
    assert apply_runtime_placement("another:7b", OPTIONS) == OPTIONS
    assert apply_runtime_placement(MODEL, OPTIONS, {"ollama_adaptive_placement": False}) == OPTIONS
    assert apply_runtime_placement(MODEL, OPTIONS, {"ollama_num_gpu": 17})["num_gpu"] == 17
    assert place(num_gpu=0)["num_gpu"] == 0
    assert "num_gpu" not in place(num_ctx=32768)
    assert "num_gpu" not in apply_runtime_placement(MODEL, {"num_predict": 1})
    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "2")
    assert place() == OPTIONS
    assert not desktop.calls


@pytest.mark.parametrize("output", [
    "NVIDIA GeForce RTX 3060 Ti, 8192, 6630\nNVIDIA GeForce RTX 3060 Ti, 8192, 7200",
    "NVIDIA GeForce RTX 3060 Ti, 8192, 9000", "NVIDIA Other, 8192, 7000", "N/A",
])
def test_unmeasured_hardware_not_tuned(monkeypatch, output):
    monkeypatch.setenv("SystemRoot", "Windows")
    monkeypatch.setattr(policy.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=output))
    assert policy._gpu_memory() is None
