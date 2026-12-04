from __future__ import annotations

import hashlib
import gc
import tracemalloc

from tech_connector.game_engine.assets import default_character_service as service


def test_bundled_character_uses_verified_dcc_free_native_cache(monkeypatch) -> None:
    service._cached_default_character_native.cache_clear()
    manifest = service.load_default_character_manifest()
    cache = dict(manifest["native_cache"])
    cache_path = service.default_character_directory() / cache["file"]

    assert cache_path.is_file()
    assert hashlib.sha256(cache_path.read_bytes()).hexdigest() == cache["sha256"]

    def unexpected_dcc_import(*_args, **_kwargs):
        raise AssertionError("The bundled character must not launch Blender during normal loading")

    service._cached_default_character_native.cache_clear()
    monkeypatch.setattr(service, "import_native_fbx", unexpected_dcc_import)
    receipt = service.qualify_default_character()

    assert receipt["ready_for_runtime"] is True
    assert receipt["native_cache_used"] is True
    assert receipt["native_cache_bytes"] == cache_path.stat().st_size
    assert receipt["native_buffer_bytes"] < 20 * 1024 * 1024
    assert 0.0 < receipt["native_cache_compression_ratio"] < 0.5

    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    assert api.qualify_default_character()["native_cache_used"] is True
    assert TCEditorAPI.qualify_default_character()["native_cache_used"] is True
    cache_info = service._cached_default_character_native.cache_info()
    assert cache_info.currsize == 1
    assert cache_info.maxsize == 1
    assert cache_info.hits >= 2
    assert receipt["joint_count"] == 241


def test_bundled_character_cache_rejects_wrong_source_digest() -> None:
    manifest = service.load_default_character_manifest()
    source = service.default_character_directory() / manifest["source"]
    cache_path = service.default_character_directory() / manifest["native_cache"]["file"]

    try:
        service._read_default_character_native_cache(
            source, "0" * 64, cache_path, manifest["native_cache"]["sha256"],
        )
    except ValueError as exc:
        assert "another source FBX" in str(exc)
    else:  # pragma: no cover - fail-closed integrity guard.
        raise AssertionError("A stale character cache was accepted")


def test_native_cache_decoder_bounds_transient_memory() -> None:
    manifest = service.load_default_character_manifest()
    directory = service.default_character_directory()
    tracemalloc.start()
    native = service._read_default_character_native_cache(
        directory / manifest["source"], manifest["sha256"],
        directory / manifest["native_cache"]["file"],
        manifest["native_cache"]["sha256"],
    )
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert len(native.floats) == 1_770_453
    assert len(native.integers) == 1_567_302
    assert peak < 24 * 1024 * 1024
    del native
    gc.collect()
