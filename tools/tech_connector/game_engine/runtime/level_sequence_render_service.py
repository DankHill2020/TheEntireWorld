from __future__ import annotations

"""Executable native Level Sequence image-sequence rendering."""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import uuid
from typing import Any, Callable, Mapping
from urllib.parse import unquote

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.sequence_asset_service import (
    SequenceAssetService,
    build_render_jobs,
    evaluate_sequence,
    validate_sequence,
)
from tech_connector.game_engine.runtime.tc_player_build_service import build_windows_player
from tech_connector.game_engine.runtime.media_production_runtime_service import execute_media_production


RunProcess = Callable[..., subprocess.CompletedProcess[str]]


class LevelSequenceRenderService:
    """Render sequence frames through the real native player renderer."""

    def __init__(self, project_root: str | Path, database: AssetDatabase, *, runner: RunProcess = subprocess.run) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.sequences = SequenceAssetService(self.project_root, database)
        self.runner = runner

    def render(
        self, sequence_asset_id: str, output_directory: str | Path, *,
        scene_path: str | Path = "", player_executable: str | Path | None = None,
        resolution: tuple[int, int] | list[int] | None = None, frame_step: int = 1,
        overwrite_existing: bool | None = None, timeout_seconds: float = 600.0,
    ) -> dict[str, Any]:
        values = self.sequences.properties(sequence_asset_id)
        errors = [issue.message for issue in validate_sequence(values) if issue.severity == "error"]
        if errors:
            raise ValueError("Level Sequence render validation failed: " + "; ".join(errors))
        playback = dict(values.get("playback_range") or {})
        start, end = int(playback.get("start") or 0), int(playback.get("end") or 0)
        step = max(1, int(frame_step))
        frames = list(range(start, end, step))
        if not frames:
            raise ValueError("Level Sequence render range contains no frames.")
        if len(frames) > 10_000:
            raise ValueError("Level Sequence render exceeds the 10,000-frame safety limit.")
        settings = dict(values.get("render_settings") or {})
        size = list(resolution or settings.get("resolution") or (1920, 1080))
        width, height = max(320, int(size[0])), max(240, int(size[1]))
        overwrite = bool(settings.get("overwrite_existing", False) if overwrite_existing is None else overwrite_existing)
        output = Path(output_directory).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        manifest_path = output / "level_sequence_render.json"
        if manifest_path.exists() and not overwrite:
            raise FileExistsError(f"Render manifest already exists: {manifest_path}")
        if not overwrite:
            conflicts = [output / "frames" / f"frame_{frame:06d}.bmp" for frame in frames]
            existing = next((path for path in conflicts if path.exists()), None)
            if existing is not None:
                raise FileExistsError(f"Render frame already exists: {existing}")
        stage = output.parent / f".{output.name}.tc_render_{uuid.uuid4().hex}"
        stage.mkdir(parents=True, exist_ok=False)
        package_cache: dict[Path, tuple[Path, Path, Path]] = {}
        rendered: list[dict[str, Any]] = []
        try:
            for frame in frames:
                evaluation = evaluate_sequence(values, frame)
                source_scene = self._scene_for_frame(values, evaluation, explicit=scene_path)
                package, executable, manifest = package_cache.get(source_scene, (None, None, None))
                if package is None:
                    package = stage / "packages" / f"scene_{len(package_cache):03d}"
                    receipt = build_windows_player(source_scene, package, player_executable=player_executable)
                    executable, manifest = Path(receipt.player_executable), Path(receipt.runtime_manifest)
                    package_cache[source_scene] = (package, executable, manifest)
                frame_manifest = package / "Content" / f"frame_{frame:06d}.tcruntime"
                shutil.copy2(manifest, frame_manifest)
                self._apply_camera(frame_manifest, evaluation)
                destination = stage / "frames" / f"frame_{frame:06d}.bmp"
                destination.parent.mkdir(parents=True, exist_ok=True)
                command = [
                    str(executable), "--scene", str(frame_manifest), "--renderer", "d3d11",
                    "--require-renderer", "--frames", str(frame + 2),
                    "--screenshot", str(destination), "--screenshot-frame", str(frame + 1),
                    "--window-width", str(width), "--window-height", str(height), "--borderless",
                ]
                completed = self.runner(
                    command, cwd=str(package), capture_output=True, text=True,
                    timeout=max(1.0, float(timeout_seconds)), check=False,
                )
                if completed.returncode != 0:
                    raise RuntimeError(
                        f"Native sequence render failed at frame {frame} with exit code {completed.returncode}: "
                        + str(completed.stderr or completed.stdout)[-2000:]
                    )
                actual_width, actual_height = _validate_bmp(destination)
                if (actual_width, actual_height) != (width, height):
                    raise RuntimeError(
                        f"Native renderer returned {actual_width}x{actual_height}; expected {width}x{height}."
                    )
                rendered.append({
                    "frame": frame, "file": destination.name, "width": actual_width,
                    "height": actual_height, "sha256": _sha256(destination),
                    "scene": str(source_scene),
                })
            frames_directory = output / "frames"
            frames_directory.mkdir(parents=True, exist_ok=True)
            for row in rendered:
                row["path"] = str(frames_directory / row["file"])
            result = {
                "schema": "tech_connector.level_sequence_render.v1", "status": "completed",
                "sequence_asset_id": sequence_asset_id, "frame_count": len(rendered),
                "start_frame": start, "end_frame": end, "frame_step": step,
                "resolution": [width, height], "format": "bmp", "frames": rendered,
                "render_jobs": list(build_render_jobs(values)), "output_directory": str(output),
                "renderer": "native_d3d11_player", "real_frames": True,
            }
            result["manifest"] = str(manifest_path)
            staged_manifest = stage / "level_sequence_render.json"
            staged_manifest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            backups: list[tuple[Path, Path]] = []
            committed: list[Path] = []
            try:
                for row in rendered:
                    source = stage / "frames" / row["file"]
                    target = frames_directory / row["file"]
                    if target.exists():
                        backup = stage / "backups" / "frames" / row["file"]
                        backup.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(target, backup)
                        backups.append((backup, target))
                    os.replace(source, target)
                    committed.append(target)
                    row["path"] = str(target)
                if manifest_path.exists():
                    backup = stage / "backups" / manifest_path.name
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(manifest_path, backup)
                    backups.append((backup, manifest_path))
                os.replace(staged_manifest, manifest_path)
                committed.append(manifest_path)
            except Exception:
                for target in reversed(committed):
                    target.unlink(missing_ok=True)
                for backup, target in reversed(backups):
                    if backup.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(backup, target)
                raise
            return result
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _scene_for_frame(
        self, values: Mapping[str, Any], evaluation: Mapping[str, Any], *, explicit: str | Path,
    ) -> Path:
        if str(explicit):
            candidate = Path(explicit).expanduser().resolve()
        else:
            level_ids = [
                str(row.get("level_asset_id") or "")
                for row in evaluation.get("level_blends") or () if row.get("level_asset_id")
            ]
            if not level_ids:
                configured = str(dict(values.get("render_settings") or {}).get("scene_asset_id") or "")
                if configured:
                    level_ids = [configured]
            if len(set(level_ids)) != 1:
                raise ValueError("Rendering requires one active Level Blend scene or an explicit scene_path.")
            record = self.database.asset(level_ids[0])
            if record is None or record.asset_type != "tc.level":
                raise ValueError(f"Sequence render Level is unavailable: {level_ids[0]}")
            candidate = record.source_path.resolve()
        if not candidate.is_file() or candidate.suffix.casefold() != ".tcscene":
            raise ValueError(f"Sequence rendering requires a native .tcscene source: {candidate}")
        return candidate

    @staticmethod
    def _apply_camera(manifest: Path, evaluation: Mapping[str, Any]) -> None:
        cut = evaluation.get("camera_cut")
        if not isinstance(cut, Mapping):
            return
        binding = cut.get("binding")
        camera = str(dict(binding or {}).get("object_id") or "")
        if not camera:
            raise ValueError("Active camera cut has no runtime camera object_id binding.")
        lines = manifest.read_text(encoding="utf-8").splitlines()
        found = False
        channels = {}
        sensor = cut.get("sensor_size") or dict(binding or {}).get("sensor_size")
        for section in evaluation.get("active_sections") or ():
            if section.get("track_type") != "camera":
                continue
            if str(dict(section.get("binding") or {}).get("object_id") or "") != camera:
                continue
            channels.update(section.get("evaluated_channels") or {})
            sensor = sensor or section.get("sensor_size")
        channels.update(cut.get("evaluated_channels") or {})
        for index, line in enumerate(lines):
            row = line.split("\t")
            if len(row) < 2:
                continue
            entity = unquote(row[1])
            if row[0] == "CAMERA" and len(row) >= 6:
                row[5] = "1" if entity == camera else "0"
                if entity == camera:
                    found = True
                    if channels.get("focal_length") is not None:
                        focal = float(channels["focal_length"])
                        size = tuple(map(float, sensor or (36.0, 24.0)))
                        if len(size) != 2 or not all(math.isfinite(v) and v > 0.0 for v in (*size, focal)):
                            raise ValueError("A camera cut requires positive finite focal length and sensor dimensions.")
                        profile = execute_media_production(
                            "tc.camera_profile", {"focal_length": focal, "sensor_size": size},
                        )
                        row[2] = str(profile["vertical_fov_degrees"])
                    for key, offset in (("look_at.x", 6), ("look_at.y", 7), ("look_at.z", 8)):
                        if channels.get(key) is not None and len(row) > offset:
                            row[offset] = str(float(channels[key]))
                lines[index] = "\t".join(row)
            elif row[0] == "TRANSFORM" and entity == camera and len(row) >= 11:
                for key, offset in (
                    ("translation.x", 2), ("translation.y", 3), ("translation.z", 4),
                    ("rotation.x", 5), ("rotation.y", 6), ("rotation.z", 7),
                    ("scale.x", 8), ("scale.y", 9), ("scale.z", 10),
                ):
                    if channels.get(key) is not None:
                        row[offset] = str(float(channels[key]))
                lines[index] = "\t".join(row)
        if not found:
            raise ValueError(f"Camera cut binding '{camera}' is not a CAMERA entity in the runtime scene.")
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _validate_bmp(path: Path) -> tuple[int, int]:
    if not path.is_file() or path.stat().st_size <= 54:
        raise RuntimeError(f"Native renderer did not create a valid frame: {path}")
    header = path.read_bytes()[:54]
    if header[:2] != b"BM":
        raise RuntimeError(f"Native renderer output is not a BMP frame: {path}")
    width, height = struct.unpack_from("<ii", header, 18)
    if width <= 0 or height == 0:
        raise RuntimeError(f"Native renderer output has invalid dimensions: {path}")
    return int(width), abs(int(height))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = ["LevelSequenceRenderService"]
