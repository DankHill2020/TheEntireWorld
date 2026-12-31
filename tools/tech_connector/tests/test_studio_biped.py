"""Read-only studio rig extraction and graph validation without Maya or its plug-ins."""

from pathlib import Path
import re

import numpy as np
import pytest

from tech_connector.game_engine.authoring import tc_rig_template_service as template
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph


def test_studio_template_evaluates_authored_channels_without_executing_scripts(tmp_path):
    from tech_connector.game_engine.authoring.studio_biped import load_studio_biped

    source = tmp_path / "synthetic.ma"
    source.write_text(
        'currentUnit -l centimeter -a degree -t film;\n'
        'createNode joint -n "origin";\n'
        '    setAttr ".t" -type "double3" 2 1 4;\n'
        '    setAttr ".jo" -type "double3" 0 0 90;\n'
        'createNode joint -n "pelvis" -p "origin";\n'
        '    setAttr ".t" -type "double3" 8 0 0;\n'
        '    setAttr ".bps" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 500 0 0 1;\n'
        'createNode script -n "untrusted";\n'
        '    setAttr ".b" -type "string" "ignored";\n', encoding="ascii")
    value = load_studio_biped(source)
    joint = value["joints"][1]
    assert joint["slot"] == "Hips"
    np.testing.assert_allclose(joint["world_position"], [2, 9, 4], atol=1e-7)
    assert value["source_metadata"]["different_bind_joints"] == ["pelvis"]
    assert "untrusted" not in str(value)


@pytest.mark.parametrize("fault", [
    'setAttr ".s" -type "double3" 2 1 1;', 'setAttr ".ro" 3;',
    'setAttr ".t" -type "double3" 2 nan 1;', 'createNode joint -n "origin";',
    'createNode joint -n "head1" -p "unknown";', 'setAttr ".tx" 9;',
])
def test_unsupported_maya_transforms_fail_explicitly(tmp_path, fault):
    source = tmp_path / "broken.ma"
    source.write_text('currentUnit -l centimeter -a degree -t film;\n'
                      'createNode joint -n "origin";\n'
                      'setAttr ".t" -type "double3" 1 0 0;\n' + fault + '\n')
    with pytest.raises(ValueError):
        template.load_tc_rig_template(source)


def test_local_studio_rig_preserves_every_joint_and_hik_slots():
    from tech_connector.game_engine.authoring.studio_biped import DEFAULT_STUDIO_BIPED_TEMPLATE

    path = Path(DEFAULT_STUDIO_BIPED_TEMPLATE)
    if not path.is_file():
        pytest.skip("Studio Maya template is local ArtSource content.")
    ids = re.findall(r'^createNode joint -n "([^"]+)"', path.read_text(encoding="cp1252"), re.M)
    rows = template.expanded_tc_rig_template_joints(path)
    assert [row["id"] for row in rows] == ids
    assert len(rows) == 292
    graph = EditableRigGraph()
    result = template.instantiate_tc_rig_template(graph, template_path=path, namespace="Actor")
    assert result["root_joints"] == ["Actor:origin", "Actor:l_heel_RFL", "Actor:r_heel_RFL"]
    assert result["joint_map"]["LeftHand"] == "Actor:l_hand"
    assert result["joint_map"]["RightHandIndex1"] == "Actor:r_index_02"
    assert result["joint_map"]["LeftToeBase"] == "Actor:l_toe"
    assert result["face_slots"]["LeftEye"] == "Actor:l_eye"
    assert result["finger_joint_count"] == 48
    assert result["roll_joint_count"] == 30
    world = graph.evaluate_local().world_matrices
    for row in rows:
        np.testing.assert_allclose(world["Actor:" + row["id"]][12:15], row["world_position"], atol=1e-6)
    for side in ("l", "r"):
        ankle = world["Actor:" + side + "_ankle"][12:15]
        reverse = world["Actor:" + side + "_ankle_RFL"][12:15]
        np.testing.assert_allclose(ankle, reverse, atol=0.01)
