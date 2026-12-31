"""Hardware-aware local model selection and speed measurement."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Any, Iterable

VISUAL_MODELS = ("ministral-3:3b", "qwen3.5:4b", "qwen3.5:9b", "qwen3.5:2b")


@dataclass(frozen=True)
class LocalHardwareProfile:
    gpu_name: str = ""
    vram_gb: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_local_hardware() -> LocalHardwareProfile:
    """Return NVIDIA capacity when available, otherwise a CPU-safe profile."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        first = next((line.strip() for line in result.stdout.splitlines() if line.strip()), "")
        if first:
            name, memory_mb = first.rsplit(",", 1)
            return LocalHardwareProfile(name.strip(), round(float(memory_mb) / 1024, 1))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return LocalHardwareProfile()


@lru_cache(maxsize=1)
def _installed_hardware() -> LocalHardwareProfile:
    # Only static device capacity is cached. Live headroom is checked at dispatch.
    return detect_local_hardware()


def recommend_local_models(
    installed_models: Iterable[str] = (),
    hardware: LocalHardwareProfile | None = None,
) -> dict[str, Any]:
    """Share at most two automatic generation models. Never install or pin one here.

    User-selected providers and custom role mappings are resolved upstream.
    A text-only specialist must never be advertised as a visual fallback.
    """
    hardware = hardware or _installed_hardware()
    vram = hardware.vram_gb
    installed = {}
    for entry in installed_models:
        name = str(entry).strip().removeprefix("ollama:").strip()
        if name:
            installed[name.casefold()] = name

    small = "qwen3.5:2b" if vram < 5 else "qwen3.5:4b"
    default = "qwen3.5:9b" if vram >= 24 else small
    quality = "qwen3-coder:30b" if vram >= 24 else "qwen3.5:9b" if vram >= 8 else None
    primary_order = (
        *(("ministral-3:3b",) if 4 <= vram < 24 else ()),
        default, small, *VISUAL_MODELS, "qwen3:4b-instruct", "qwen2.5-coder:7b", "qwen2.5-coder:3b",
    )
    primary = next((name for name in primary_order if name in installed), default)
    if primary == "qwen3.5:9b":
        secondary_order = ("qwen3-coder:30b",) if vram >= 24 else ()
    elif primary in VISUAL_MODELS:
        secondary_order = (quality, "qwen3.5:9b", "qwen2.5-coder:7b", small) if quality else (small,)
    else:
        secondary_order = ("qwen2.5-coder:7b",) if quality else ()
    secondary = next((name for name in secondary_order
                      if name in installed and name != primary), None)
    primary_name = installed.get(primary, primary)
    secondary_name = installed.get(secondary)
    vision_name = next((installed[name] for name in (primary, secondary)
                        if name in VISUAL_MODELS and name in installed), None)
    active = {
        "intent": primary_name, "general": primary_name,
        "code": secondary_name or primary_name, "deep": secondary_name or primary_name,
        "visual": vision_name or (default if primary not in installed else ""),
    }
    # A fresh install needs one generalist. A second model is opt-in, never
    # a prerequisite for planning, editing, review or recovery.
    suggested = quality if quality and quality != primary else None
    targets = dict(active)
    return {
        "hardware": hardware.to_dict(),
        "policy": "hardware_aware_speed_first",
        "targets": targets,
        "active": active,
        "primary": primary_name,
        "secondary": secondary_name,
        "optional": [suggested] if suggested and not secondary_name else [],
        "missing_recommended": [] if primary in installed else [primary_name],
        "vision_available": bool(vision_name),
        "runtime": {
            "default_num_ctx": 4096,
            "max_num_ctx": 8192 if vram >= 8 else 4096,
            "max_parallel": 1,
            "keep_alive": "30m",
        },
        "notes": [
            "One general model covers routine tasks. A second model can handle code and deeper review.",
            "Explicit model selections take precedence. Recommendations never download models.",
        ],
    }


def _free_system_ram_mib() -> int | None:
    """Share the read-only memory counter without starting an inference worker."""
    import sys

    try:
        if sys.platform == "win32":
            from tech_connector.services.llama_cpp_service import _windows_headroom
            counters = _windows_headroom()
            return counters[0] if counters is not None else None
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", encoding="ascii") as stream:
                for line in stream:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) // 1024
    except (AttributeError, ImportError, IndexError, OSError, ValueError):
        return None
    return None


def _current_gpu_memory() -> list[dict[str, Any]]:
    """Sample free memory per device without touching placement or model caches."""
    import os
    import sys

    if sys.platform == "win32":
        root = os.environ.get("SystemRoot")
        if not root:
            return []
        binary = os.path.join(root, "System32", "nvidia-smi.exe")
    else:
        binary = "nvidia-smi"
    try:
        result = subprocess.run(
            [binary, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1.5, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return []
    devices = []
    for row in result.stdout.splitlines():
        try:
            name, total_text, free_text = row.rsplit(",", 2)
            total, free = int(total_text), int(free_text)
        except ValueError:
            continue
        if name.strip() and total > 0 and 0 <= free <= total:
            devices.append({"gpu_name": name.strip(), "total_vram_mib": total, "free_vram_mib": free})
    return devices


def inspect_3d_generation_options() -> dict[str, Any]:
    """Read-only worker diagnostic. Never load weights, run provider code or change model routing.

    The provider lists approximate GB values. Compare conservatively using 1024 MiB
    per listed GB on one GPU. RAM pressure uses TC's desktop warning threshold,
    independent of the provider's GPU estimates. No RAM fit guarantee is inferred.
    """
    from importlib.machinery import PathFinder

    devices = _current_gpu_memory()
    selected = max(devices, key=lambda d: (d["free_vram_mib"], d["total_vram_mib"]),
                   default={"gpu_name": "", "total_vram_mib": None, "free_vram_mib": None})
    ram = _free_system_ram_mib()
    ram_status = "unknown" if ram is None else "low" if ram < 1536 else "measured"
    stages = {}
    descriptions = {
        "unknown": "Could not measure NVIDIA GPU memory.",
        "insufficient_capacity": "No detected NVIDIA GPU has enough VRAM.",
        "busy": "The GPU has enough capacity but too little free VRAM right now.",
        "meets_estimate": "Free GPU memory meets the shape estimate.",
    }
    for stage, gb in (("shape", 10), ("texture", 21), ("combined", 29)):
        if not devices:
            status = "unknown"
        elif selected["free_vram_mib"] >= gb * 1024:
            status = "meets_estimate"
        elif any(d["total_vram_mib"] >= gb * 1024 for d in devices):
            status = "busy"
        else:
            status = "insufficient_capacity"
        stages[stage] = {"required_vram_gb": gb, "vram_status": status}

    # PathFinder only checks top-level module visibility in this interpreter.
    # It cannot prove that weights, native extensions or another environment work.
    modules = {}
    for name in ("hy3dshape", "textureGenPipeline"):
        try:
            modules[name] = PathFinder.find_spec(name) is not None
        except (ImportError, OSError, ValueError):
            modules[name] = None

    repo = "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1"
    summary = "Hunyuan3D 2.1 lists 10 GB of VRAM for shapes. " + descriptions[stages["shape"]["vram_status"]]
    if ram_status == "low":
        summary += " Available system memory is low."
    elif ram_status == "unknown":
        summary += " Available system memory could not be measured."
    summary += " Tech Connector has no integrated runner. Check the license or use native figures and procedural meshes."
    return {
        "provider": "Hunyuan3D 2.1", "available": False, **selected, "devices": devices,
        "available_ram_mib": ram, "ram_status": ram_status, "ram_warning_mib": 1536,
        "stages": stages, "mib_per_listed_gb": 1024,
        "installed_support": {"executor": False, "module_visibility": modules, "weights_verified": False},
        "policy": {"license_review_required": True, "automatic_execution": False,
                   "excluded_territories": ["European Union", "United Kingdom", "South Korea"]},
        "alternatives": ["Build an editable figure with editor.build_figure",
                         "Build procedural meshes with the native geometry graph"],
        "sources": {"requirements": repo, "license": repo + "/blob/main/LICENSE"},
        "summary": summary,
    }


def benchmark_local_model(
    model: str,
    *,
    prompt: str = "Write a concise Python function that groups paths by extension.",
    num_predict: int = 128,
    num_ctx: int = 4096,
    timeout: int = 300,
    base_url: str = "http://127.0.0.1:11434",
) -> dict[str, Any]:
    """Run a deterministic Ollama speed probe and return public metrics."""
    from tech_connector.services.ollama_service import OLLAMA_BASE_URL, track_desktop_model
    if base_url.rstrip("/") == OLLAMA_BASE_URL:
        track_desktop_model(model)
    payload = json.dumps({
        "model": str(model).removeprefix("ollama:"), "prompt": prompt, "stream": False,
        "options": {"num_predict": max(1, int(num_predict)), "num_ctx": max(512, int(num_ctx)), "temperature": 0},
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.monotonic()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=max(1, int(timeout))) as response:
        result = json.loads(response.read().decode("utf-8"))
    eval_seconds = float(result.get("eval_duration") or 0) / 1_000_000_000
    output_tokens = int(result.get("eval_count") or 0)
    return {
        "model": str(model).removeprefix("ollama:"),
        "wall_seconds": round(time.monotonic() - started, 3),
        "load_seconds": round(
            float(result.get("load_duration") or 0) / 1_000_000_000,
            3,
        ),
        "prompt_tokens": int(result.get("prompt_eval_count") or 0),
        "output_tokens": output_tokens,
        "tokens_per_second": round(output_tokens / eval_seconds, 2) if eval_seconds else 0.0,
    }
