"""UnrealEditor-Cmd entry point for Sequence import dry runs."""

import os
import sys

import unreal


def main():
    tools_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from unreal_tools.commandlets._job import _read_arguments, _write_result
    from unreal_tools.sequence_importer import preflight_sequence_import_from_json

    args = _read_arguments()
    result = preflight_sequence_import_from_json(
        args.get("anim_dict_path"), mode=args.get("mode", "gameplay"),
        destination_path=args.get("destination_path", "/Game/Animations"),
    )
    unreal.log("Sequence preflight: {}".format(result))
    _write_result(result)
    return result


if __name__ == "__main__":
    main()
