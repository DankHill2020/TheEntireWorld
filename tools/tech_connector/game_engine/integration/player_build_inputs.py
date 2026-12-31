"""Record and compare the files used to qualify a player build."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def qualification_input_receipt(value: str | Path | None, *, package: bool = False) -> dict[str, Any]:
    """Identify external qualification inputs without treating a package path as evidence."""
    if value is None:
        return {"status": "not_requested"}
    path = Path(value).expanduser().resolve()
    if not package:
        return ({"status": "present", "path": str(path), "sha256": _hash(path)}
                if path.is_file() else {"status": "missing", "path": str(path)})
    receipt: dict[str, Any] = {"status": "present" if path.is_dir() else "missing", "path": str(path)}
    if path.is_dir():
        for name, relative in (("player", "TCPlayer.exe"), ("scene", "Content/main.tcruntime")):
            candidate = path / relative
            safe_candidate = (candidate.is_file() and not candidate.is_symlink() and
                              not any(parent.is_symlink() for parent in candidate.parents
                                      if path in parent.parents) and
                              path in candidate.resolve().parents)
            receipt[f"{name}_sha256"] = _hash(candidate) if safe_candidate else None
        if not receipt["player_sha256"] or not receipt["scene_sha256"]:
            receipt["status"] = "incomplete"
        files: list[Path] = []
        for candidate in path.rglob("*"):
            if candidate.is_symlink():
                receipt["status"] = "incomplete"
            elif candidate.is_file():
                if path in candidate.resolve().parents:
                    files.append(candidate)
                else:
                    receipt["status"] = "incomplete"
        files.sort(key=lambda candidate: candidate.relative_to(path).as_posix())
        tree = hashlib.sha256()
        for candidate in files:
            # Length-delimit the path so different file layouts cannot share a receipt.
            relative = candidate.relative_to(path).as_posix().encode("utf-8")
            tree.update(len(relative).to_bytes(8, "big"))
            tree.update(relative)
            tree.update(bytes.fromhex(_hash(candidate)))
        receipt["file_count"] = len(files)
        receipt["package_sha256"] = tree.hexdigest()
    return receipt


def qualification_inputs(
    dcc_fbx: str | Path | None, motion_demo_package: str | Path | None,
    motion_report: str | Path | None, motion_visual_baseline: str | Path | None,
    motion_previous_package: str | Path | None,
    player_executable: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    return {
        "player_executable": qualification_input_receipt(player_executable),
        "dcc_fbx": qualification_input_receipt(dcc_fbx),
        "motion_demo_package": qualification_input_receipt(motion_demo_package, package=True),
        "motion_report": qualification_input_receipt(motion_report),
        "motion_visual_baseline": qualification_input_receipt(motion_visual_baseline),
        "motion_previous_package": qualification_input_receipt(motion_previous_package, package=True),
    }


def qualification_inputs_stable(
    initial: dict[str, dict[str, Any]], final: dict[str, dict[str, Any]],
) -> bool:
    return initial == final and all(
        row["status"] in {"present", "not_requested"} for row in final.values())
