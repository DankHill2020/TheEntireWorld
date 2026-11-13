from __future__ import annotations

from maya_tools.Rigging.hierarchy_utils import parent_if_needed


class _FakeCmds:
    def __init__(self, current_parent: str | None, desired_long: str):
        self.current_parent = current_parent
        self.desired_long = desired_long
        self.parent_calls = []

    def listRelatives(self, _child, **_kwargs):
        return [self.current_parent] if self.current_parent else []

    def ls(self, _parent, **_kwargs):
        return [self.desired_long]

    def parent(self, child, parent, **kwargs):
        self.parent_calls.append((child, parent, kwargs))


def test_parent_if_needed_skips_an_already_correct_full_path():
    cmds = _FakeCmds("|rig|l_knee_driver", "|rig|l_knee_driver")

    changed = parent_if_needed(cmds, "l_knee_twist1_ctrl_pad", "l_knee_driver")

    assert changed is False
    assert cmds.parent_calls == []


def test_parent_if_needed_accepts_short_name_results_from_host_wrappers():
    cmds = _FakeCmds("l_knee_driver", "|rig|l_knee_driver")

    changed = parent_if_needed(cmds, "l_knee_twist1_ctrl_pad", "l_knee_driver")

    assert changed is False
    assert cmds.parent_calls == []


def test_parent_if_needed_reparents_a_nested_twist_pad():
    cmds = _FakeCmds("|rig|l_knee_twist1_ctrl", "|rig|l_knee_driver")

    changed = parent_if_needed(cmds, "l_knee_twist2_ctrl_pad", "l_knee_driver")

    assert changed is True
    assert cmds.parent_calls == [
        ("l_knee_twist2_ctrl_pad", "l_knee_driver", {"absolute": True})
    ]
