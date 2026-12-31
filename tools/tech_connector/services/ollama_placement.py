"""Local placement based on measured model footprints and live desktop headroom.

A tag alone cannot identify a quantization. Uncalibrated runtimes, remote
servers and explicit user settings keep their existing placement policy.
"""
from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time


@dataclass(frozen=True)
class Footprint:
    digest: str
    layers: int
    full_mib: int
    layer_mib: int
    fixed_mib: int
    kv_mib: int


# Windows CUDA, single slot, 16K. Measured Q4_K_M, including scratch and driver
# margin. Budget the larger F16 KV by default even if the server uses Q8.
_PROFILES = {
    "qwen2.5-coder:7b": Footprint(
        "dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364",
        29, 5120, 166, 448, 448,
    ),
}
_RESERVE_MIB = 1024
_recent = {}


def choose_layers(profile, free_mib, *, context, resident_mib=0, previous=None):
    """Count only this same model's verified CUDA allocation as reusable."""
    if not 0 < context <= 16384 or free_mib < 0 or resident_mib < 0:
        return None
    available = free_mib + resident_mib - _RESERVE_MIB
    if available >= profile.full_mib + profile.kv_mib:
        target = profile.layers
    else:
        per_layer = profile.layer_mib + (profile.kv_mib + profile.layers - 1) // profile.layers
        target = min(profile.layers - 1, max(0, (available - profile.fixed_mib) // per_layer))
    if previous is not None and resident_mib and free_mib >= _RESERVE_MIB:
        # Minor fluctuations must not repeatedly evict a usable warm worker.
        if target <= previous or (target < profile.layers and target - previous < 3):
            return previous
    return target


def _gpu_memory():
    # Invoke only on the serialized inference thread, never the UI thread.
    binary = Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"
    result = subprocess.run([str(binary), "--query-gpu=name,memory.total,memory.free",
                             "--format=csv,noheader,nounits"], capture_output=True, text=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            timeout=0.8, check=True)
    fields = [x.strip() for x in result.stdout.strip().split(",")]
    if len(fields) != 3:
        return None
    name, total, free = fields
    if (name != "NVIDIA GeForce RTX 3060 Ti" or total != "8192"
            or not free.isdecimal() or int(free) > int(total)):
        return None
    return int(free)


def _inventory(port, endpoint):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=0.25)
    try:
        client.request("GET", "/api/" + endpoint)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("Unavailable placement metadata")
        rows = json.loads(response.read(1024 * 1024))["models"]
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Invalid placement metadata")
        return rows
    finally:
        client.close()


def automatic_layers(model, options):
    """Estimate at admission and reuse a stable choice within a burst of calls."""
    profile = _PROFILES.get(model)
    # An unspecified warmup uses the server's own context, which can be
    # larger than our measured limit. The chat path supplies its wire default.
    context = options.get("num_ctx")
    if (not profile or sys.platform != "win32" or type(context) is not int
            or not 0 < context <= 16384 or os.environ.get("CUDA_VISIBLE_DEVICES")
            or os.environ.get("OLLAMA_NUM_PARALLEL", "1") != "1"):
        return None
    from .ollama_service import OLLAMA_HOST
    host, _, port = OLLAMA_HOST.rpartition(":")
    if (host not in {"127.0.0.1", "localhost"} or not port.isdecimal()
            or len(port) > 5 or not 0 < int(port) < 65536):
        return None
    key = (model, OLLAMA_HOST)
    try:
        loaded = _inventory(int(port), "ps")
        if loaded and (len(loaded) != 1 or loaded[0].get("digest") != profile.digest):
            return None
        previous = None
        resident = 0
        if loaded:
            row = loaded[0]
            if row.get("context_length") != context or row.get("name") != model:
                return None
            size = row["size_vram"]
            if type(size) is not int or not 0 <= size <= (profile.full_mib + profile.kv_mib) * 1048576:
                return None
            total = row["size"]
            if type(total) is not int or not 0 <= size <= total or total <= 0:
                return None
            resident = size // 1048576
            # A previous request may have failed to load, or another client
            # may have replaced the worker. Trust actual residency first.
            cached = _recent.get(key)
            same_worker = cached and cached[2:] == (context, size, total)
            if size == total:
                previous = profile.layers
            elif same_worker and 0 < cached[1] < profile.layers:
                previous = cached[1]
            if (same_worker and previous and previous == cached[1]
                    and time.monotonic() - cached[0] < 2.0):
                return previous
        else:
            _recent.pop(key, None)
            digests = [r.get("digest") for r in _inventory(int(port), "tags") if r.get("name") == model]
            if digests != [profile.digest]:
                return None
        free = _gpu_memory()
        if free is None:
            return None
        target = choose_layers(profile, free, context=context, resident_mib=resident, previous=previous)
        if loaded and target is not None:
            _recent[key] = time.monotonic(), target, context, size, total
        return target
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, http.client.HTTPException):
        return None
