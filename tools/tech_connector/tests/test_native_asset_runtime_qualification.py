from __future__ import annotations

import json

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration.native_asset_runtime_qualification_service import (
    NATIVE_ASSET_RUNTIME_QUALIFICATION_SCHEMA,
    qualify_native_asset_runtime,
)


def test_native_asset_runtime_qualification_executes_foundations(tmp_path):
    receipt = qualify_native_asset_runtime(tmp_path / "receipt")

    assert receipt["schema"] == NATIVE_ASSET_RUNTIME_QUALIFICATION_SCHEMA
    assert receipt["status"] == "passed"
    assert receipt["qualified_capabilities"] == [
        "media_image_codec",
        "audio_pcm_dsp",
        "geometry_streaming",
    ]

    media = receipt["checks"]["media_image_codec"]
    assert media["status"] == "passed"
    assert media["frames"] == 8

    audio = receipt["checks"]["audio_pcm_dsp"]
    assert audio["status"] == "passed"
    assert audio["sample_rate"] == 48_000
    assert audio["output_rms"] > audio["input_rms"]

    geometry = receipt["checks"]["geometry_streaming"]
    assert geometry["status"] == "passed"
    assert geometry["point_cloud"]["points"] == 250_000
    assert geometry["point_cloud"]["chunks"] == 5
    assert geometry["heightfield"]["normal_length_mean"] == 1.0
    assert geometry["volume"]["surface_band_voxels"] > 0

    report = json.loads((tmp_path / "receipt" / "native_asset_runtime_qualification.json").read_text())
    assert report["schema"] == NATIVE_ASSET_RUNTIME_QUALIFICATION_SCHEMA
    assert report["status"] == "passed"


def test_external_backends_are_not_inferred_from_discovery(tmp_path):
    receipt = qualify_native_asset_runtime(tmp_path / "receipt")

    assert receipt["backend_inventory"]
    assert all(
        backend["status"] == "not_run"
        for backend in receipt["backend_inventory"].values()
    )
    assert "remain not_run" in receipt["qualification_boundary"]


def test_editor_api_exposes_native_asset_qualification(tmp_path):
    editor = open_editor_api(tmp_path / "project")

    assert "qualify_native_asset_runtime" in editor.capability_contract()["launch_operations"]
    receipt = editor.qualify_native_asset_runtime(output_dir=tmp_path / "api-receipt")
    assert receipt["status"] == "passed"
