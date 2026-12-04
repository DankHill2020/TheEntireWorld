from tech_connector.services.ollama_resource_service import (
    choose_project_edit_coder_profile,
)


def test_new_function_uses_complete_first_pass_budget():
    assert (
        choose_project_edit_coder_profile(
            prompt="In the current file, create a new function called set_t_pose_quadruped",
        )
        == "small"
    )


def test_small_documentation_change_stays_micro():
    assert (
        choose_project_edit_coder_profile(
            prompt="Add a docstring to the selected function",
        )
        == "micro"
    )


def test_multifile_work_remains_standard():
    assert (
        choose_project_edit_coder_profile(
            prompt="Implement this integration across multiple files",
            target_count=3,
        )
        == "standard"
    )
