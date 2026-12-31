"""A normal workstation can cover all roles without five different generators."""
from itertools import combinations

import pytest

from tech_connector.services import local_model_optimizer_service as optimizer
from tech_connector.services import ollama_service as ollama


def recommend(names, size=8):
    return optimizer.recommend_local_models(names, optimizer.LocalHardwareProfile("test GPU", size))


def test_clean_install_offers_one_default_and_one_optional_upgrade():
    policy = recommend(["nomic-embed-text:latest"])
    assert policy["missing_recommended"] == ["qwen3.5:4b"]
    assert policy["optional"] == ["qwen3.5:9b"]
    assert set(policy["active"].values()) == {"qwen3.5:4b"}
    assert not policy["secondary"]


@pytest.mark.parametrize("size", [0, 4, 6, 8, 12, 24])
def test_auto_profile_never_activates_an_uninstalled_or_third_generator(size):
    names = [*optimizer.VISUAL_MODELS, "qwen3:4b-instruct", "qwen2.5-coder:7b", "qwen3-coder:30b"]
    for count in range(1, len(names)+1):
        for installed in combinations(names, count):
            policy = recommend(installed, size)
            if policy["missing_recommended"]:
                assert not set(installed).intersection(optimizer.VISUAL_MODELS)
                continue
            active = {v for v in policy["active"].values() if v}
            assert active <= set(installed) and len(active) <= 2
            assert not policy["active"]["visual"] or policy["active"]["visual"] in optimizer.VISUAL_MODELS
            assert policy["active"]["general"] == policy["primary"]


def test_one_supported_model_can_cover_all_roles():
    for name in ("qwen3.5:4b", "qwen3.5:9b", "ministral-3:3b"):
        profile = recommend(["ollama:" + name])
        assert set(profile["active"].values()) == {name}
        assert not profile["missing_recommended"]


def test_short_tasks_and_quality_pass_share_the_same_pool(monkeypatch):
    names = ["qwen3.5:4b", "qwen2.5-coder:7b", "qwen3.5:9b", "ministral-3:3b", "qwen3:4b-instruct"]
    monkeypatch.setattr(optimizer, "_installed_hardware", lambda: optimizer.LocalHardwareProfile("GPU", 8))
    monkeypatch.setattr(ollama, "installed_ollama_models", lambda: names)
    auto = {"local_model_policy":"hardware_aware"}
    pair = ["ministral-3:3b", "qwen3.5:9b"]
    for role in ("intent", "binding", "visual"):
        assert ollama.short_task_models(role) == pair
    assert set(ollama.hardware_aware_local_models(auto).values()) == set(pair)
    assert ollama.code_model_for_profile("quality", auto) == pair[1]
    assert ollama.hardware_aware_local_models({"local_model_policy":"manual"}) == {}
    auto["custom_model_mappings"] = {"profile_quality": "user-chosen"}
    assert ollama.code_model_for_profile("quality", auto) == "user-chosen"


def test_short_visual_probe_skips_text_only_coder(monkeypatch):
    monkeypatch.setattr(optimizer, "_installed_hardware", lambda: optimizer.LocalHardwareProfile("GPU", 8))
    monkeypatch.setattr(ollama, "installed_ollama_models", lambda: ["qwen3.5:4b", "qwen2.5-coder:7b"])
    assert ollama.short_task_models("visual") == ["qwen3.5:4b"]
    assert ollama.short_task_models("binding") == ["qwen3.5:4b", "qwen2.5-coder:7b"]


def test_shipped_role_defaults_do_not_introduce_a_third_model(monkeypatch):
    from tech_connector.services import settings_service
    from tech_connector.services.llm_router_service import LLMProviderRoute, locked_model_provider_route
    configured = {"local_model_policy":"hardware_aware", "semantic_verifier_model":"qwen3.5:4b",
                  "fast_general_model":"qwen3.5:4b", "fast_code_model":"qwen3.5:4b"}
    monkeypatch.setattr(settings_service,"load_settings",lambda:configured)
    monkeypatch.setattr(optimizer,"_installed_hardware",lambda:optimizer.LocalHardwareProfile("GPU",8))
    monkeypatch.setattr(ollama,"installed_ollama_models",lambda:["ministral-3:3b","qwen3.5:4b","qwen3.5:9b"])
    assert ollama.semantic_verifier_model() == ollama.model_for_role("general") == "ministral-3:3b"
    assert ollama.model_for_role("unreal") == "qwen3.5:9b"
    with locked_model_provider_route(LLMProviderRoute("ollama","my_pinned_model")):
        assert ollama.model_for_role("code") == "my_pinned_model"
    configured["local_model_policy"] = "manual"
    assert ollama.model_for_role("unreal") == "qwen3.5:4b"
    configured["custom_model_mappings"] = {"code":"custom"}
    assert ollama.model_for_role("code") == "custom"
