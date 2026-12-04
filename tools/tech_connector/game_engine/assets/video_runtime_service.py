"""Portable animated-image decode, timing, sampling, and deterministic cooking."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Mapping

from PIL import Image, ImageSequence

from .asset_database_service import AssetDatabase, DerivedArtifact


class VideoRuntimeService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).resolve()
        self.database = database

    def inspect(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        suffix = record.source_path.suffix.casefold()
        if suffix not in {".gif", ".apng", ".png"}:
            raise ValueError(
                f"Portable video decode supports animated GIF/APNG sources; {suffix or 'this source format'} requires a configured movie decoder."
            )
        frames = _decode_frames(record.source_path)
        return {
            "schema": "tech_connector.video_runtime.v1", "asset_id": asset_id,
            "source_format": suffix.removeprefix("."), "width": frames[0]["width"],
            "height": frames[0]["height"], "frame_count": len(frames),
            "duration_ms": sum(frame["duration_ms"] for frame in frames),
            "frames": [{key: value for key, value in frame.items() if key != "rgba"} for frame in frames],
        }

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id)
        frames = _decode_frames(record.source_path)
        payload = {
            "schema": "tech_connector.video_runtime.v1", "platform": str(platform), "quality": str(quality),
            "width": frames[0]["width"], "height": frames[0]["height"],
            "frames": [
                {"duration_ms": frame["duration_ms"], "sha256": frame["sha256"],
                 "rgba_base64": base64.b64encode(frame["rgba"]).decode("ascii")}
                for frame in frames
            ],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(
            asset_id, f"video_runtime:{platform}:{quality}", encoded,
            metadata={"platform": platform, "quality": quality, "frame_count": len(frames),
                      "duration_ms": sum(frame["duration_ms"] for frame in frames)},
            extension=".tcvideo",
        )

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id)
        frames = _decode_frames(record.source_path)
        runtime = dict(context or {})
        duration = sum(frame["duration_ms"] for frame in frames)
        time_ms = max(0.0, float(runtime.get("time_ms", 0.0)))
        if bool(runtime.get("loop", True)) and duration > 0:
            time_ms %= duration
        else:
            time_ms = min(time_ms, max(0, duration - 1))
        elapsed = 0.0
        selected = len(frames) - 1
        for index, frame in enumerate(frames):
            elapsed += frame["duration_ms"]
            if time_ms < elapsed:
                selected = index
                break
        frame = frames[selected]
        result = {
            "schema": "tech_connector.video_runtime_frame.v1", "status": "succeeded",
            "frame_index": selected, "frame_sha256": frame["sha256"],
            "width": frame["width"], "height": frame["height"], "time_ms": time_ms,
        }
        sample = runtime.get("sample_pixel")
        if isinstance(sample, (list, tuple)) and len(sample) == 2:
            x = max(0, min(int(sample[0]), frame["width"] - 1))
            y = max(0, min(int(sample[1]), frame["height"] - 1))
            offset = (y * frame["width"] + x) * 4
            result["sampled_pixel"] = list(frame["rgba"][offset:offset + 4])
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != "tc.video":
            raise KeyError(asset_id)
        return record


def _decode_frames(path: Path) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    try:
        with Image.open(path) as image:
            for source_frame in ImageSequence.Iterator(image):
                rgba_image = source_frame.convert("RGBA")
                rgba = rgba_image.tobytes()
                duration = max(1, int(source_frame.info.get("duration", image.info.get("duration", 100)) or 100))
                frames.append({
                    "width": rgba_image.width, "height": rgba_image.height,
                    "duration_ms": duration, "rgba": rgba,
                    "sha256": hashlib.sha256(rgba).hexdigest(),
                })
    except (OSError, ValueError) as exc:
        raise ValueError(f"Video source could not be decoded as an animated image: {path.name}") from exc
    if not frames:
        raise ValueError("Video source contains no decodable frames.")
    return frames


__all__ = ["VideoRuntimeService"]
