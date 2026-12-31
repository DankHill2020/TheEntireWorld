"""Optional hardware-only FP32 gas step in the existing Garden compute DLL.

The caller owns the FP64 simulation clock and CFL policy. A batch copies one
initial grid in and one final grid out. Every substep checks its own Courant
number including conduction. No device fallback and no partial state on error.
"""
from __future__ import annotations

import ctypes
import math
from numbers import Real
from pathlib import Path
import sys
import threading
import time
from typing import Any

# Both resident buffers and the readback copy. The shared shader/device and
# small report buffers are separate from this explicit per-call budget.
MAX_CELLS = 128 * 1024**2 // (3 * 5 * 4)
_MAX_AXES = (65535*8, 65535*4, 65535*4)
_local = threading.local()
_loader_lock = threading.Lock()
_loaded = None


def _library():
    global _loaded
    if sys.platform != "win32":
        raise RuntimeError("Hardware gas compute requires D3D11 on Windows.")
    with _loader_lock:
        if _loaded is not None:
            return _loaded
        from .tc_gpu_compute_service import NATIVE_LIBRARY_CANDIDATES
        local = Path(__file__).resolve().parents[1] / "native" / ".tech_connector" / "cmake"
        development = local / "GameplayAuthoring" / "Release" / "tc_gpu_compute.dll"
        errors = []
        for path in (development, *NATIVE_LIBRARY_CANDIDATES):
            if not path.is_file():
                continue
            try:
                dll = ctypes.CDLL(str(path))
                u, f = ctypes.c_uint32, ctypes.c_float
                message = [ctypes.c_char_p, ctypes.c_size_t]
                dll.tc_gpu_gas_available.argtypes = message
                dll.tc_gpu_gas_available.restype = ctypes.c_int
                dll.tc_gpu_gas_simulate.argtypes = [
                    ctypes.POINTER(f), u, u, u, f, u, f, f, f, f, f, f, u,
                    ctypes.POINTER(f), ctypes.POINTER(ctypes.c_double), *message,
                ]
                dll.tc_gpu_gas_simulate.restype = ctypes.c_int
                dll.tc_gpu_gas_release.argtypes = []
                dll.tc_gpu_gas_release.restype = None
            except (AttributeError, OSError) as exc:
                errors.append(str(exc))
                continue
            _loaded = dll
            return dll
        detail = "; ".join(errors) or "No native compute DLL found."
        raise RuntimeError(f"Build tc_gpu_compute with 3D gas support. {detail}")


def _adapter() -> str:
    message = ctypes.create_string_buffer(2048)
    status = _library().tc_gpu_gas_available(message, len(message))
    text = message.value.decode("utf8", "replace")
    if not status:
        raise RuntimeError(text)
    return text


def available() -> bool:
    """True only after hardware device creation and successful CS5 compilation."""
    try:
        return bool(_adapter())
    except (ImportError, OSError, RuntimeError):
        return False


def diagnostic() -> str:
    """Return the active hardware adapter or a human-readable failure."""
    try:
        return _adapter()
    except (ImportError, OSError, RuntimeError) as exc:
        return str(exc)


def release() -> None:
    """Drop gas buffers, shader and device, plus the calling thread’s report."""
    _local.report = {}
    if _loaded is not None:
        _loaded.tc_gpu_gas_release()


def last_dispatch() -> dict[str, Any]:
    """Thread-local timing. GPU timestamps exclude uploads and readback."""
    return getattr(_local, "report", {}).copy()


def _fp32(value, field):
    if not isinstance(value, Real) or isinstance(value, bool):
        raise ValueError(f"{field} requires a real SI value.")
    try:
        result = ctypes.c_float(value).value
    except OverflowError as exc:
        raise ValueError(f"{field} exceeds FP32 range.") from exc
    if not math.isfinite(result) or (value != 0. and abs(result) < 2.**-126):
        raise ValueError(f"{field} is not a finite normal FP32 number.")
    return result


def simulate(state, *, dt, substeps, spacing, gamma, gas_constant, conductivity, boundary):
    """Advance a contiguous FP64 (nz,ny,nx,5) grid and return a new FP64 grid.

    Fields are density, X/Y/Z momentum densities, total energy per volume.
    Spacing is (dx,dy,dz) in metres. The hardware calculation uses FP32.
    """
    import numpy as np

    _local.report = {}
    start = time.perf_counter()
    if (not isinstance(state, np.ndarray) or state.dtype != np.float64 or state.ndim != 4
            or state.shape[-1] != 5 or not state.flags.c_contiguous):
        raise ValueError("Expected a contiguous float64 gas array with shape (nz,ny,nx,5).")
    nz, ny, nx, _ = state.shape
    if state.size // 5 > MAX_CELLS or any(n <= 0 or n > limit for n, limit in zip((nx, ny, nz), _MAX_AXES)):
        raise ValueError("Grid is empty, exceeds D3D11 dispatch dimensions or exceeds the 128 MiB buffer budget.")
    if boundary not in ("periodic", "reflecting"):
        raise ValueError("Gas boundaries must be periodic or reflecting.")
    if not isinstance(spacing, (tuple, list)) or len(spacing) != 3:
        raise ValueError("Spacing must contain dx, dy and dz.")
    if type(substeps) is not int or not 1 <= substeps <= 0xffffffff:
        raise ValueError("Specify a positive 32-bit substep count.")
    widths = tuple(_fp32(item, "spacing") for item in spacing)
    dt = _fp32(dt, "dt")
    gamma = _fp32(gamma, "gamma")
    gas_constant = _fp32(gas_constant, "gas_constant")
    conductivity = _fp32(conductivity, "conductivity")
    if min(dt, gas_constant, *widths) <= 0. or gamma <= 1. or conductivity < 0.:
        raise ValueError("Need dt, gas constant, spacing > 0, gamma > 1 and conductivity >= 0.")
    dll = _library()
    with np.errstate(over="ignore", invalid="ignore"):
        data = state.astype(np.float32, order="C", copy=True)
    message = ctypes.create_string_buffer(2048)
    peak, kernel = ctypes.c_float(), ctypes.c_double(-1.)
    begin = time.perf_counter()
    status = dll.tc_gpu_gas_simulate(
        data.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), nx, ny, nz, dt, substeps, *widths,
        gamma, gas_constant, conductivity, int(boundary == "periodic"),
        ctypes.byref(peak), ctypes.byref(kernel), message, len(message),
    )
    native_ms = (time.perf_counter()-begin)*1000.
    text = message.value.decode("utf8", "replace")
    result = data.astype(np.float64) if status == 1 else None
    _local.report = dict(adapter=text if status == 1 else None, library=dll._name,
                         elapsed_ms=(time.perf_counter()-start)*1000., native_ms=native_ms,
                         gpu_ms=kernel.value if kernel.value >= 0. else None, max_cfl=peak.value,
                         buffer_bytes=3*data.nbytes + 64, substeps=substeps, precision="float32",
                         succeeded=status == 1)
    if status < 0:
        raise ValueError(text)
    if status == 0:
        raise RuntimeError(text)
    return result
