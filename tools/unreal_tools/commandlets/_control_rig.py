"""Build a modular FK rig when the live editor is unavailable."""

import sys
from pathlib import Path


def _build_rig():
    tools_dir = str(Path(__file__).resolve().parents[2])
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)

    from unreal_tools.commandlets._job import _read_arguments, _write_result
    from unreal_tools.control_rig import build_modular_fk_control_rig

    args = _read_arguments()
    rig = build_modular_fk_control_rig(args["skeletal_mesh_name"], args["rig_name"], args["joint_map"])
    _write_result({"rig_path": rig.get_path_name()})


if __name__ == "__main__":
    _build_rig()
