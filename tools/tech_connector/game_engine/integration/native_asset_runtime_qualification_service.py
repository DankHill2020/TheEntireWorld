"""Executable native qualification for media, audio, and specialist geometry foundations."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
from pathlib import Path
import shutil
import struct
import time
import wave
from typing import Any

import numpy as np
from PIL import Image

from tech_connector.game_engine.scene.offline_scene_conversion_service import (
    find_mayapy_executable, find_unreal_command_executable,
)


NATIVE_ASSET_RUNTIME_QUALIFICATION_SCHEMA = "tech_connector.native_asset_runtime_qualification.v1"


def _timed(operation):
    started = time.perf_counter(); value = operation()
    return value, (time.perf_counter() - started) * 1000.0


def _media_codec_check(output_dir: Path) -> dict[str, Any]:
    frames = [Image.new("RGB", (96, 64), (index * 30, 40, 255 - index * 25)) for index in range(8)]
    gif_path = output_dir / "codec_roundtrip.gif"
    _, encode_ms = _timed(lambda: frames[0].save(gif_path, save_all=True, append_images=frames[1:], duration=40, loop=0))

    def decode() -> tuple[int, str]:
        decoded = Image.open(gif_path); hashes = []
        for index in range(getattr(decoded, "n_frames", 1)):
            decoded.seek(index); hashes.append(hashlib.sha256(decoded.convert("RGB").tobytes()).hexdigest())
        return len(hashes), hashlib.sha256("".join(hashes).encode("ascii")).hexdigest()

    (frame_count, digest), decode_ms = _timed(decode)
    passed = frame_count == 8 and gif_path.stat().st_size > 0
    return {"status": "passed" if passed else "failed", "backend": "Pillow/GIF", "frames": frame_count,
            "encode_ms": round(encode_ms, 3), "decode_ms": round(decode_ms, 3), "sha256": digest,
            "artifact": str(gif_path)}


def _pcm_audio_check(output_dir: Path) -> dict[str, Any]:
    sample_rate, frame_count, frequency = 48000, 48000, 440.0
    samples = [int(math.sin(2.0 * math.pi * frequency * index / sample_rate) * 24000) for index in range(frame_count)]
    wave_path = output_dir / "pcm_roundtrip.wav"

    def write_audio() -> None:
        with wave.open(str(wave_path), "wb") as stream:
            stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(sample_rate)
            stream.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    _, write_ms = _timed(write_audio)

    def read_and_process() -> tuple[int, float, float, str]:
        with wave.open(str(wave_path), "rb") as stream:
            payload = stream.readframes(stream.getnframes()); rate = stream.getframerate()
        decoded = np.frombuffer(payload, dtype="<i2").astype(np.float64)
        input_rms = float(np.sqrt(np.mean(decoded * decoded)))
        processed = np.clip(decoded * 1.5, -20000, 20000).astype("<i2")
        output_rms = float(np.sqrt(np.mean(processed.astype(np.float64) ** 2)))
        return rate, input_rms, output_rms, hashlib.sha256(processed.tobytes()).hexdigest()

    (rate, input_rms, output_rms, digest), process_ms = _timed(read_and_process)
    passed = rate == sample_rate and output_rms > input_rms and wave_path.stat().st_size > frame_count * 2
    return {"status": "passed" if passed else "failed", "backend": "stdlib wave + NumPy PCM",
            "sample_rate": rate, "frames": frame_count, "input_rms": round(input_rms, 3),
            "output_rms": round(output_rms, 3), "write_ms": round(write_ms, 3),
            "process_ms": round(process_ms, 3), "sha256": digest, "artifact": str(wave_path)}


def _geometry_streaming_check() -> dict[str, Any]:
    rng = np.random.default_rng(90210)

    def point_cloud() -> dict[str, Any]:
        points = rng.normal(size=(250000, 3)).astype(np.float32)
        chunks = [points[index:index + 50000] for index in range(0, len(points), 50000)]
        bounds = [[float(min(chunk[:, axis].min() for chunk in chunks)), float(max(chunk[:, axis].max() for chunk in chunks))] for axis in range(3)]
        return {"points": len(points), "chunks": len(chunks), "bounds": bounds, "sha256": hashlib.sha256(points.tobytes()).hexdigest()}

    point_result, point_ms = _timed(point_cloud)

    def heightfield() -> dict[str, Any]:
        y, x = np.mgrid[-1:1:256j, -1:1:256j]; heights = np.sin(x * math.pi * 3) * np.cos(y * math.pi * 2)
        gy, gx = np.gradient(heights); normals = np.dstack((-gx, np.ones_like(heights), -gy)); normals /= np.linalg.norm(normals, axis=2, keepdims=True)
        return {"samples": int(heights.size), "triangles": int((255 * 255) * 2), "normal_length_mean": float(np.linalg.norm(normals, axis=2).mean())}

    height_result, height_ms = _timed(heightfield)

    def volume() -> dict[str, Any]:
        z, y, x = np.mgrid[-1:1:64j, -1:1:64j, -1:1:64j]; sdf = np.sqrt(x * x + y * y + z * z) - 0.62
        boundary = np.count_nonzero(np.abs(sdf) < 0.035)
        return {"voxels": int(sdf.size), "surface_band_voxels": int(boundary), "minimum": float(sdf.min()), "maximum": float(sdf.max())}

    volume_result, volume_ms = _timed(volume)
    passed = (point_result["points"] == 250000 and point_result["chunks"] == 5
              and abs(height_result["normal_length_mean"] - 1.0) < 1e-9 and volume_result["surface_band_voxels"] > 0)
    return {"status": "passed" if passed else "failed", "backend": "NumPy native arrays",
            "point_cloud": point_result, "heightfield": height_result, "volume": volume_result,
            "point_cloud_ms": round(point_ms, 3), "heightfield_ms": round(height_ms, 3), "volume_ms": round(volume_ms, 3)}


def _backend_inventory() -> dict[str, Any]:
    mayapy, unreal = find_mayapy_executable(), find_unreal_command_executable()
    reality_capture = Path(r"C:\Program Files\Epic Games\RealityCapture_1.5\AppProxy.exe")
    def pending(available: bool, *, path: str = "", reason: str) -> dict[str, Any]:
        result: dict[str, Any] = {
            "available": available,
            "status": "not_run",
            "reason": reason,
        }
        if path:
            result["path"] = path
        return result

    ffmpeg = shutil.which("ffmpeg")
    openimageio = shutil.which("oiiotool")
    pdal = shutil.which("pdal")
    blender = shutil.which("blender")
    cad_kernel = bool(importlib.util.find_spec("OCP") or importlib.util.find_spec("cadquery"))
    open3d = bool(importlib.util.find_spec("open3d"))
    audio_backend = bool(importlib.util.find_spec("sounddevice") or importlib.util.find_spec("pyaudio"))
    capture_backend = bool(importlib.util.find_spec("cv2"))
    return {
        "ffmpeg": pending(bool(ffmpeg), path=str(ffmpeg or ""), reason="Codec encode/decode matrix has not executed."),
        "openimageio": pending(bool(openimageio), path=str(openimageio or ""), reason="Production image format matrix has not executed."),
        "audio_device_backend": pending(audio_backend, reason="No physical output/input device and latency loopback has executed."),
        "capture_device_backend": pending(capture_backend, reason="No camera, deck or capture-card session has executed."),
        "pdal": pending(bool(pdal), path=str(pdal or ""), reason="Point-cloud file and streaming adapter has not executed."),
        "open3d": pending(open3d, reason="Point-cloud spatial index and renderer adapter has not executed."),
        "cad_kernel": pending(cad_kernel, reason="B-Rep import and tessellation matrix has not executed."),
        "reality_capture": pending(reality_capture.is_file(), path=str(reality_capture) if reality_capture.is_file() else "", reason="Photogrammetry solve and interchange round trip has not executed."),
        "maya": pending(bool(mayapy), path=str(mayapy or ""), reason="Native Maya scene round trip has not executed in this receipt."),
        "unreal": pending(bool(unreal), path=str(unreal or ""), reason="Unreal import, cook and runtime adapter has not executed in this receipt."),
        "blender": pending(bool(blender), path=str(blender or ""), reason="Native Blender scene round trip has not executed in this receipt."),
    }


def qualify_native_asset_runtime(output_dir: str | Path) -> dict[str, Any]:
    target = Path(output_dir).expanduser().resolve(); target.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    checks = {
        "media_image_codec": _media_codec_check(target),
        "audio_pcm_dsp": _pcm_audio_check(target),
        "geometry_streaming": _geometry_streaming_check(),
    }
    status = "passed" if all(row["status"] == "passed" for row in checks.values()) else "failed"
    receipt = {"schema": NATIVE_ASSET_RUNTIME_QUALIFICATION_SCHEMA, "status": status,
               "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3), "checks": checks,
               "backend_inventory": _backend_inventory(),
               "qualified_capabilities": [key for key, row in checks.items() if row["status"] == "passed"],
               "qualification_boundary": "Only executed TC-native foundations are passed; external codecs, devices, DCCs and engines remain not_run."}
    report = target / "native_asset_runtime_qualification.json"
    report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt["report"] = str(report)
    return receipt


__all__ = ["NATIVE_ASSET_RUNTIME_QUALIFICATION_SCHEMA", "qualify_native_asset_runtime"]
