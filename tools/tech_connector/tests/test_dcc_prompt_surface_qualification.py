from tech_connector.game_engine.integration.dcc_prompt_surface_qualification_service import (
    operation_prompt_examples,
    qualify_dcc_prompt_surfaces,
)
from tech_connector.game_engine.integration.dcc_operation_service import (
    dcc_operation_registry,
    dcc_prompt_to_operation,
    detect_dcc_host,
)


def test_every_non_unreal_dcc_operation_has_scene_independent_prompt_grounding():
    report = qualify_dcc_prompt_surfaces()

    assert report["operation_count"] > 0
    assert report["qualified_operation_count"] == report["operation_count"], report["failures"]
    assert report["prompt_grounding_complete"] is True
    assert report["live_host_claim"] is False


def test_explicit_registered_prompts_do_not_require_a_scene():
    for host in ("maya", "blender", "houdini", "motionbuilder", "substance_painter"):
        key = next(iter(dcc_operation_registry(host)))
        for prompt in operation_prompt_examples(host, key):
            assert dcc_prompt_to_operation(host, prompt) == key


def test_new_host_aliases_are_detected():
    assert detect_dcc_host("Do this in 3ds Max") == "3dsmax"
    assert detect_dcc_host("Open it in Adobe Photoshop") == "photoshop"
    assert detect_dcc_host("Edit the image in GIMP") == "gimp"


def test_source_questions_stay_non_executable_even_when_they_name_an_operation():
    assert dcc_prompt_to_operation(
        "maya", "Which source function implements Maya Create Locator?"
    ) is None
