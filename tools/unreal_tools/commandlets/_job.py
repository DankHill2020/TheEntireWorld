"""Read a single Unreal Editor command and return its result to the caller."""

import json
import os
from pathlib import Path


def _read_arguments(default_path=""):
    path = os.environ.get("TC_SEQUENCE_ARGS_PATH", default_path)
    if not path or not Path(path).is_file():
        raise ValueError(f"Missing command arguments at {path or 'TC_SEQUENCE_ARGS_PATH'}")
    with open(path, encoding="utf-8-sig") as source:
        arguments = json.load(source)
    if not isinstance(arguments, dict):
        raise ValueError("Unreal command arguments must be a JSON object.")
    return arguments


def _write_result(result):
    destination = os.environ.get("TC_SEQUENCE_RESULT_PATH")
    if destination:
        with open(destination, "w", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, default=str)
