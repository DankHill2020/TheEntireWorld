"""Discover a contained Emscripten SDK without claiming browser qualification."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any, Mapping

from tech_connector.game_engine.runtime.android_toolchain_service import discover_android_toolchain


def _absolute(value: str | Path) -> Path:
    return Path(os.path.abspath(os.path.expanduser(str(value))))


def discover_emscripten_toolchain(
    *, environment: Mapping[str, str] | None = None,
    emsdk_root: str | Path | None = None,
) -> dict[str, Any]:
    values = dict(os.environ if environment is None else environment)
    workspace = Path(__file__).resolve().parents[3]
    candidates: list[Path] = []
    if emsdk_root:
        candidates.append(_absolute(emsdk_root))
    for key in ("EMSDK", "EMSDK_ROOT"):
        if values.get(key):
            candidates.append(_absolute(values[key]))
    candidates.append(workspace / ".tech_connector" / "tools" / "emsdk")
    root = next((candidate for candidate in dict.fromkeys(candidates) if candidate.is_dir()), None)
    if root is None:
        return {
            "available": False, "emsdk_root": "", "emcmake": "", "em_config": "",
            "python": "", "node": "", "cmake": "", "ninja": "",
            "reason": "An activated Emscripten SDK was not found.",
        }
    emscripten = root / "upstream" / "emscripten"
    emcmake = emscripten / "emcmake.py"
    config = root / ".emscripten"
    python_name = "python.exe" if os.name == "nt" else "python3"
    python_candidates = sorted((root / "python").glob(f"*/{python_name}"), reverse=True)
    node_name = "node.exe" if os.name == "nt" else "bin/node"
    node_candidates = sorted((root / "node").glob(f"*/{node_name}"), reverse=True)
    cmake = shutil.which("cmake", path=values.get("PATH")) or ""
    ninja = shutil.which("ninja", path=values.get("PATH")) or ""
    if not ninja:
        ninja = str(discover_android_toolchain(environment=values).get("ninja") or "")
    python = python_candidates[0] if python_candidates else None
    node = node_candidates[0] if node_candidates else None
    available = bool(
        emcmake.is_file() and config.is_file() and python and python.is_file()
        and node and node.is_file() and cmake and ninja
    )
    return {
        "available": available,
        "emsdk_root": str(root), "emscripten_root": str(emscripten),
        "emcmake": str(emcmake), "em_config": str(config),
        "python": str(python or ""), "node": str(node or ""),
        "cmake": str(cmake), "ninja": str(ninja),
        "version": "7.0.1" if available else "",
        "reason": "" if available else "Emscripten requires its Python, Node, CMake, Ninja, and activation config.",
    }


__all__ = ["discover_emscripten_toolchain"]
