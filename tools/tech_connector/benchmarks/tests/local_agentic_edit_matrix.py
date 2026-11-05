"""Fresh, isolated local edit tasks across six Tech Connector surfaces.

The edited files are disposable fixtures. Hidden checks run after preview.
This is a coding-loop test, not proof of live DCC behavior.
"""

from __future__ import annotations

import argparse
import json

from tech_connector.benchmarks.code_agent import focused_lane_smoke as lane


CASES = (
    (
        "blender_export_roots", "blender_tools/export_roots.py",
        "def export_root_names(objects):\n    return [obj.name for obj in objects]\n",
        "In blender_tools/export_roots.py, return names of selected MESH objects "
        "that have no parent, preserving order. Ignore unselected meshes and "
        "selected child meshes. Add focused unittest proof in "
        "blender_tools/test_export_roots.py with fake objects.",
    ),
    (
        "maya_joint_namespace", "maya_tools/joint_names.py",
        "def short_joint_name(name):\n    return name\n",
        "In maya_tools/joint_names.py, make short_joint_name return the final "
        "DAG segment without its namespace. For example, "
        "'|rig:root|char:spine' becomes 'spine'. Empty final names must raise "
        "ValueError. Add unittest proof in maya_tools/test_joint_names.py.",
    ),
    (
        "unreal_import_destination", "unreal_tools/import_destination.py",
        "def import_destination(folder, asset_name):\n    return folder + '/' + asset_name\n",
        "In unreal_tools/import_destination.py, build an Unreal /Game asset "
        "destination from a relative or /Game folder and an asset name. "
        "Normalize Windows separators, avoid duplicate /Game, strip outer "
        "slashes, and reject empty asset names with ValueError. Add unittest "
        "proof in unreal_tools/test_import_destination.py.",
    ),
    (
        "motionbuilder_take_interval", "motionbuilder_tools/take_interval.py",
        "def take_duration_frames(start, end):\n    return end - start\n",
        "In motionbuilder_tools/take_interval.py, return the inclusive frame "
        "count for start and end. Reject bool, noninteger bounds, and end "
        "before start with ValueError. Add unittest proof in "
        "motionbuilder_tools/test_take_interval.py.",
    ),
    (
        "painter_enabled_channels", "substance_painter_tools/channels.py",
        "def enabled_channel_names(channels):\n    return [c.name for c in channels]\n",
        "In substance_painter_tools/channels.py, return names of enabled "
        "channels once each, preserving first enabled spelling and order. "
        "Ignore disabled channels; treat duplicate names case-insensitively. "
        "Add unittest proof with local fake channel objects in "
        "substance_painter_tools/test_channels.py.",
    ),
    (
        "connector_stage_order", "tech_connector/services/stage_order.py",
        "def ordered_stage_ids(stages):\n    return list(stages)\n",
        "In tech_connector/services/stage_order.py, return stage IDs sorted "
        "by each stage's integer 'order' field, preserving original order "
        "for ties. Each stage is a mapping with 'id' and 'order'. Reject "
        "boolean order values with ValueError. Add unittest proof in "
        "tech_connector/services/test_stage_order.py.",
    ),
)

HIDDEN_CHECKS = {
    "blender_export_roots": """from blender_tools.export_roots import export_root_names
class Obj:
    def __init__(self, name, kind, selected, parent=None):
        self.name, self.type, self.selected, self.parent = name, kind, selected, parent
    def select_get(self):
        return self.selected
items = [Obj('A', 'MESH', True), Obj('B', 'MESH', False),
         Obj('C', 'MESH', True, 'A'), Obj('D', 'LIGHT', True),
         Obj('E', 'MESH', True)]
assert export_root_names(items) == ['A', 'E']
assert export_root_names([]) == []
""",
    "maya_joint_namespace": """from maya_tools.joint_names import short_joint_name
assert short_joint_name('|rig:root|char:spine') == 'spine'
assert short_joint_name('root|arm') == 'arm'
assert short_joint_name('char:leg') == 'leg'
for bad in ('', '|', 'root|'):
    try: short_joint_name(bad)
    except ValueError: pass
    else: raise AssertionError('empty final name accepted')
""",
    "unreal_import_destination": """from unreal_tools.import_destination import import_destination
assert import_destination('Props\\Crates', 'Box') == '/Game/Props/Crates/Box'
assert import_destination('/Game/Props/', 'Box') == '/Game/Props/Box'
assert import_destination('Game/Props', 'Box') == '/Game/Props/Box'
try: import_destination('Props', '  ')
except ValueError: pass
else: raise AssertionError('empty asset name accepted')
""",
    "motionbuilder_take_interval": """from motionbuilder_tools.take_interval import take_duration_frames
assert take_duration_frames(1, 1) == 1
assert take_duration_frames(0, 23) == 24
for pair in ((True, 2), (1, False), (1.5, 3), (4, 2)):
    try: take_duration_frames(*pair)
    except ValueError: pass
    else: raise AssertionError('invalid interval accepted')
""",
    "painter_enabled_channels": """from substance_painter_tools.channels import enabled_channel_names
class Channel:
    def __init__(self, name, enabled):
        self.name, self.enabled = name, enabled
items = [Channel('BaseColor', False), Channel('basecolor', True),
         Channel('BASECOLOR', True), Channel('Roughness', True)]
assert enabled_channel_names(items) == ['basecolor', 'Roughness']
assert enabled_channel_names([]) == []
""",
    "connector_stage_order": """from tech_connector.services.stage_order import ordered_stage_ids
stages = [{'id': 'b', 'order': 2}, {'id': 'a', 'order': 1},
          {'id': 'c', 'order': 2}]
assert ordered_stage_ids(stages) == ['a', 'b', 'c']
try: ordered_stage_ids([{'id': 'bad', 'order': True}])
except ValueError: pass
else: raise AssertionError('bool order accepted')
""",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", nargs="?", default="ollama:qwen2.5-coder:7b")
    parser.add_argument("--case", default="")
    args = parser.parse_args()
    lane.CASES = CASES
    lane._HIDDEN_CHECKS = HIDDEN_CHECKS
    for row in lane.run(args.model, args.case):
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
