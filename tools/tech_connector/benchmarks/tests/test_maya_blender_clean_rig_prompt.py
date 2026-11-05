"""Regression check for the custom Maya-to-Blender rig prompt graph."""

from tech_connector.services.action_planner_service import plan_prompt_to_action_graph
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


def test_maya_blender_skeletal_fbx_is_cleaned_before_rig_build():
    prompt = (
        "Take the rig in the current Maya file, export its skeleton and mesh to "
        "C:/example/character.fbx, import that FBX into the active Blender session, "
        "and remake the official rig controls in Blender."
    )
    plan = plan_prompt_to_action_graph(prompt, ["C:/depot/tools"])
    assert classify_prompt_route(prompt).route == "pipeline_graph"
    assert plan["execution_ready"] is True
    assert [action["args"]["operation"] for action in plan["actions"]] == [
        "animation.export", "io.import_fbx", "io.clean_imported_skeletal_fbx",
        "rigging.build_control_rig_from_import",
    ]
    export, imported, cleaned, rig = plan["actions"]
    assert imported["depends_on"] == [export["id"]]
    assert cleaned["depends_on"] == [imported["id"]]
    assert rig["depends_on"] == [cleaned["id"]]
    assert rig["args"]["params"]["armatures"] == {
        "from_action": cleaned["id"], "result_path": "armatures"
    }
