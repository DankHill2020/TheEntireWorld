"""Import gameplay animations in the editor or as a standalone command."""

import os
import sys

import unreal


def _add_tools_to_path():
    tools_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)


def import_animations_from_json(anim_dict_path):
    """Import the animation manifest and return the result from Unreal."""
    if not os.path.exists(anim_dict_path):
        unreal.log_error(f"FILE DOES NOT EXIST: {anim_dict_path}")
        return

    _add_tools_to_path()
    from unreal_tools import sequence_importer

    result = sequence_importer.import_gameplay_animations_from_json(anim_dict_path)
    unreal.log(f"Imported Animations for : {result}")
    return result


if __name__ == "__main__":
    _add_tools_to_path()
    from unreal_tools.commandlets._job import _read_arguments, _write_result

    args = _read_arguments("C:/temp/gameplay_animation_args.json")
    anim_dict_path = args.get("anim_dict_path")
    if not anim_dict_path:
        raise ValueError("Missing required argument: anim_dict_path")

    _write_result(import_animations_from_json(anim_dict_path))
