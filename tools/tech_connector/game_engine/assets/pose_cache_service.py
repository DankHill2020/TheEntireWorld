"""Versioned, integrity-checked storage for streamed animation pose caches."""

from __future__ import annotations

import hashlib
from functools import lru_cache
import json
import lzma
from pathlib import Path
import struct
from typing import Any


POSE_CACHE_SCHEMA = "tech_connector.pose_cache.v1"
POSE_CACHE_SUFFIX = ".pose.tcpc"
_MAGIC = b"TCPOSE1\0"
_HEADER = struct.Struct("<8sI")
_MAX_HEADER_BYTES = 8 * 1024 * 1024


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _read_header(path: Path) -> tuple[dict[str, Any], int]:
    with path.open("rb") as stream:
        prefix = stream.read(_HEADER.size)
        if len(prefix) != _HEADER.size:
            raise ValueError(f"Pose cache header is truncated: {path}")
        magic, header_size = _HEADER.unpack(prefix)
        if magic != _MAGIC:
            raise ValueError(f"Unsupported pose cache format: {path}")
        if header_size <= 0 or header_size > _MAX_HEADER_BYTES:
            raise ValueError(f"Pose cache header size is invalid: {path}")
        encoded = stream.read(header_size)
    if len(encoded) != header_size:
        raise ValueError(f"Pose cache metadata is truncated: {path}")
    try:
        metadata = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Pose cache metadata is invalid: {path}") from exc
    if metadata.get("schema") != POSE_CACHE_SCHEMA or metadata.get("codec") != "lzma":
        raise ValueError(f"Unsupported pose cache contract: {path}")
    payload_offset = _HEADER.size + header_size
    try:
        frames = int(metadata["frame_count"]); joints = int(metadata["joint_count"])
        chunk_frames = int(metadata["chunk_frames"]); chunks = list(metadata["chunks"])
        bytes_per_frame = joints * 16 * 4
        expected_chunks = (frames + chunk_frames - 1) // chunk_frames
        if not (0 < frames <= 100_000 and 0 < joints <= 10_000 and 0 < chunk_frames <= 1024):
            raise ValueError
        if int(metadata["uncompressed_bytes"]) != frames * bytes_per_frame or len(chunks) != expected_chunks:
            raise ValueError
        compressed_cursor = 0; decoded_cursor = 0
        for index, chunk in enumerate(chunks):
            compressed_size = int(chunk["compressed_bytes"]); decoded_size = int(chunk["uncompressed_bytes"])
            expected_decoded = min(chunk_frames, frames - index * chunk_frames) * bytes_per_frame
            if (int(chunk["offset"]) != compressed_cursor or compressed_size <= 0 or
                    decoded_size != expected_decoded or len(str(chunk["sha256"])) != 64):
                raise ValueError
            compressed_cursor += compressed_size; decoded_cursor += decoded_size
        if decoded_cursor != frames * bytes_per_frame or payload_offset + compressed_cursor != path.stat().st_size:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
        raise ValueError(f"Pose cache metadata is inconsistent: {path}") from exc
    return metadata, payload_offset


def compress_pose_cache(
    source: str | Path,
    destination: str | Path,
    *,
    frame_count: int,
    joint_count: int,
    chunk_frames: int = 32,
    preset: int = 3,
) -> dict[str, Any]:
    """Compress a float32 matrix cache into independently readable frame chunks."""
    source_path = Path(source)
    destination_path = Path(destination)
    payload = source_path.read_bytes()
    bytes_per_frame = int(joint_count) * 16 * 4
    expected = int(frame_count) * bytes_per_frame
    if frame_count <= 0 or joint_count <= 0 or len(payload) != expected:
        raise ValueError(
            f"Pose cache dimensions do not match its bytes: expected {expected}, found {len(payload)}"
        )
    if chunk_frames <= 0 or chunk_frames > 1024:
        raise ValueError("Pose cache chunk_frames must be between 1 and 1024")
    chunks: list[dict[str, Any]] = []
    compressed_parts: list[bytes] = []
    offset = 0
    chunk_bytes = bytes_per_frame * int(chunk_frames)
    for start in range(0, len(payload), chunk_bytes):
        raw = payload[start:start + chunk_bytes]
        compressed = lzma.compress(raw, format=lzma.FORMAT_XZ, preset=int(preset))
        chunks.append({
            "offset": offset,
            "compressed_bytes": len(compressed),
            "uncompressed_bytes": len(raw),
            "sha256": _digest(raw),
        })
        compressed_parts.append(compressed)
        offset += len(compressed)
    metadata: dict[str, Any] = {
        "schema": POSE_CACHE_SCHEMA,
        "codec": "lzma",
        "dtype": "float32-le",
        "matrix_layout": "frame,joint,4,4",
        "frame_count": int(frame_count),
        "joint_count": int(joint_count),
        "chunk_frames": int(chunk_frames),
        "uncompressed_bytes": len(payload),
        "uncompressed_sha256": _digest(payload),
        "chunks": chunks,
    }
    encoded = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination_path.with_name(destination_path.name + ".tmp")
    with temporary.open("wb") as stream:
        stream.write(_HEADER.pack(_MAGIC, len(encoded)))
        stream.write(encoded)
        for part in compressed_parts:
            stream.write(part)
    temporary.replace(destination_path)
    metadata["compressed_bytes"] = destination_path.stat().st_size
    metadata["compressed_sha256"] = _digest(destination_path.read_bytes())
    return metadata


def pose_cache_metadata(path: str | Path) -> dict[str, Any]:
    metadata, _ = _read_header(Path(path))
    return metadata


@lru_cache(maxsize=64)
def _read_chunk_cached(
    path: str, file_size: int, modified_ns: int, payload_offset: int, chunk_index: int,
    offset: int, compressed_bytes: int, uncompressed_bytes: int, sha256: str,
) -> bytes:
    # Size and modification time are part of the key, so replacing a cache cannot
    # return stale animation data while keeping hot sequential playback cheap.
    del file_size, modified_ns
    with Path(path).open("rb") as stream:
        stream.seek(payload_offset + offset)
        compressed = stream.read(compressed_bytes)
    if len(compressed) != compressed_bytes:
        raise ValueError("compressed payload is truncated")
    try:
        raw = lzma.decompress(compressed, format=lzma.FORMAT_XZ)
    except lzma.LZMAError as exc:
        raise ValueError("compressed payload is invalid") from exc
    if len(raw) != uncompressed_bytes or _digest(raw) != sha256:
        raise ValueError("chunk integrity check failed")
    return raw


def read_pose_cache_frames(path: str | Path, start_frame: int = 0, frame_count: int | None = None) -> bytes:
    """Read only the compressed chunks needed for a contiguous frame range."""
    cache_path = Path(path)
    metadata, payload_offset = _read_header(cache_path)
    total_frames = int(metadata["frame_count"])
    joint_count = int(metadata["joint_count"])
    chunk_frames = int(metadata["chunk_frames"])
    count = total_frames - int(start_frame) if frame_count is None else int(frame_count)
    if start_frame < 0 or count < 0 or start_frame + count > total_frames:
        raise IndexError("Pose cache frame range is out of bounds")
    if count == 0:
        return b""
    first_chunk = int(start_frame) // chunk_frames
    last_chunk = (int(start_frame) + count - 1) // chunk_frames
    decoded: list[bytes] = []
    chunks = list(metadata.get("chunks") or ())
    stat = cache_path.stat()
    for chunk_index in range(first_chunk, last_chunk + 1):
        try:
            chunk = chunks[chunk_index]
            decoded.append(_read_chunk_cached(
                str(cache_path), stat.st_size, stat.st_mtime_ns, payload_offset, chunk_index,
                int(chunk["offset"]), int(chunk["compressed_bytes"]),
                int(chunk["uncompressed_bytes"]), str(chunk["sha256"]),
            ))
        except (IndexError, KeyError, ValueError) as exc:
            raise ValueError(f"Pose cache chunk {chunk_index} is corrupt: {cache_path}") from exc
    bytes_per_frame = joint_count * 16 * 4
    leading_frames = int(start_frame) - first_chunk * chunk_frames
    begin = leading_frames * bytes_per_frame
    end = begin + count * bytes_per_frame
    return b"".join(decoded)[begin:end]


def read_pose_cache(path: str | Path, *, expected_sha256: str = "") -> bytes:
    cache_path = Path(path)
    if cache_path.suffix.casefold() != ".tcpc":
        payload = cache_path.read_bytes()
    else:
        payload = read_pose_cache_frames(cache_path)
        metadata = pose_cache_metadata(cache_path)
        if _digest(payload) != metadata["uncompressed_sha256"]:
            raise ValueError(f"Pose cache integrity check failed: {cache_path}")
    if expected_sha256 and _digest(payload) != expected_sha256:
        raise ValueError(f"Pose cache content hash failed: {cache_path}")
    return payload


def materialize_pose_cache(source: str | Path, destination: str | Path, *, expected_sha256: str = "") -> Path:
    """Atomically materialize a runtime-native float stream from a bundled cache."""
    destination_path = Path(destination)
    payload = read_pose_cache(source, expected_sha256=expected_sha256)
    if destination_path.is_file() and _digest(destination_path.read_bytes()) == _digest(payload):
        return destination_path
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination_path.with_name(destination_path.name + ".tmp")
    temporary.write_bytes(payload)
    temporary.replace(destination_path)
    return destination_path
