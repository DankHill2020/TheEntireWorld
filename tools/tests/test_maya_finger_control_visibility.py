import ast
from pathlib import Path
from types import SimpleNamespace


CORE_PATH = Path(r"C:\depot\tools\maya_tools\Rigging\create_rig_core.py")


def _load_visibility_helper(fake_cmds, connections):
    tree = ast.parse(CORE_PATH.read_text(encoding="utf-8"))
    helper = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_setup_fk_finger_control_visibility"
    )
    namespace = {
        "cmds": fake_cmds,
        "_connect_attr_once": lambda source, destination, force=False: connections.append(
            (source, destination, force)
        ),
    }
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(CORE_PATH), "exec"), namespace)
    return namespace[helper.name]


def test_fk_finger_shapes_are_hidden_by_default_from_hand_switch():
    added = []
    set_values = []
    connections = []
    attributes = set()

    def add_attr(node, **kwargs):
        added.append((node, kwargs))
        attributes.add((node, kwargs["longName"]))

    fake_cmds = SimpleNamespace(
        objExists=lambda node: node in {
            "l_hand_switch_ctrl",
            "l_thumb_01_ctrl",
            "l_index_01_ctrl",
        },
        attributeQuery=lambda attr, node, exists: (node, attr) in attributes,
        addAttr=add_attr,
        setAttr=lambda plug, **kwargs: set_values.append((plug, kwargs)),
        listRelatives=lambda ctrl, **kwargs: [ctrl + "Shape"],
    )
    setup_visibility = _load_visibility_helper(fake_cmds, connections)

    result = setup_visibility({
        "l_thumb": {"fk_ctrls": [{"ctrl": "l_thumb_01_ctrl"}]},
        "l_index": {"fk_ctrls": [{"ctrl": "l_index_01_ctrl"}]},
    })

    assert result == {"l": "l_hand_switch_ctrl.showFkControls"}
    assert added == [(
        "l_hand_switch_ctrl",
        {
            "longName": "showFkControls",
            "niceName": "Show FK Controls",
            "attributeType": "bool",
            "defaultValue": False,
            "keyable": True,
        },
    )]
    assert set_values == [("l_hand_switch_ctrl.showFkControls", {"keyable": True})]
    assert connections == [
        (
            "l_hand_switch_ctrl.showFkControls",
            "l_thumb_01_ctrlShape.visibility",
            True,
        ),
        (
            "l_hand_switch_ctrl.showFkControls",
            "l_index_01_ctrlShape.visibility",
            True,
        ),
    ]


