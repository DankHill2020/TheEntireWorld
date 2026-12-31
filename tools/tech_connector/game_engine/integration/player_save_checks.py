"""Check saved progress across content and binary updates, user profiles and installations."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any

from .player_build_inputs import (
    _hash,
)


def check_dcc_save_roundtrip(package: Path) -> dict[str, Any]:
    """Prove the imported character's save survives a packaged process exit."""
    package = package.resolve()
    scene = package / "Content" / "main.tcruntime"
    save_dir = package / "dcc-save-acceptance"
    save_profile = package / "Content" / "dcc-save-profile.jsonl"
    load_profile = package / "Content" / "dcc-reload-profile.jsonl"
    common = [str(package / "TCPlayer.exe"), "--scene", str(scene),
              "--renderer", "d3d11", "--require-renderer",
              "--save-dir", str(save_dir), "--input-profile", str(package / "dcc-input-profile.json"),
              "--audio-profile", str(package / "dcc-audio-profile.json")]
    saved = subprocess.run(
        common + ["--scripted-save-load", "--frames", "20", "--log", str(save_profile)],
        cwd=package, capture_output=True, text=True, timeout=20, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    reloaded = subprocess.run(
        common + ["--scripted-load-only", "--frames", "12", "--log", str(load_profile)],
        cwd=package, capture_output=True, text=True, timeout=20, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) if saved.returncode == 0 else None
    def frame_positions(path: Path) -> list[float]:
        if not path.is_file():
            return []
        return [float(row["player_x"]) for line in path.read_text(encoding="utf-8").splitlines()
                if line.startswith("{") for row in [json.loads(line)]
                if row.get("type") == "frame" and "player_x" in row]
    saved_positions = frame_positions(save_profile)
    loaded_positions = frame_positions(load_profile)
    save_files = list(save_dir.glob("*.tcsave")) if save_dir.is_dir() else []
    recovery_dir = package / "dcc-save-recovery-acceptance"
    recovery_profile = package / "Content" / "dcc-recovery-profile.jsonl"
    recovered = None
    recovered_positions: list[float] = []
    if len(save_files) == 1 and reloaded is not None and reloaded.returncode == 0:
        recovery_dir.mkdir(exist_ok=True)
        recovery_save = recovery_dir / save_files[0].name
        # Keep the real acceptance save intact. Simulate a torn primary write
        # in a separate slot and require the packaged player to load .bak.
        shutil.copyfile(save_files[0], Path(str(recovery_save) + ".bak"))
        recovery_save.write_bytes(b"TCSAVE\t3\ntruncated primary")
        recovery_args = common.copy()
        recovery_args[recovery_args.index("--save-dir") + 1] = str(recovery_dir)
        recovered = subprocess.run(
            recovery_args + ["--scripted-load-only", "--frames", "12", "--log", str(recovery_profile)],
            cwd=package, capture_output=True, text=True, timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        recovered_positions = frame_positions(recovery_profile)
    checks = {
        "windowed_save_and_load": saved.returncode == 0 and
            "TC_SAVE_WRITTEN source=hotkey" in saved.stdout and
            "TC_SAVE_LOADED source=hotkey" in saved.stdout and len(save_files) == 1,
        "cross_process_load": reloaded is not None and reloaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in reloaded.stdout,
        "moved_position_restored": len(saved_positions) >= 6 and len(loaded_positions) >= 4 and
            saved_positions[4] > 0.2 and loaded_positions[0] < 0.1 and
            abs(loaded_positions[3] - saved_positions[4]) < 0.15,
        "corrupt_primary_recovers_backup": recovered is not None and recovered.returncode == 0 and
            "TC_SAVE_RECOVERED source=hotkey" in recovered.stdout and
            "TC_SAVE_LOADED source=hotkey" in recovered.stdout and
            len(recovered_positions) >= 4 and len(saved_positions) >= 6 and
            abs(recovered_positions[3] - saved_positions[4]) < 0.15,
    }
    return {"status": "passed" if all(checks.values()) else "blocked",
            "checks": checks, "saved_x": saved_positions[4] if len(saved_positions) >= 6 else None,
            "reloaded_x": loaded_positions[3] if len(loaded_positions) >= 4 else None,
            "save_profile": str(save_profile), "reload_profile": str(load_profile),
            "recovery_profile": str(recovery_profile),
            "save_dir": str(save_dir), "save_stdout": saved.stdout[-500:],
            "reload_stdout": reloaded.stdout[-500:] if reloaded else "",
            "recovery_stdout": recovered.stdout[-500:] if recovered else "",
            "save_stderr": saved.stderr[-500:],
            "reload_stderr": reloaded.stderr[-500:] if reloaded else ""}


def check_dcc_legacy_unbound_migration(package: Path) -> dict[str, Any]:
    """Migrate a real pre-scene-ID character save while preserving its bytes."""
    package = package.resolve()
    scene = package / "Content" / "main.tcruntime"
    rows = scene.read_text(encoding="utf-8").splitlines()
    scene_ids = [row for row in rows if row.startswith("SCENEID\t")]
    if len(scene_ids) != 1:
        return {"status": "blocked", "reason": "scene_identity_missing_or_ambiguous"}
    legacy_scene = package / "Content" / "legacy-unbound.tcruntime"
    legacy_scene.write_text("\n".join(row for row in rows if not row.startswith("SCENEID\t")) + "\n",
                            encoding="utf-8")
    # Keep the slot outside the copied package; source-package test artifacts
    # must never become input to a later acceptance run.
    save_dir = package.parent / "dcc-legacy-migration-acceptance"
    def run(scene_path: Path, action: str, slot: Path = save_dir) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(package / "TCPlayer.exe"), "--scene", str(scene_path),
             "--renderer", "d3d11", "--require-renderer", "--save-dir", str(slot),
             "--input-profile", str(package / "dcc-legacy-input-profile.json"),
             "--audio-profile", str(package / "dcc-legacy-audio-profile.json"),
             action, "--frames", "20" if action == "--scripted-save-load" else "8"],
            cwd=package, capture_output=True, text=True, timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    created = run(legacy_scene, "--scripted-save-load")
    saves = list(save_dir.glob("*.tcsave")) if save_dir.is_dir() else []
    old_save = saves[0].read_bytes() if len(saves) == 1 else b""
    migrated = run(scene, "--scripted-load-then-save") if old_save else None
    new_save = saves[0].read_bytes() if old_save else b""
    backup = Path(str(saves[0]) + ".bak") if old_save else None
    reloaded = run(scene, "--scripted-load-only") if migrated and migrated.returncode == 0 else None
    def player_x(data: bytes) -> float | None:
        for row in data.decode("utf-8", errors="replace").splitlines():
            if row.startswith("BODY\tPlayer\t"):
                try:
                    return float(row.split("\t")[2])
                except (IndexError, ValueError):
                    return None
        return None
    old_x, new_x = player_x(old_save), player_x(new_save)
    retired_scene = package / "Content" / "legacy-retired-actor.tcruntime"
    retired_scene.write_text(legacy_scene.read_text(encoding="utf-8") +
                             "ENTITY\tRetiredActor\n"
                             "TRANSFORM\tRetiredActor\t0\t0\t0\t0\t0\t0\t1\t1\t1\n",
                             encoding="utf-8")
    retired_dir = package.parent / "dcc-legacy-retired-actor-acceptance"
    retired_created = run(retired_scene, "--scripted-save-load", retired_dir)
    retired_saves = list(retired_dir.glob("*.tcsave")) if retired_dir.is_dir() else []
    retired_original = retired_saves[0].read_bytes() if len(retired_saves) == 1 else b""
    retired_load = run(scene, "--scripted-load-only", retired_dir) if retired_original else None
    retired_overwrite = run(scene, "--scripted-save-load", retired_dir) if retired_original else None
    retired_unchanged = len(retired_saves) == 1 and retired_saves[0].read_bytes() == retired_original
    retired_backup = Path(str(retired_saves[0]) + ".bak") if retired_original else None
    checks = {
        "legacy_save_is_unbound": created.returncode == 0 and len(saves) == 1 and
            b"\nSCENE\t" not in old_save and b"TCSAVE\t3\n" in old_save and
            "TC_SAVE_WRITTEN source=hotkey" in created.stdout,
        "bound_scene_loads_and_resaves": migrated is not None and migrated.returncode == 0 and
            migrated.stdout.find("TC_SAVE_LOADED source=hotkey") >= 0 and
            migrated.stdout.find("TC_SAVE_WRITTEN source=hotkey") >
            migrated.stdout.find("TC_SAVE_LOADED source=hotkey"),
        "character_progress_preserved": old_x is not None and new_x is not None and
            old_x > 0.2 and abs(new_x - old_x) < 0.25,
        "new_save_has_scene_identity": ("\nSCENE\t" + scene_ids[0].split("\t", 1)[1] + "\n").encode() in new_save,
        "original_save_backed_up": backup is not None and backup.is_file() and
            backup.read_bytes() == old_save,
        "migrated_save_reloads": reloaded is not None and reloaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in reloaded.stdout,
        "removed_legacy_actor_rejected_without_overwrite": retired_created.returncode == 0 and
            b"BODY\tRetiredActor\t" in retired_original and b"\nSCENE\t" not in retired_original and
            retired_load is not None and retired_load.returncode == 0 and
            "TC_LOAD_FAILED source=hotkey reason=TC save game references missing scene entities or joints" in
            retired_load.stderr and
            retired_overwrite is not None and retired_overwrite.returncode == 0 and
            "TC_SAVE_FAILED source=hotkey reason=Existing save game references missing scene entities or joints" in
            retired_overwrite.stderr and retired_unchanged and
            retired_backup is not None and not retired_backup.exists(),
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "legacy_scene": str(legacy_scene), "save_dir": str(save_dir),
            "retired_scene": str(retired_scene), "retired_save_dir": str(retired_dir),
            "old_x": old_x, "new_x": new_x,
            "created_stderr": created.stderr[-500:],
            "migrated_stderr": migrated.stderr[-500:] if migrated else "",
            "reloaded_stderr": reloaded.stderr[-500:] if reloaded else "",
            "retired_created_stderr": retired_created.stderr[-500:],
            "retired_load_stderr": retired_load.stderr[-500:] if retired_load else "",
            "retired_overwrite_stderr": retired_overwrite.stderr[-500:] if retired_overwrite else ""}


def check_dcc_content_upgrade(package: Path, save_dir: Path) -> dict[str, Any]:
    """Load the character's progress after a compatible authored content update."""
    scene = package / "Content" / "main.tcruntime"
    rows = scene.read_text(encoding="utf-8").splitlines()
    scene_ids = [row for row in rows if row.startswith("SCENEID\t")]
    titles = [index for index, row in enumerate(rows)
              if row.startswith("UIWIDGET\tcontrols_title\ttext\t")]
    saves = list(save_dir.glob("*.tcsave")) if save_dir.is_dir() else []
    if len(scene_ids) != 1 or len(titles) != 1 or len(saves) != 1:
        return {"status": "blocked", "reason": "scene_id_title_or_save_missing"}
    old_save = saves[0].read_bytes()
    upgraded = package.parent / "dcc-motion-player-v2"
    content = upgraded / "Content"
    content.mkdir(parents=True, exist_ok=True)
    shutil.copytree(package / "Content" / "Assets", content / "Assets", dirs_exist_ok=True)
    for name in ("TCPlayer.exe", "tc_graph_runtime.dll"):
        shutil.copy2(package / name, upgraded / name)
    fields = rows[titles[0]].split("\t")
    fields[7] += " — Updated"
    rows[titles[0]] = "\t".join(fields)
    updated_scene = content / "main.tcruntime"
    updated_scene.write_text("\n".join(rows) + "\n", encoding="utf-8")
    def run(*arguments: str, scene_path: Path = updated_scene) -> subprocess.CompletedProcess[str]:
        command = [str(upgraded / "TCPlayer.exe"), "--scene", str(scene_path),
                   "--renderer", "d3d11", "--require-renderer", "--save-dir", str(save_dir)]
        return subprocess.run(command + list(arguments), cwd=upgraded, capture_output=True,
                              text=True, timeout=20, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    migrated = run("--scripted-load-then-save", "--frames", "8")
    new_save = saves[0].read_bytes()
    backup = Path(str(saves[0]) + ".bak")
    reloaded = run("--scripted-load-only", "--frames", "8")
    uppercase_scene = content / "uppercase-scene-id.tcruntime"
    uppercase_scene.write_text("\n".join(
        "SCENEID\t" + row.split("\t", 1)[1].upper() if row.startswith("SCENEID\t") else row
        for row in rows) + "\n", encoding="utf-8")
    uppercase_reloaded = run("--scripted-load-only", "--frames", "8",
                             scene_path=uppercase_scene)
    foreign_key = "0" * 24 if scene_ids[0] != "SCENEID\t" + "0" * 24 else "1" * 24
    foreign_scene = content / "foreign-scene.tcruntime"
    foreign_scene.write_text("\n".join(
        "SCENEID\t" + foreign_key if row.startswith("SCENEID\t") else row
        for row in rows) + "\n", encoding="utf-8")
    save_before_foreign = saves[0].read_bytes()
    backup_before_foreign = backup.read_bytes() if backup.is_file() else b""
    foreign_load = run("--scripted-load-only", "--frames", "8", scene_path=foreign_scene)
    foreign_save = run("--scripted-save-load", "--frames", "12", scene_path=foreign_scene)
    def player_x(data: bytes) -> float | None:
        for row in data.decode("utf-8", errors="replace").splitlines():
            if row.startswith("BODY\tPlayer\t"):
                try:
                    return float(row.split("\t")[2])
                except (IndexError, ValueError):
                    return None
        return None
    old_x, new_x = player_x(old_save), player_x(new_save)
    checks = {
        "separate_install_with_stable_scene": upgraded.resolve() != package.resolve() and
            len([row for row in rows if row.startswith("SCENEID\t")]) == 1 and
            scene_ids[0] in rows and fields[7].endswith(" — Updated"),
        "upgraded_content_loaded_and_saved": migrated.returncode == 0 and
            migrated.stdout.find("TC_SAVE_LOADED source=hotkey") >= 0 and
            migrated.stdout.find("TC_SAVE_WRITTEN source=hotkey") >
            migrated.stdout.find("TC_SAVE_LOADED source=hotkey"),
        "character_progress_preserved": old_x is not None and new_x is not None and
            old_x > 0.2 and new_x > 0.2 and abs(new_x - old_x) < 0.25,
        "preupgrade_backup_preserved": backup.is_file() and backup.read_bytes() == old_save,
        "upgraded_save_reloads": reloaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in reloaded.stdout and
            "TC_LOAD_FAILED" not in reloaded.stderr,
        "scene_id_case_does_not_strand_save": uppercase_reloaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in uppercase_reloaded.stdout and
            "TC_LOAD_FAILED" not in uppercase_reloaded.stderr,
        "foreign_scene_cannot_load_or_overwrite": foreign_load.returncode == 0 and
            foreign_save.returncode == 0 and
            "TC_LOAD_FAILED source=hotkey reason=TC save game belongs to another scene" in
            foreign_load.stderr and
            "TC_SAVE_FAILED source=hotkey reason=Existing save game belongs to another scene" in
            foreign_save.stderr and
            saves[0].read_bytes() == save_before_foreign and
            (backup.read_bytes() if backup.is_file() else b"") == backup_before_foreign,
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "old_x": old_x, "new_x": new_x, "updated_scene": str(updated_scene),
            "migrated_stdout": migrated.stdout[-500:], "migrated_stderr": migrated.stderr[-500:],
            "reloaded_stdout": reloaded.stdout[-500:], "reloaded_stderr": reloaded.stderr[-500:],
            "uppercase_scene": str(uppercase_scene),
            "uppercase_reloaded_stderr": uppercase_reloaded.stderr[-500:],
            "foreign_load_stderr": foreign_load.stderr[-500:],
            "foreign_save_stderr": foreign_save.stderr[-500:]}


def check_dcc_binary_upgrade(old_package: Path, new_package: Path, run: Path) -> dict[str, Any]:
    """Load and rotate a save made by the prior player binary using the new binary."""
    old_package, new_package, run = (
        (Path.cwd() / old_package).resolve(), (Path.cwd() / new_package).resolve(),
        (Path.cwd() / run).resolve())
    old_player = old_package / "TCPlayer.exe"
    new_player = new_package / "TCPlayer.exe"
    old_scene = old_package / "Content" / "main.tcruntime"
    new_scene = new_package / "Content" / "main.tcruntime"
    if not all(path.is_file() for path in (old_player, new_player, old_scene, new_scene)):
        return {"status": "blocked", "reason": "binary_or_scene_missing"}
    if _hash(old_player) == _hash(new_player):
        return {"status": "not_run", "reason": "player_binaries_identical"}
    def scene_identity(path: Path) -> tuple[list[str], list[str]]:
        rows = path.read_text(encoding="utf-8").splitlines()
        return ([row for row in rows if row.startswith("SCENEID\t")],
                [row for row in rows if row.startswith("SAVE\t")])
    old_identity, new_identity = scene_identity(old_scene), scene_identity(new_scene)
    if old_identity != new_identity or any(len(rows) != 1 for rows in old_identity):
        return {"status": "blocked", "reason": "scene_or_save_identity_mismatch"}
    save_dir = run / "dcc-binary-upgrade-saves"
    save_dir.mkdir(parents=True, exist_ok=False)
    environment = {**os.environ, "LOCALAPPDATA": str(run / "dcc-binary-upgrade-user")}
    def launch(player: Path, scene: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(player), "--scene", str(scene), "--renderer", "d3d11",
             "--require-renderer", "--save-dir", str(save_dir), *arguments],
            cwd=player.parent, env=environment, capture_output=True, text=True,
            timeout=30, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    created = launch(old_player, old_scene, "--scripted-save-load", "--frames", "12")
    saves = list(save_dir.glob("*.tcsave"))
    old_bytes = saves[0].read_bytes() if len(saves) == 1 else b""
    loaded = launch(new_player, new_scene, "--scripted-load-only", "--frames", "8") if old_bytes else None
    unchanged = len(saves) == 1 and saves[0].read_bytes() == old_bytes
    rotated = launch(new_player, new_scene, "--scripted-load-then-save", "--frames", "10") if old_bytes else None
    backup = Path(str(saves[0]) + ".bak") if saves else None
    checks = {
        "different_player_binaries": _hash(old_player) != _hash(new_player),
        "stable_scene_and_slot": old_identity == new_identity,
        "old_binary_writes_save": created.returncode == 0 and bool(old_bytes) and
            "TC_SAVE_WRITTEN source=hotkey" in created.stdout,
        "new_binary_loads_without_mutation": loaded is not None and loaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in loaded.stdout and unchanged,
        "new_binary_rotates_old_save_to_backup": rotated is not None and
            rotated.returncode == 0 and "TC_SAVE_LOADED source=hotkey" in rotated.stdout and
            "TC_SAVE_WRITTEN source=hotkey" in rotated.stdout and
            backup is not None and backup.is_file() and backup.read_bytes() == old_bytes,
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "old_player_sha256": _hash(old_player), "new_player_sha256": _hash(new_player),
            "old_save_sha256": hashlib.sha256(old_bytes).hexdigest() if old_bytes else "",
            "save": str(saves[0]) if saves else "", "created_stdout": created.stdout[-500:],
            "created_stderr": created.stderr[-500:],
            "created_returncode": created.returncode,
            "loaded_stdout": loaded.stdout[-500:] if loaded else "",
            "loaded_stderr": loaded.stderr[-500:] if loaded else "",
            "rotated_stdout": rotated.stdout[-500:] if rotated else "",
            "rotated_stderr": rotated.stderr[-500:] if rotated else ""}


def binary_upgrade_satisfied(receipt: dict[str, Any], *, required: bool) -> bool:
    """Never silently skip an explicitly requested prior-binary qualification."""
    status = receipt.get("status")
    return status == "passed" or (not required and status == "not_run")


def check_dcc_user_scoped_save(package: Path, upgrade: dict[str, Any]) -> dict[str, Any]:
    """Use the real Windows default save path across character install roots."""
    rows = (package / "Content" / "main.tcruntime").read_text(encoding="utf-8").splitlines()
    scene_ids = [row.split("\t", 1)[1] for row in rows if row.startswith("SCENEID\t")]
    slots = [row.split("\t", 1)[1] for row in rows if row.startswith("SAVE\t")]
    updated_scene = Path(str(upgrade.get("updated_scene") or ""))
    if len(scene_ids) != 1 or len(slots) != 1 or not updated_scene.is_file():
        return {"status": "blocked", "reason": "scene_id_slot_or_upgrade_missing"}
    local_data = package.parent / "dcc-localappdata"
    environment = {**os.environ, "LOCALAPPDATA": str(local_data)}
    save = local_data / "TechConnector" / "TCPlayer" / "saves" / scene_ids[0] / (slots[0] + ".tcsave")
    packaged_save = package / "Content" / (slots[0] + ".tcsave")
    def run(executable: Path, scene: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(executable), "--scene", str(scene), "--renderer", "d3d11",
             "--require-renderer", *arguments], cwd=executable.parent, env=environment,
            capture_output=True, text=True, timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    created = run(package / "TCPlayer.exe", package / "Content" / "main.tcruntime",
                  "--scripted-save-load", "--frames", "12")
    bytes_before = save.read_bytes() if save.is_file() else b""
    loaded = run(updated_scene.parent.parent / "TCPlayer.exe", updated_scene,
                 "--scripted-load-only", "--frames", "8")
    checks = {
        "save_in_user_scope_not_package": created.returncode == 0 and bool(bytes_before) and
            str(save) in created.stdout and not packaged_save.exists(),
        "updated_install_loads_user_save": loaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in loaded.stdout and str(save) in loaded.stdout and
            save.is_file() and save.read_bytes() == bytes_before,
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "save": str(save), "created_stdout": created.stdout[-500:],
            "created_stderr": created.stderr[-500:], "loaded_stdout": loaded.stdout[-500:],
            "loaded_stderr": loaded.stderr[-500:]}


def check_dcc_default_legacy_save_migration(package: Path, upgrade: dict[str, Any]) -> dict[str, Any]:
    """Migrate a pre-scene-ID default Windows save into scene-ID user storage."""
    scene = package / "Content" / "main.tcruntime"
    rows = scene.read_text(encoding="utf-8").splitlines()
    scene_ids = [row.split("\t", 1)[1] for row in rows if row.startswith("SCENEID\t")]
    slots = [row.split("\t", 1)[1] for row in rows if row.startswith("SAVE\t")]
    updated_scene = Path(str(upgrade.get("updated_scene") or ""))
    if len(scene_ids) != 1 or len(slots) != 1 or not updated_scene.is_file():
        return {"status": "blocked", "reason": "scene_id_slot_or_upgrade_missing"}
    # The pre-binding default directory was hashed from the manifest path.
    # Rehearse an in-place content upgrade at that exact path, then restore
    # the scene before launching the bound build.
    legacy_scene = scene
    local_data = package.parent / "dcc-legacy-default-localappdata"
    environment = {**os.environ, "LOCALAPPDATA": str(local_data)}
    legacy_key = str(legacy_scene.resolve()).replace("\\", "/").lower().encode("utf-8")
    legacy_hash = 1469598103934665603
    for byte in legacy_key:
        legacy_hash = ((legacy_hash ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    root = local_data / "TechConnector" / "TCPlayer" / "saves"
    legacy_save = root / f"{legacy_hash:016x}" / (slots[0] + ".tcsave")
    migrated_save = root / scene_ids[0] / (slots[0] + ".tcsave")
    def run(executable: Path, manifest: Path, action: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(executable), "--scene", str(manifest), "--renderer", "d3d11",
             "--require-renderer", action, "--frames", "20" if action == "--scripted-save-load" else "8"],
            cwd=executable.parent, env=environment, capture_output=True, text=True,
            timeout=20, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    bound_scene_bytes = scene.read_bytes()
    try:
        scene.write_text("\n".join(row for row in rows if not row.startswith("SCENEID\t")) + "\n",
                         encoding="utf-8")
        created = run(package / "TCPlayer.exe", legacy_scene, "--scripted-save-load")
    finally:
        scene.write_bytes(bound_scene_bytes)
    old_bytes = legacy_save.read_bytes() if legacy_save.is_file() else b""
    migrated = run(package / "TCPlayer.exe", scene, "--scripted-load-only") if old_bytes else None
    new_bytes = migrated_save.read_bytes() if migrated_save.is_file() else b""
    reloaded = run(updated_scene.parent.parent / "TCPlayer.exe", updated_scene,
                   "--scripted-load-only") if new_bytes else None
    checks = {
        "legacy_default_slot_created": created.returncode == 0 and bool(old_bytes) and
            b"\nSCENE\t" not in old_bytes and str(legacy_save) in created.stdout,
        "bound_scene_migrates_to_user_slot": migrated is not None and migrated.returncode == 0 and
            "TC_SAVE_MIGRATED from=" + str(legacy_save) in migrated.stdout and
            "TC_SAVE_LOADED source=hotkey" in migrated.stdout and bool(new_bytes) and
            ("\nSCENE\t" + scene_ids[0] + "\n").encode() in new_bytes,
        "original_legacy_slot_unchanged": legacy_save.is_file() and legacy_save.read_bytes() == old_bytes,
        "updated_install_loads_migrated_slot": reloaded is not None and reloaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in reloaded.stdout and
            str(migrated_save) in reloaded.stdout and migrated_save.read_bytes() == new_bytes,
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "legacy_save": str(legacy_save), "migrated_save": str(migrated_save),
            "created_stderr": created.stderr[-500:],
            "migrated_stderr": migrated.stderr[-500:] if migrated else "",
            "reloaded_stderr": reloaded.stderr[-500:] if reloaded else ""}


def check_user_profiles_across_install(package: Path, upgrade: dict[str, Any]) -> dict[str, Any]:
    """Keep a scene's rebinding and mute preference across install paths."""
    rows = (package / "Content" / "main.tcruntime").read_text(encoding="utf-8").splitlines()
    scene_ids = [row.split("\t", 1)[1] for row in rows if row.startswith("SCENEID\t")]
    updated_scene = Path(str(upgrade.get("updated_scene") or upgrade.get("install_v2_scene") or ""))
    if len(scene_ids) != 1 or not updated_scene.is_file():
        return {"status": "blocked", "reason": "scene_id_or_upgrade_missing"}
    local_data = package.parent / "profile-upgrade-localappdata"
    environment = {**os.environ, "LOCALAPPDATA": str(local_data)}
    profiles = local_data / "TechConnector" / "TCPlayer" / "profiles"
    input_profile = profiles / (scene_ids[0] + ".tcinput")
    audio_profile = profiles / (scene_ids[0] + ".tcaudio")
    def run(executable: Path, scene: Path, *arguments: str,
            env_override: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(executable), "--scene", str(scene), "--renderer", "d3d11",
             "--require-renderer", *arguments], cwd=executable.parent,
            env=environment if env_override is None else env_override,
            capture_output=True, text=True, timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    rebound = run(executable, scene, "--scripted-rebind-ui", "--input-profile",
                  str(input_profile), "--frames", "20")
    muted = run(executable, scene, "--scripted-audio-mute-once", "--audio-profile",
                str(audio_profile), "--frames", "12")
    updated_executable = updated_scene.parent.parent / "TCPlayer.exe"
    restored = run(updated_executable, updated_scene, "--frames", "8")
    used = run(updated_executable, updated_scene, "--scripted-profile-check",
               "--input-profile", str(input_profile), "--frames", "12")
    migration_local_data = package.parent / "profile-migration-localappdata"
    migration_environment = {**os.environ, "LOCALAPPDATA": str(migration_local_data)}
    legacy_key = str(scene.resolve()).replace("\\", "/").lower().encode("utf-8")
    legacy_hash = 1469598103934665603
    for byte in legacy_key:
        legacy_hash = ((legacy_hash ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    migration_profiles = migration_local_data / "TechConnector" / "TCPlayer" / "profiles"
    legacy_input = migration_profiles / f"{legacy_hash:016x}.tcinput"
    legacy_audio = migration_profiles / f"{legacy_hash:016x}.tcaudio"
    migrated_input = migration_profiles / (scene_ids[0] + ".tcinput")
    migrated_audio = migration_profiles / (scene_ids[0] + ".tcaudio")
    old_rebound = run(executable, scene, "--scripted-rebind-ui", "--input-profile",
                      str(legacy_input), "--frames", "20", env_override=migration_environment)
    old_muted = run(executable, scene, "--scripted-audio-mute-once", "--audio-profile",
                    str(legacy_audio), "--frames", "12", env_override=migration_environment)
    legacy_input_bytes = legacy_input.read_bytes() if legacy_input.is_file() else b""
    legacy_audio_bytes = legacy_audio.read_bytes() if legacy_audio.is_file() else b""
    migrated = run(executable, scene, "--frames", "8", env_override=migration_environment)
    checks = {
        "input_profile_scene_scoped": rebound.returncode == 0 and input_profile.is_file() and
            "TC_GAMEPAD_PROFILE_SAVED" in rebound.stdout and
            "TC_GAMEPAD_REBOUND action=jump button=SOUTH" in rebound.stdout,
        "audio_profile_scene_scoped": muted.returncode == 0 and audio_profile.is_file() and
            "TC_AUDIO_PROFILE_SAVED muted=1" in muted.stdout,
        "updated_install_restores_both_defaults": restored.returncode == 0 and
            f"TC_GAMEPAD_PROFILE_LOADED path={input_profile}" in restored.stdout and
            "TC_AUDIO_PROFILE_LOADED muted=1" in restored.stdout and
            "TC_AUDIO_PROFILE_STATE muted=1" in restored.stdout,
        "updated_install_uses_rebinding": used.returncode == 0 and
            "TC_GAMEPAD_PROFILE_USED action=jump button=SOUTH" in used.stdout,
        "legacy_profiles_migrate_without_mutation": old_rebound.returncode == 0 and
            old_muted.returncode == 0 and migrated.returncode == 0 and
            "TC_GAMEPAD_PROFILE_MIGRATED from=" in migrated.stdout and
            "TC_AUDIO_PROFILE_MIGRATED from=" in migrated.stdout and
            "TC_AUDIO_PROFILE_LOADED muted=1" in migrated.stdout and
            bool(legacy_input_bytes) and bool(legacy_audio_bytes) and
            legacy_input.read_bytes() == legacy_input_bytes and
            legacy_audio.read_bytes() == legacy_audio_bytes and
            migrated_input.is_file() and migrated_audio.is_file() and
            migrated_input.read_bytes() == legacy_input_bytes and
            migrated_audio.read_bytes() == legacy_audio_bytes,
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "input_profile": str(input_profile), "audio_profile": str(audio_profile),
            "rebound_stdout": rebound.stdout[-500:], "muted_stdout": muted.stdout[-500:],
            "restored_stdout": restored.stdout[-500:], "restored_stderr": restored.stderr[-500:],
            "used_stdout": used.stdout[-500:], "migration_stdout": migrated.stdout[-700:],
            "migration_stderr": migrated.stderr[-500:]}


def check_user_scoped_save_load(package: Path) -> dict[str, Any]:
    """Exercise F5/F6 using a writable location outside packaged Content."""
    package = package.resolve()
    content = package / "Content"
    slot = "save_location_acceptance"
    scene = content / "save-location-acceptance.tcruntime"
    rows = (content / "main.tcruntime").read_text(encoding="utf-8").splitlines()
    rows = [f"SAVE\t{slot}" if row.startswith("SAVE\t") else row for row in rows]
    scene.write_text("\n".join(rows) + "\n", encoding="utf-8")
    save_dir = package.parent / "user-save-acceptance"
    save = save_dir / f"{slot}.tcsave"
    packaged_save = content / f"{slot}.tcsave"
    screenshot = content / "save-location-acceptance.bmp"
    completed = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load",
         "--save-dir", str(save_dir), "--frames", "14",
         "--screenshot", str(screenshot), "--screenshot-frame", "10"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    scene_key = next((row.split("\t", 1)[1] for row in rows if row.startswith("SCENEID\t")), "")
    relocated_scene = content / "save-location-relocated.tcruntime"
    relocated_scene.write_text("\n".join(rows) + "\n", encoding="utf-8")
    local_data = package.parent / "localappdata-save-acceptance"
    environment = {**os.environ, "LOCALAPPDATA": str(local_data)}
    default_save = local_data / "TechConnector" / "TCPlayer" / "saves" / scene_key / f"{slot}.tcsave"
    default_saved = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load", "--frames", "12"],
        cwd=package, env=environment, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    relocated_loaded = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(relocated_scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only", "--frames", "8"],
        cwd=package, env=environment, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    migration_slot = "save_migration_acceptance"
    migration_scene = content / "save-migration-acceptance.tcruntime"
    migration_rows = [f"SAVE\t{migration_slot}" if row.startswith("SAVE\t") else row for row in rows]
    migration_scene.write_text("\n".join(migration_rows) + "\n", encoding="utf-8")
    legacy_save = content / f"{migration_slot}.tcsave"
    legacy_written = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(migration_scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load",
         "--save-dir", str(content), "--frames", "12"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    migration_data = package.parent / f"localappdata-migration-acceptance-{os.getpid()}-{time.time_ns()}"
    migration_environment = {**os.environ, "LOCALAPPDATA": str(migration_data)}
    migrated_save = migration_data / "TechConnector" / "TCPlayer" / "saves" / scene_key / f"{migration_slot}.tcsave"
    migrated_loaded = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(migration_scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only", "--frames", "8"],
        cwd=package, env=migration_environment, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    blocked_local_data = content / "migration-localappdata-blocker"
    blocked_local_data.write_text("not a directory\n", encoding="utf-8")
    # This checks the status receipt; the UI screenshot matrix separately
    # exercises D3D11. Avoid another device/window lifetime in this save test.
    blocked_migration = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(migration_scene),
         "--renderer", "null", "--scripted-load-only", "--frames", "8"],
        cwd=package, env={**os.environ, "LOCALAPPDATA": str(blocked_local_data)},
        capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    foreign_scene = content / "foreign-scene-acceptance.tcruntime"
    foreign_key = "0" * 24 if scene_key != "0" * 24 else "f" * 24
    foreign_scene.write_text("\n".join(
        f"SCENEID\t{foreign_key}" if row.startswith("SCENEID\t") else row for row in rows
    ) + "\n", encoding="utf-8")
    shared_save_dir = package.parent / "cross-scene-save-acceptance"
    shared_save = shared_save_dir / f"{slot}.tcsave"
    bound_written = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load",
         "--save-dir", str(shared_save_dir), "--frames", "12"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    bound_written_again = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load",
         "--save-dir", str(shared_save_dir), "--frames", "12"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    bound_bytes = shared_save.read_bytes() if shared_save.is_file() else b""
    backup = Path(str(shared_save) + ".bak")
    backup_bytes = backup.read_bytes() if backup.is_file() else b""
    foreign_rejected = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(foreign_scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    foreign_overwrite = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(foreign_scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load",
         "--save-dir", str(shared_save_dir), "--frames", "12"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks = {
        "saved_outside_package": save.is_file() and save.read_bytes().startswith(b"TCSAVE\t3\n")
        and not packaged_save.exists(),
        "windowed_save_and_load": completed.returncode == 0 and
        "TC_SAVE_WRITTEN source=hotkey" in completed.stdout and
        "TC_SAVE_LOADED source=hotkey" in completed.stdout and screenshot.is_file(),
        "no_save_errors": "TC_SAVE_FAILED" not in completed.stderr and
        "TC_LOAD_FAILED" not in completed.stderr,
        "default_path_survives_scene_relocation": bool(scene_key) and default_save.is_file() and
        default_saved.returncode == 0 and relocated_loaded.returncode == 0 and
        "TC_SAVE_WRITTEN source=hotkey" in default_saved.stdout and
        "TC_SAVE_LOADED source=hotkey" in relocated_loaded.stdout and
        "TC_LOAD_FAILED" not in relocated_loaded.stderr,
        "legacy_content_save_migrated": legacy_written.returncode == 0 and
        migrated_loaded.returncode == 0 and legacy_save.is_file() and migrated_save.is_file() and
        "TC_SAVE_MIGRATED from=" in migrated_loaded.stdout and
        "TC_SAVE_LOADED source=hotkey" in migrated_loaded.stdout,
        "failed_migration_warns_player": blocked_migration.returncode == 0 and
        "TC_SAVE_MIGRATION_FAILED from=" in blocked_migration.stderr and
        "TC_UI_STATUS text=Upgrade failed" in blocked_migration.stdout and
        "TC_SAVE_MIGRATED from=" not in blocked_migration.stdout,
        "foreign_scene_save_rejected": bool(scene_key) and bound_written.returncode == 0 and
        bound_written_again.returncode == 0 and
        foreign_rejected.returncode == 0 and bool(bound_bytes) and bool(backup_bytes) and
        f"SCENE\t{scene_key}\n".encode() in bound_bytes and
        "TC_LOAD_FAILED source=hotkey reason=TC save game belongs to another scene" in
        foreign_rejected.stderr and
        "TC_SAVE_LOADED source=hotkey" not in foreign_rejected.stdout and
        shared_save.read_bytes() == bound_bytes and backup.read_bytes() == backup_bytes,
        "foreign_scene_overwrite_rejected": foreign_overwrite.returncode == 0 and
        "TC_SAVE_FAILED source=hotkey reason=Existing save game belongs to another scene:" in
        foreign_overwrite.stderr and "TC_SAVE_WRITTEN source=hotkey" not in foreign_overwrite.stdout and
        shared_save.read_bytes() == bound_bytes and backup.read_bytes() == backup_bytes,
    }
    foreign_save_dir = package.parent / "foreign-save-acceptance"
    foreign_written = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(foreign_scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-save-load",
         "--save-dir", str(foreign_save_dir), "--frames", "12"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    foreign_save = foreign_save_dir / f"{slot}.tcsave"
    foreign_bytes = foreign_save.read_bytes() if foreign_save.is_file() else b""
    temporary = Path(str(shared_save) + ".tmp")
    temporary.write_bytes(foreign_bytes)
    primary_preferred = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks["valid_primary_ignores_foreign_pending_save"] = (
        bool(foreign_bytes) and primary_preferred.returncode == 0 and
        "TC_SAVE_LOADED source=hotkey" in primary_preferred.stdout and
        "TC_SAVE_RECOVERED" not in primary_preferred.stdout and
        "TC_LOAD_FAILED" not in primary_preferred.stderr and
        shared_save.read_bytes() == bound_bytes and backup.read_bytes() == backup_bytes and
        temporary.read_bytes() == foreign_bytes
    )
    temporary.unlink()
    if foreign_bytes and shared_save.is_file():
        shared_save.write_bytes(foreign_bytes)
    compatible_backup = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks["foreign_primary_compatible_backup_recovered"] = (
        bool(scene_key) and foreign_written.returncode == 0 and bool(foreign_bytes) and
        f"SCENE\t{foreign_key}\n".encode() in foreign_bytes and
        compatible_backup.returncode == 0 and
        "TC_SAVE_LOADED source=hotkey" in compatible_backup.stdout and
        "TC_SAVE_RECOVERED source=hotkey reason=Recovered previous TC save game from backup" in
        compatible_backup.stdout and
        shared_save.read_bytes() == foreign_bytes and backup.read_bytes() == backup_bytes
    )
    temporary.write_bytes(backup_bytes)
    pending_recovered = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks["foreign_primary_valid_pending_save_recovered"] = (
        bool(backup_bytes) and pending_recovered.returncode == 0 and
        "TC_SAVE_LOADED source=hotkey" in pending_recovered.stdout and
        "TC_SAVE_RECOVERED source=hotkey reason=Recovered pending TC save game from temporary file" in
        pending_recovered.stdout and shared_save.read_bytes() == foreign_bytes and
        backup.read_bytes() == backup_bytes and temporary.read_bytes() == backup_bytes
    )
    invalid_temporary = b"TCSAVE\t3\nINCOMPLETE_PENDING_WRITE"
    temporary.write_bytes(invalid_temporary)
    invalid_pending_fallback = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks["invalid_pending_save_falls_back_to_backup"] = (
        bool(backup_bytes) and invalid_pending_fallback.returncode == 0 and
        "TC_SAVE_LOADED source=hotkey" in invalid_pending_fallback.stdout and
        "TC_SAVE_RECOVERED source=hotkey reason=Recovered previous TC save game from backup" in
        invalid_pending_fallback.stdout and shared_save.read_bytes() == foreign_bytes and
        backup.read_bytes() == backup_bytes and temporary.read_bytes() == invalid_temporary
    )
    temporary.unlink()
    shared_save.unlink()
    backup_only = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks["missing_primary_valid_backup_recovered"] = (
        bool(backup_bytes) and backup_only.returncode == 0 and
        "TC_SAVE_LOADED source=hotkey" in backup_only.stdout and
        "TC_SAVE_RECOVERED source=hotkey reason=Recovered previous TC save game from backup" in
        backup_only.stdout and not shared_save.exists() and backup.read_bytes() == backup_bytes
    )
    invalid_primary = b"TCSAVE\t3\nTRUNCATED"
    invalid_backup = b"TCSAVE\t3\nBROKEN_BACKUP"
    shared_save.write_bytes(invalid_primary)
    backup.write_bytes(invalid_backup)
    both_invalid = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-load-only",
         "--save-dir", str(shared_save_dir), "--frames", "8"],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    checks["invalid_primary_and_backup_rejected_without_mutation"] = (
        both_invalid.returncode == 0 and
        "TC_LOAD_FAILED source=hotkey" in both_invalid.stderr and
        "TC_SAVE_LOADED source=hotkey" not in both_invalid.stdout and
        "TC_SAVE_RECOVERED source=hotkey" not in both_invalid.stdout and
        shared_save.read_bytes() == invalid_primary and backup.read_bytes() == invalid_backup
    )
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "save": str(save), "default_save": str(default_save),
            "legacy_save": str(legacy_save), "migrated_save": str(migrated_save),
            "foreign_scene": str(foreign_scene), "shared_save": str(shared_save),
            "screenshot": str(screenshot),
            "stdout": completed.stdout[-700:], "stderr": completed.stderr[-700:],
            "relocated_stdout": relocated_loaded.stdout[-500:],
            "relocated_stderr": relocated_loaded.stderr[-500:],
            "migration_stdout": migrated_loaded.stdout[-500:],
            "migration_stderr": migrated_loaded.stderr[-500:],
            "blocked_migration_stdout": blocked_migration.stdout[-500:],
            "blocked_migration_stderr": blocked_migration.stderr[-500:],
            "foreign_stderr": foreign_rejected.stderr[-500:],
            "foreign_overwrite_stderr": foreign_overwrite.stderr[-500:],
            "backup_only_stdout": backup_only.stdout[-500:],
            "backup_only_stderr": backup_only.stderr[-500:],
            "pending_recovery_stdout": pending_recovered.stdout[-500:],
            "pending_recovery_stderr": pending_recovered.stderr[-500:],
            "invalid_pending_fallback_stdout": invalid_pending_fallback.stdout[-500:],
            "invalid_pending_fallback_stderr": invalid_pending_fallback.stderr[-500:],
            "invalid_primary_and_backup_stderr": both_invalid.stderr[-500:]}


def check_cross_install_save_upgrade(package: Path) -> dict[str, Any]:
    """Rehearse a compatible content update across separate install roots."""
    package = package.resolve()
    content = package / "Content"
    rows = (content / "main.tcruntime").read_text(encoding="utf-8").splitlines()
    scene_key = next((row.split("\t", 1)[1] for row in rows if row.startswith("SCENEID\t")), "")
    if not scene_key:
        raise ValueError("Upgrade rehearsal requires a stable scene ID.")
    slot = "install_upgrade_acceptance"
    original_rows = [f"SAVE\t{slot}" if row.startswith("SAVE\t") else row for row in rows]
    objective_rows = [index for index, row in enumerate(original_rows)
                      if row.startswith("UIWIDGET\tobjective\ttext\t")]
    if len(objective_rows) != 1:
        raise ValueError("Upgrade rehearsal requires exactly one authored objective label.")
    old_objective = original_rows[objective_rows[0]].split("\t")
    updated_objective = old_objective.copy()
    updated_objective[7] = old_objective[7] + " Again"
    updated_rows = original_rows.copy()
    updated_rows[objective_rows[0]] = "\t".join(updated_objective)
    install_v1_scene = content / "install-upgrade-v1.tcruntime"
    install_v1_scene.write_text("\n".join(original_rows) + "\n", encoding="utf-8")

    install_v2 = package.parent / "install-upgrade-v2"
    updated_content = install_v2 / "Content"
    updated_content.mkdir(parents=True, exist_ok=True)
    shutil.copytree(content / "Assets", updated_content / "Assets", dirs_exist_ok=True)
    for name in ("TCPlayer.exe", "tc_graph_runtime.dll"):
        shutil.copy2(package / name, install_v2 / name)
    updated_scene = updated_content / "main.tcruntime"
    updated_scene.write_text("\n".join(updated_rows) + "\n", encoding="utf-8")
    incompatible_rows = [row for row in updated_rows if not row.startswith((
        "ENTITY\tPhysicsCube", "TRANSFORM\tPhysicsCube\t", "RENDER\tPhysicsCube\t",
        "RIGID\tPhysicsCube\t", "COLLIDER\tPhysicsCube\t",
    ))]
    if len(incompatible_rows) == len(updated_rows):
        raise ValueError("Upgrade rehearsal requires the authored PhysicsCube entity.")
    incompatible_scene = updated_content / "install-upgrade-removed-entity.tcruntime"
    incompatible_scene.write_text("\n".join(incompatible_rows) + "\n", encoding="utf-8")

    local_data = package.parent / "localappdata-install-upgrade"
    environment = {**os.environ, "LOCALAPPDATA": str(local_data)}
    save = local_data / "TechConnector" / "TCPlayer" / "saves" / scene_key / f"{slot}.tcsave"
    backup = Path(str(save) + ".bak")

    def run(executable: Path, scene: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(executable), "--scene", str(scene), "--renderer", "d3d11", "--require-renderer",
             *arguments], cwd=executable.parent, env=environment, capture_output=True, text=True,
            timeout=60, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    created = run(package / "TCPlayer.exe", install_v1_scene, "--scripted-save-load", "--frames", "12")
    before = save.read_bytes() if save.is_file() else b""
    upgraded = run(install_v2 / "TCPlayer.exe", updated_scene,
                   "--scripted-load-then-save", "--frames", "8")
    after = save.read_bytes() if save.is_file() else b""
    reloaded = run(install_v2 / "TCPlayer.exe", updated_scene, "--scripted-load-only", "--frames", "8")
    before_incompatible_load = save.read_bytes() if save.is_file() else b""
    incompatible_load = run(install_v2 / "TCPlayer.exe", incompatible_scene,
                            "--scripted-load-only", "--frames", "8")
    after_incompatible_load = save.read_bytes() if save.is_file() else b""
    backup_before_incompatible_save = backup.read_bytes() if backup.is_file() else b""
    pending = Path(str(save) + ".tmp")
    pending.write_bytes(after_incompatible_load)
    pending_before_incompatible_save = pending.read_bytes()
    incompatible_save = run(install_v2 / "TCPlayer.exe", incompatible_scene,
                            "--scripted-save-load", "--frames", "12")
    after_incompatible_save = save.read_bytes() if save.is_file() else b""

    def player_x(data: bytes) -> float | None:
        for row in data.decode("utf-8", errors="replace").splitlines():
            if row.startswith("BODY\tPlayer\t"):
                try:
                    return float(row.split("\t")[2])
                except (IndexError, ValueError):
                    return None
        return None

    old_x, new_x = player_x(before), player_x(after)
    checks = {
        "separate_install_roots": install_v2.resolve() != package and
            (updated_content / "Assets").is_dir() and updated_scene.is_file(),
        "compatible_content_revision": updated_rows != original_rows and
            f"SCENEID\t{scene_key}" in updated_rows and
            f"SCENEID\t{scene_key}" in original_rows,
        "first_install_save": created.returncode == 0 and bool(before) and
            before.startswith(b"TCSAVE\t3\n") and
            "TC_SAVE_WRITTEN source=hotkey" in created.stdout,
        "upgraded_install_loaded_then_saved": upgraded.returncode == 0 and
            upgraded.stdout.find("TC_SAVE_LOADED source=hotkey") >= 0 and
            upgraded.stdout.find("TC_SAVE_WRITTEN source=hotkey") >
            upgraded.stdout.find("TC_SAVE_LOADED source=hotkey") and bool(after),
        "progress_preserved": old_x is not None and new_x is not None and
            old_x > 0.1 and new_x > 0.1 and abs(new_x - old_x) < 0.5,
        "preupgrade_backup_preserved": backup.is_file() and backup.read_bytes() == before,
        "upgraded_save_reloads": reloaded.returncode == 0 and
            "TC_SAVE_LOADED source=hotkey" in reloaded.stdout and
            "TC_LOAD_FAILED" not in reloaded.stderr,
        "removed_entity_rejected_without_save_mutation":
            incompatible_load.returncode == 0 and
            "TC_LOAD_FAILED source=hotkey reason=TC save game references missing scene entities or joints" in incompatible_load.stderr and
            "TC_SAVE_LOADED" not in incompatible_load.stdout and
            bool(before_incompatible_load) and before_incompatible_load == after_incompatible_load,
        "removed_entity_cannot_overwrite_existing_save":
            incompatible_save.returncode == 0 and
            "TC_SAVE_FAILED source=hotkey reason=Existing save game references missing scene entities or joints:" in incompatible_save.stderr and
            "TC_SAVE_WRITTEN" not in incompatible_save.stdout and
            before_incompatible_load == after_incompatible_save and
            (backup.read_bytes() if backup.is_file() else b"") == backup_before_incompatible_save,
        "rejected_save_preserves_pending_recovery": pending.is_file() and
            pending.read_bytes() == pending_before_incompatible_save,
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "install_v1_scene": str(install_v1_scene), "install_v2_scene": str(updated_scene),
            "save": str(save), "backup": str(backup), "player_x_before": old_x,
            "player_x_after": new_x, "created_stdout": created.stdout[-600:],
            "upgraded_stdout": upgraded.stdout[-600:], "upgraded_stderr": upgraded.stderr[-600:],
            "reloaded_stdout": reloaded.stdout[-400:], "reloaded_stderr": reloaded.stderr[-400:],
            "incompatible_stderr": incompatible_load.stderr[-400:],
            "incompatible_save_stderr": incompatible_save.stderr[-400:]}
