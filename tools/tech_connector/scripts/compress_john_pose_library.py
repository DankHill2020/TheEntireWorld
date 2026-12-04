"""Migrate a John motion library from raw float caches to streamed TC pose caches."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tech_connector.game_engine.assets.pose_cache_service import (  # noqa: E402
    POSE_CACHE_SCHEMA,
    compress_pose_cache,
    read_pose_cache,
)


def migrate(directory: str | Path) -> dict:
    root = Path(directory).resolve()
    manifest_path = root / "library.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    joint_count = len(manifest.get("joint_names") or ())
    if manifest.get("schema") != "tech_connector.john_pose_library.v1" or joint_count <= 0:
        raise ValueError("Expected a John pose library with a declared skeleton")
    raw_paths: list[Path] = []
    total_raw = total_compressed = 0
    for role, metadata in sorted(manifest["clips"].items()):
        source = (root / str(metadata["file"])).resolve()
        if source.parent != root:
            raise ValueError(f"Motion file escapes its library: {source}")
        raw_sha256 = str(metadata.get("uncompressed_sha256") or metadata["sha256"])
        if source.suffix.casefold() == ".tcpc":
            payload = read_pose_cache(source, expected_sha256=raw_sha256)
            total_raw += len(payload); total_compressed += source.stat().st_size
            continue
        if hashlib.sha256(source.read_bytes()).hexdigest() != raw_sha256:
            raise ValueError(f"Raw pose cache hash changed: {role}")
        destination = root / f"{role}.pose.tcpc"
        result = compress_pose_cache(
            source, destination, frame_count=int(metadata["frames"]),
            joint_count=joint_count, chunk_frames=32, preset=3,
        )
        if read_pose_cache(destination, expected_sha256=raw_sha256) != source.read_bytes():
            raise ValueError(f"Compressed pose cache did not round-trip exactly: {role}")
        metadata.update({
            "file": destination.name,
            "runtime_file": f"{role}.pose.f32",
            "sha256": result["compressed_sha256"],
            "uncompressed_sha256": result["uncompressed_sha256"],
            "uncompressed_bytes": result["uncompressed_bytes"],
            "compressed_bytes": result["compressed_bytes"],
            "pose_cache_schema": result["schema"],
            "codec": result["codec"],
            "chunk_frames": result["chunk_frames"],
        })
        total_raw += int(result["uncompressed_bytes"])
        total_compressed += int(result["compressed_bytes"])
        raw_paths.append(source)
    manifest["pose_cache_storage"] = {
        "schema": POSE_CACHE_SCHEMA,
        "codec": "lzma",
        "chunk_frames": 32,
        "clip_count": len(manifest["clips"]),
        "uncompressed_bytes": total_raw,
        "compressed_bytes": total_compressed,
        "saved_bytes": total_raw - total_compressed,
        "compression_ratio": total_compressed / max(1, total_raw),
        "runtime_policy": "materialize_selected_clips_only",
    }
    temporary = manifest_path.with_name("library.json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temporary.replace(manifest_path)
    # Removal is deliberately last: every replacement and the manifest are durable.
    for source in raw_paths:
        source.unlink()
    return manifest["pose_cache_storage"]


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        ROOT / "tech_connector" / "game_engine" / "assets" / "builtin" /
        "default_character" / "motions"
    )
    print(json.dumps(migrate(target), indent=2))
