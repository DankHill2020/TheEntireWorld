import ast
from pathlib import Path


HOST_FILES = {
    "blender": Path("blender_tools/Rigging/rigging_host_adapter.py"),
    "3ds_max": Path("max_tools/Rigging/rigging_host_adapter.py"),
    "houdini": Path("houdini_tools/Rigging/rigging_host_adapter.py"),
    "tc_graph": Path(
        "tech_connector/game_engine/integration/tc_rigging_host_adapter.py"
    ),
}

HOST_ATTRIBUTE_NAMES = {
    "blender": '["Show FK Controls"]',
    "3ds_max": "showFkControls",
    "houdini": "show_fk_controls",
    "tc_graph": "show_fk_controls",
}


def test_cross_dcc_finger_builders_expose_fk_visibility_switches():
    for host, path in HOST_FILES.items():
        source = path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(path))
        assert "_setup_fk_finger_control_visibility" in source, host
        assert "Show FK Controls" in source, host
        assert HOST_ATTRIBUTE_NAMES[host] in source, host
        assert "finger_fk" in source, host


def test_cross_dcc_fk_controls_default_hidden_without_hiding_ik_controls():
    blender = HOST_FILES["blender"].read_text(encoding="utf-8")
    max_source = HOST_FILES["3ds_max"].read_text(encoding="utf-8")
    houdini = HOST_FILES["houdini"].read_text(encoding="utf-8")
    tc_graph = HOST_FILES["tc_graph"].read_text(encoding="utf-8")

    assert 'driver.expression = "not show_fk"' in blender
    assert "switchControl.showFkControls then 1.0 else 0.0" in max_source
    assert "control.setDisplayFlag(False)" in houdini
    assert 'attributes["visibility"] = False' in tc_graph


