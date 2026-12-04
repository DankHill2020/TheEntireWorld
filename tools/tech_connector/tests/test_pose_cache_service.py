from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest

from tech_connector.game_engine.assets.pose_cache_service import (
    compress_pose_cache,
    materialize_pose_cache,
    pose_cache_metadata,
    read_pose_cache,
    read_pose_cache_frames,
)


def _raw_cache(path: Path, frames: int = 73, joints: int = 5) -> bytes:
    values = np.arange(frames * joints * 16, dtype=np.float32).reshape((frames, joints, 4, 4))
    # Repeated affine structure makes this representative of real matrix caches.
    values[:, :, 3, 3] = 1.0
    payload = values.tobytes()
    path.write_bytes(payload)
    return payload


def test_compressed_pose_cache_round_trips_and_streams_only_requested_frames(tmp_path: Path):
    source = tmp_path / "walk.pose.f32"
    payload = _raw_cache(source)
    cache = tmp_path / "walk.pose.tcpc"
    result = compress_pose_cache(source, cache, frame_count=73, joint_count=5, chunk_frames=8)

    assert read_pose_cache(cache, expected_sha256=hashlib.sha256(payload).hexdigest()) == payload
    bytes_per_frame = 5 * 16 * 4
    assert read_pose_cache_frames(cache, 7, 11) == payload[7 * bytes_per_frame:18 * bytes_per_frame]
    assert result["compressed_sha256"] == hashlib.sha256(cache.read_bytes()).hexdigest()
    assert pose_cache_metadata(cache)["chunk_frames"] == 8


def test_compressed_pose_cache_detects_chunk_damage(tmp_path: Path):
    source = tmp_path / "idle.pose.f32"
    _raw_cache(source)
    cache = tmp_path / "idle.pose.tcpc"
    compress_pose_cache(source, cache, frame_count=73, joint_count=5, chunk_frames=8)
    damaged = bytearray(cache.read_bytes())
    damaged[-12] ^= 0x7F
    cache.write_bytes(damaged)

    with pytest.raises(ValueError, match="corrupt"):
        read_pose_cache(cache)


def test_materialize_pose_cache_preserves_native_runtime_contract(tmp_path: Path):
    source = tmp_path / "run.pose.f32"
    payload = _raw_cache(source)
    cache = tmp_path / "run.pose.tcpc"
    compress_pose_cache(source, cache, frame_count=73, joint_count=5)
    runtime = tmp_path / "Runtime" / "run.pose.f32"

    assert materialize_pose_cache(cache, runtime, expected_sha256=hashlib.sha256(payload).hexdigest()) == runtime
    assert runtime.read_bytes() == payload


def test_pose_cache_rejects_invalid_dimensions_and_ranges(tmp_path: Path):
    source = tmp_path / "bad.pose.f32"
    _raw_cache(source)
    cache = tmp_path / "bad.pose.tcpc"
    with pytest.raises(ValueError, match="dimensions"):
        compress_pose_cache(source, cache, frame_count=72, joint_count=5)
    compress_pose_cache(source, cache, frame_count=73, joint_count=5)
    with pytest.raises(IndexError, match="out of bounds"):
        read_pose_cache_frames(cache, 72, 2)
