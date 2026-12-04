from copy import deepcopy

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.effect_asset_service import (
    MODULE_LIBRARY, compile_effect_payload, effect_system_defaults,
)
from tech_connector.game_engine.authoring.ai_fx_creation_service import (
    apply_fx_proposal, effect_fingerprint, propose_fx_from_prompt, undo_fx_proposal,
)


def test_explosion_prompt_builds_only_native_valid_modules_and_does_not_mutate_source():
    source = effect_system_defaults(preset="sparks")
    before = deepcopy(source)
    proposal = propose_fx_from_prompt(
        "Create a massive one-shot blue explosion with bouncing collision",
        existing=source, quality="high",
    )

    assert source == before
    assert proposal["safe_to_apply"] is True
    assert proposal["preset_basis"] == "explosion"
    assert len(proposal["properties"]["emitters"]) >= 3
    assert proposal["cost"]["status"] != "over_budget"
    for emitter in proposal["properties"]["emitters"]:
        for module in emitter["modules"]:
            assert module["type"] in MODULE_LIBRARY
            assert module["phase"] in MODULE_LIBRARY[module["type"]][0]
    compile_effect_payload(proposal["properties"], platform="desktop", quality="high")


def test_edit_language_preserves_graph_and_applies_color_duration_and_loop():
    source = effect_system_defaults(preset="magic_ribbons")
    proposal = propose_fx_from_prompt(
        "Make this effect purple, more subtle, looping, and lasting for 8 seconds",
        existing=source,
    )

    assert len(proposal["properties"]["emitters"]) == len(source["emitters"])
    assert proposal["properties"]["duration"] == pytest.approx(8.0)
    assert proposal["properties"]["loop"] is True
    assert all(row["loop"] for row in proposal["properties"]["emitters"])
    assert proposal["properties"]["emitters"][0]["capacity"] < source["emitters"][0]["capacity"]


def test_mobile_prompt_replaces_expensive_volume_renderers_and_stays_in_budget():
    proposal = propose_fx_from_prompt(
        "Dense cinematic fog for mobile", platform="mobile", quality="mobile",
    )

    assert proposal["safe_to_apply"] is True
    assert proposal["cost"]["status"] != "over_budget"
    assert all(
        renderer["type"] not in {"volume", "volume_sprite", "metaball"}
        for emitter in proposal["properties"]["emitters"]
        for renderer in emitter["renderers"]
    )


def test_apply_rejects_stale_preview_and_undo_protects_newer_edits(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset_id = api.create_effect_system("FX_AI_Test").asset_id
    service = api.effects
    original = service.properties(asset_id)
    proposal = propose_fx_from_prompt("a gold shield impact", existing=original)

    service.update(asset_id, {"duration": 9.0})
    with pytest.raises(RuntimeError, match="changed after this preview"):
        apply_fx_proposal(service, asset_id, proposal)

    proposal = propose_fx_from_prompt("a gold shield impact", existing=service.properties(asset_id))
    receipt = apply_fx_proposal(service, asset_id, proposal)
    assert effect_fingerprint(service.properties(asset_id)) == receipt["after_fingerprint"]

    service.update(asset_id, {"duration": 7.0})
    with pytest.raises(RuntimeError, match="newer edits"):
        undo_fx_proposal(service, asset_id, receipt)


def test_editor_api_previews_applies_and_undoes_exact_properties(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset_id = api.create_effect_system("FX_API_Test").asset_id
    before = api.effect_properties(asset_id)

    proposal = api.preview_ai_effect(asset_id, "one-shot cyan portal with collision")
    receipt = api.apply_ai_effect(asset_id, proposal)
    assert api.effect_properties(asset_id) == proposal["properties"]
    restored = api.undo_ai_effect(asset_id, receipt)
    assert restored == before


def test_create_ai_effect_returns_normal_editable_asset(tmp_path):
    api = TCEditorAPI(tmp_path)
    result = api.create_ai_effect("FX_Storm", "a looping electrical storm", quality="medium")

    assert result["proposal"]["safe_to_apply"] is True
    properties = api.effect_properties(result["asset_id"])
    assert properties["emitters"]
    assert api.validate_effect_system(result["asset_id"], quality="medium") == []
