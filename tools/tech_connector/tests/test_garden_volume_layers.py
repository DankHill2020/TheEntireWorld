"""Transfer controls must change the sampled appearance, never the simulation data."""
from pathlib import Path

import pytest

from tech_connector.game_engine.runtime.volume_playback import BLOB, bake, compile_volume, volume_appearance


def _bake(**controls):
    frames = [dict(step=i, time_s=float(i), volume=dict(
        shape=[2, 1, 1], size=[2, 1, 1], fields=dict(density=[i, 1 - i], temperature=[500, 300]),
    )) for i in (0, 1)]
    result = dict(domain="volume_3d", verified=True, complete=True, experiment="mix", frames=frames)
    return bake(result, channel="density", **controls)


@pytest.mark.parametrize("duration", [0, 2])
def test_transfer_follows_raw_planes_and_keeps_legacy_layout(tmp_path, duration):
    destination = tmp_path / "scene.tcruntime"
    original, raw = _bake(playback_seconds=duration)
    asset, row = compile_volume(original, {BLOB: raw}, destination)
    assert len(row.split("\t")) == 9
    appearance, same = _bake(playback_seconds=duration, transfer_layers=[
        dict(tint="#ff8000", low=.8, high=.1, opacity=.2, emission=3),
        dict(enabled=False),
        dict(channel="temperature", low=.5, high=.5),
    ])
    assert same == raw
    assert appearance["transfer_layers"][-1]["channel"] == "heat"
    updated, changed = compile_volume(appearance, {BLOB: same}, destination)
    assert updated == asset
    assert (tmp_path / asset["source"]).read_bytes() == raw
    assert changed.startswith(row + "\tTRANSFER_V1\t1\t")
    assert list(map(float, changed.split("\t")[11:])) == pytest.approx([
        0, .8, .1, 1, .21586050011, 0, .2, 3, 1, .5, .5, 1, 1, 1, 1, 0,
    ])


def test_disabling_last_layer_never_brings_back_default_palette(tmp_path):
    destination = tmp_path / "hidden.tcruntime"
    for controls in [dict(visible=False), dict(transfer_layers=[dict(enabled=False)])]:
        metadata, raw = _bake(**controls)
        _, row = compile_volume(metadata, {BLOB: raw}, destination)
        assert row.endswith("\tTRANSFER_V1\t0")


@pytest.mark.parametrize("bad", [
    dict(low=float("nan")), dict(high=1.1), dict(opacity=-.2), dict(emission=17),
    dict(channel="unknown"), dict(tint="#xx"), dict(enabled=1), dict(emit=1),
])
def test_invalid_appearance_rejected_before_publication(tmp_path, bad):
    metadata, raw = _bake()
    metadata["transfer_layers"] = [bad]
    with pytest.raises(ValueError):
        compile_volume(metadata, {BLOB: raw}, tmp_path / "invalid.tcruntime")
    assert not (tmp_path / "Assets").exists()


def test_limit_applies_to_active_transfers_only():
    volume_appearance(transfer_layers=[{}] * 16 + [dict(enabled=False)])
    with pytest.raises(ValueError, match="16"):
        volume_appearance(transfer_layers=[{}] * 17)


def test_restyle_hidden_volume_keeps_payload_through_relocation(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.runtime import scientific_simulation
    from tech_connector.game_engine.runtime.tc_player_build_service import (
        _collect_player_assets, compile_tcscene_for_runtime, validate_packaged_assets,
    )

    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Level", folder="Assets/Levels")
    spec = scientific_simulation.template("thermal_diffusion")
    graph = api.create_scientific_simulation("Conduction", spec)
    receipt = api.bake_scientific_volume(level.asset_id, graph["asset_id"], playback_seconds=2.)
    before = api.level_authoring._load(level.asset_id)[2][BLOB]
    api.set_volume_appearance(level.asset_id, visible=False, transfer_layers=[
        dict(name="Hot shell", channel="heat", low=.6, high=.9, tint="#00ffee", emission=1),
    ])
    _, _, blobs, world = api.level_authoring._load(level.asset_id)
    assert blobs[BLOB] == before
    assert world["scientific_volume"]["transfer_layers"][0]["name"] == "Hot shell"
    source = Path(receipt["path"])
    previous = source.read_bytes()
    with pytest.raises(ValueError):
        api.set_volume_appearance(level.asset_id, transfer_layers=[dict(emission=-1)])
    assert previous == source.read_bytes()
    package = tmp_path / "Package"
    manifest = package / "Content" / "main.tcruntime"
    compile_tcscene_for_runtime(receipt["path"], manifest)
    _collect_player_assets(manifest, package)
    moved = package.rename(tmp_path / "Moved")
    packaged = moved / "Content" / "main.tcruntime"
    assert "\tTRANSFER_V1\t0\t1\t0.6\t0.9\t" in packaged.read_text()
    verified = validate_packaged_assets(packaged, moved)["verified_assets"]
    assert "volume_" + receipt["sha256"] in verified
