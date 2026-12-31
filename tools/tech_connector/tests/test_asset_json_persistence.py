"""Asset save isolation across Garden producers and metadata sidecars."""
import json
import os
from pathlib import Path

import pytest

from tech_connector.game_engine.assets import (
    animation_asset_service as animation,
    asset_metadata_service as metadata,
    content_browser_lifecycle_service as browser,
    material_asset_service as material,
    prefab_service as prefab,
)


def test_overlapping_saves_do_not_share_staging_files(tmp_path, monkeypatch):
    dest = tmp_path / "asset.tcasset"
    dest.write_text("prior", encoding="utf-8")
    replace = os.replace
    staging = []

    def interleave(src, target):
        staging.append(Path(src))
        if len(staging) == 1:
            material._atomic_json_write(dest, payload={"revision": 2})
            assert json.loads(dest.read_text())["revision"] == 2
        replace(src, target)

    monkeypatch.setattr(os, "replace", interleave)
    animation._atomic_json_write(dest, value={"revision": 1})
    assert len(set(staging)) == 2
    assert json.loads(dest.read_text())["revision"] == 1
    assert list(tmp_path.iterdir()) == [dest]


@pytest.mark.parametrize("save", [browser._atomic_json, prefab._atomic_json_write, material._atomic_json_write])
def test_failed_replace_keeps_original_and_removes_only_own_staging(tmp_path, monkeypatch, save):
    dest = tmp_path / "existing"
    dest.write_bytes(b"original")
    other = tmp_path / ".other.tmp"
    other.write_bytes(b"unrelated")
    def fail(src, target):
        raise OSError("Device unavailable")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="Device unavailable"):
        save(dest, {"description": "stone"})
    assert dest.read_bytes() == b"original"
    assert other.read_bytes() == b"unrelated"
    assert set(tmp_path.iterdir()) == {dest, other}


def test_metadata_still_syncs_and_recovers_from_transient_lock(tmp_path, monkeypatch):
    target = tmp_path / "model"
    replace = os.replace
    calls = []
    def locked_once(src, dest):
        calls.append("replace")
        if calls.count("replace") == 1:
            raise PermissionError("temporary lock")
        replace(src, dest)
    monkeypatch.setattr(os, "replace", locked_once)
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append("sync"))
    metadata.write_asset_metadata(target, asset_id="tc.asset.scène", type_id="tc.material")
    assert calls == ["sync", "replace", "replace"]
    values = metadata.read_asset_metadata(target)
    assert values["asset_id"] == "tc.asset.scène"
    assert metadata.asset_metadata_path(target).read_text() == json.dumps(values, indent=2, sort_keys=True) + "\n"
