"""Unreal command-line entry point for new and retried cinematic imports."""

import os
import sys

import unreal


def _add_tools_to_path():
    tools_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)


def create_cinematic_sequence_from_json(anim_dict_path, destination_path="/Game/Cinematics"):
    """Import a cinematic sequence from its manifest inside Unreal."""
    if not os.path.exists(anim_dict_path):
        unreal.log_error(f"FILE DOES NOT EXIST: {anim_dict_path}")
        return

    _add_tools_to_path()
    from unreal_tools import sequence_importer
    sequence_path = sequence_importer.create_cinematic_sequence_from_json(anim_dict_path, destination_path=destination_path)
    unreal.log(f"Created Sequence at: {sequence_path}")
    return sequence_path


if __name__ == "__main__":
    _add_tools_to_path()
    from unreal_tools.commandlets._job import _read_arguments, _write_result

    args = _read_arguments("C:/temp/sequence_args.json")
    anim_dict_path = args.get("anim_dict_path")
    if not anim_dict_path:
        raise ValueError("Missing required argument: anim_dict_path")

    destination_path = args.get("destination_path", "/Game/Cinematics")
    if "previous_result" in args:
        from unreal_tools.sequence_importer import retry_failed_cinematic_sequence_from_json

        result = retry_failed_cinematic_sequence_from_json(
            anim_dict_path, args["previous_result"], destination_path, from_cmd=True,
        )
    else:
        result = create_cinematic_sequence_from_json(anim_dict_path, destination_path)
    _write_result(result)
