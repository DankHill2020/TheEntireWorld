"""Discover an Android NDK toolchain without claiming device qualification."""

from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import shutil
from typing import Any, Mapping


def _version_key(path: Path) -> tuple[int, ...]:
    values = tuple(int(value) for value in re.findall(r"\d+", path.name))
    return values or (0,)


def _absolute(path: str | Path) -> Path:
    """Normalize a candidate without requiring permission to resolve its parents."""
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def _candidate_sdk_roots(environment: Mapping[str, str] | None = None) -> tuple[Path, ...]:
    values = dict(os.environ if environment is None else environment)
    candidates: list[Path] = []
    for key in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if values.get(key):
            candidates.append(Path(values[key]).expanduser())
    local_app_data = values.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Android" / "Sdk")
    home = Path(values.get("USERPROFILE") or values.get("HOME") or str(Path.home())).expanduser()
    candidates.extend((home / "AppData" / "Local" / "Android" / "Sdk", home / "Android" / "Sdk"))
    if platform.system().casefold() in {"darwin", "macos"}:
        candidates.append(home / "Library" / "Android" / "sdk")
    return tuple(dict.fromkeys(_absolute(path) for path in candidates))


def discover_android_toolchain(
    *, environment: Mapping[str, str] | None = None,
    sdk_root: str | Path | None = None,
) -> dict[str, Any]:
    """Return the newest complete CMake/NDK toolchain available on this host."""
    roots = (_absolute(sdk_root),) if sdk_root else _candidate_sdk_roots(environment)
    selected_sdk = next((path for path in roots if path.is_dir()), None)
    if selected_sdk is None:
        return {
            "available": False, "sdk_root": "", "ndk_root": "", "toolchain_file": "",
            "cmake": "", "ninja": "", "reason": "Android SDK root was not found.",
        }

    ndk_candidates: list[Path] = []
    ndk_parent = selected_sdk / "ndk"
    if ndk_parent.is_dir():
        ndk_candidates.extend(path for path in ndk_parent.iterdir() if path.is_dir())
    legacy_ndk = selected_sdk / "ndk-bundle"
    if legacy_ndk.is_dir():
        ndk_candidates.append(legacy_ndk)
    ndk_candidates.sort(key=_version_key, reverse=True)
    selected_ndk = next((
        path for path in ndk_candidates
        if (path / "build" / "cmake" / "android.toolchain.cmake").is_file()
    ), None)
    if selected_ndk is None:
        return {
            "available": False, "sdk_root": str(selected_sdk), "ndk_root": "",
            "toolchain_file": "", "cmake": "", "ninja": "",
            "reason": "No complete Android NDK CMake toolchain was found.",
        }

    suffix = ".exe" if os.name == "nt" else ""
    cmake = shutil.which("cmake") or ""
    ninja = shutil.which("ninja") or ""
    cmake_installs = selected_sdk / "cmake"
    if cmake_installs.is_dir():
        versions = sorted((path for path in cmake_installs.iterdir() if path.is_dir()), key=_version_key, reverse=True)
        if not cmake:
            cmake = next((str(path / "bin" / f"cmake{suffix}") for path in versions
                          if (path / "bin" / f"cmake{suffix}").is_file()), "")
        if not ninja:
            ninja = next((str(path / "bin" / f"ninja{suffix}") for path in versions
                          if (path / "bin" / f"ninja{suffix}").is_file()), "")
    available = bool(cmake and ninja)
    return {
        "available": available,
        "sdk_root": str(selected_sdk),
        "ndk_root": str(selected_ndk),
        "ndk_version": selected_ndk.name,
        "toolchain_file": str(selected_ndk / "build" / "cmake" / "android.toolchain.cmake"),
        "cmake": cmake,
        "ninja": ninja,
        "reason": "" if available else "CMake and Ninja are required for the Android NDK build.",
    }


def android_toolchain_available() -> bool:
    return bool(discover_android_toolchain().get("available"))


__all__ = ["android_toolchain_available", "discover_android_toolchain"]
