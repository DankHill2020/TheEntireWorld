"""Dispatch the Garden mask bytecode on a selected physical GPU and read back coverage.

The existing native player owns frame-to-frame simulation state. This evaluator
takes an instantaneous field snapshot as defined by material_layers.sample_mask.
No CPU renderer is substituted if Qt, the requested device, or readback fails.

Rebuild from game_engine/runtime/shaders using qsb from the installed Qt version.
    qsb --hlsl 50 --msl 12 -o tc_material_mask.comp.qsb tc_material_mask.comp
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path
import json
import math
import os
import re
import sys
import tempfile
import threading
import time

import numpy as np

from ..runtime.tc_gpu_compute_service import GpuComputeUnavailable
from .material_animation import sample_material
from .material_layers import sample_mask, validate_mask

_SHADER = Path(__file__).resolve().parents[1] / "runtime" / "shaders" / "tc_material_mask.comp.qsb"
_THREADS = 64
# Chunking bounds staging memory for high-resolution callers. It does not truncate the grid.
_CHUNK = 256 * 1024
_INPUTS = {"x": 0., "y": 0., "z": 0., "slope": 0., "facing": 1., "distance": 0., "volume_density": 0., "volume_heat": 0.}
_BACKENDS = {"vulkan": "Vulkan", "d3d12": "Direct3D12", "d3d11": "Direct3D11", "metal": "Metal"}


def _program_rows(layer, seconds):
    if not isinstance(layer, Mapping) or type(layer.get("enabled", True)) is not bool:
        raise ValueError("A GPU mask needs a layer with an optional Boolean enabled flag.")
    if type(seconds) not in (int, float) or not 0 <= seconds <= float(np.finfo(np.float32).max):
        raise ValueError("Supply a nonnegative, finite time in seconds.")
    mask, state, clip = validate_mask(layer)
    if clip:
        # Share the player's time convention. Only uniform keys are evaluated on the CPU.
        sampled = sample_material(dict(layer, surface={}), seconds)
        mask, state, _ = validate_mask(sampled)
    state = state or {}
    field = state.get("program", [])
    paint = state.get("initial", [])
    codes = {row[0] for row in mask + field}
    if codes - set(range(29)):
        raise ValueError("The GPU mask kernel does not support every instruction in this material.")
    stride = 3 if codes & {27, 28} else 2 if codes & {6, 7, 8, 9} else 1
    end = 3 + len(mask) + len(field)
    header = np.zeros((end + (len(paint) + 3) // 4, 4), dtype=np.float32)
    header[0] = (0, seconds, float(layer.get("enabled", True)), len(header))
    header[1] = (len(mask), len(field), state["resolution"] if paint else 0, state.get("decay", 0))
    header[2, 0] = stride
    header[3:end] = mask + field
    if paint:
        header[end:].reshape(-1)[:len(paint)] = paint
    return header, stride


def _coordinates(u, v, inputs):
    extra = set(inputs).difference(_INPUTS)
    if extra:
        raise ValueError(f"Unknown GPU mask input {sorted(extra)[0]!r}.")
    vectors = (u, v, *(_INPUTS | inputs).values())
    arrays = []
    for value in vectors:
        data = np.asarray(value)
        if data.dtype.kind not in "iuf" or not data.size:
            raise ValueError("Mask inputs must be real numbers or nonempty numerical arrays.")
        with np.errstate(over="ignore"):
            data = data.astype(np.float32, copy=False)
        if not np.all(np.isfinite(data)):
            raise ValueError("Mask inputs must be finite at GPU precision.")
        arrays.append(data)
    return np.broadcast_arrays(*arrays)


def _packet(header, stride, arrays, start, count):
    rows = np.zeros((len(header) + stride * count, 4), dtype=np.float32)
    rows[:len(header)] = header
    rows[0, 0] = count
    # Adjacent dispatches cannot share a valid readback, even if both masks are black.
    rows[2, 1] = start % (32 * _CHUNK)
    samples = rows[len(header):].reshape(count, stride * 4)
    for i, values in enumerate(arrays[:stride * 4]):
        samples[:, i] = values.flat[start:start + count]
    return rows


def _readback(raw, count, stamp):
    if len(raw) != count * 8:
        raise GpuComputeUnavailable(f"GPU mask readback returned {len(raw)} bytes, expected {count * 8}.")
    data = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)
    # Each invocation stamps its address, so an untouched, zero-filled buffer cannot pass a dark mask.
    if not np.array_equal(data[:, 0], np.arange(1, count + 1, dtype=np.float32) + stamp):
        raise GpuComputeUnavailable("The mask dispatch did not write every sample.")
    coverage = data[:, 1]
    if not np.all((coverage >= 0) & (coverage <= 1)):
        raise GpuComputeUnavailable("GPU coverage was nonfinite or outside [0, 1].")
    return coverage


@contextmanager
def _device(backend):
    if backend not in _BACKENDS:
        raise ValueError(f"Choose a GPU mask backend from {', '.join(_BACKENDS)}.")
    try:
        from PySide6.QtCore import QByteArray, QCoreApplication, QEvent, QThread, Qt
        from PySide6.QtGui import (
            QColor, QRhi, QRhiBuffer, QRhiDepthStencilClearValue, QRhiDriverInfo, QRhiReadbackResult,
            QRhiShaderResourceBinding, QRhiShaderStage, QShader,
        )
        from PySide6.QtWidgets import QApplication, QRhiWidget
    except ImportError as exc:
        raise GpuComputeUnavailable("Garden GPU masks require Qt's QRhiWidget and compute support.") from exc

    app = QApplication.instance()
    if app is None:
        if threading.current_thread() is not threading.main_thread():
            raise GpuComputeUnavailable("Initialize GPU masks on the application thread.")
        if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            raise GpuComputeUnavailable("No Qt graphics display is available for a mask compute context.")
        app = QApplication(["Garden mask compute"])
    if not isinstance(app, QApplication) or QThread.currentThread() != app.thread():
        raise GpuComputeUnavailable("Run GPU mask dispatch on the QApplication thread.")
    if not _SHADER.is_file():
        raise GpuComputeUnavailable(f"Missing compiled mask shader {_SHADER.name}.")
    shader = QShader.fromSerialized(QByteArray(_SHADER.read_bytes()))
    if not shader.isValid() or shader.stage() != QShader.ComputeStage:
        raise GpuComputeUnavailable("The mask compute shader package is invalid.")

    class MaskWidget(QRhiWidget):
        """Hidden synchronous compute context. Never enter the application event loop."""

        def __init__(self):
            super().__init__()
            self.setAttribute(Qt.WA_DontShowOnScreen, True)
            self.setAttribute(Qt.WA_QuitOnClose, False)
            self.setApi(getattr(QRhiWidget.Api, _BACKENDS[backend]))
            self.setFixedColorBufferSize(1, 1)
            self.resize(1, 1)
            self.resources = []
            self.device = {}
            self.packet = self.result = self.error = None
            self.capacity = 0

        def initialize(self, cb):
            rhi = self.rhi()
            if rhi is None or rhi.backendName().casefold() != backend:
                self.error = f"Qt did not create a {backend} device."
                return
            driver = rhi.driverInfo()
            name = bytes(driver.deviceName).decode("utf-8", "replace").strip()
            if (driver.deviceType == QRhiDriverInfo.CpuDevice or not name
                    or any(text in name.casefold() for text in ("swiftshader", "llvmpipe", "basic render driver", "warp adapter"))):
                self.error = "No hardware mask compute adapter is available."
                return
            if not rhi.isFeatureSupported(QRhi.Compute) or not rhi.isFeatureSupported(QRhi.ReadBackNonUniformBuffer):
                self.error = f"{backend} does not expose compute with storage readback."
                return
            self.device = dict(backend=backend, device=name, device_type=driver.deviceType.name)

        def releaseResources(self):
            for resource in reversed(self.resources):
                resource.destroy()
            self.resources.clear()
            self.capacity = 0

        def ensure_resources(self, data_size, count):
            if self.capacity >= data_size:
                return
            self.releaseResources()
            rhi = self.rhi()
            self.source = rhi.newBuffer(QRhiBuffer.Static, QRhiBuffer.StorageBuffer, data_size)
            self.destination = rhi.newBuffer(QRhiBuffer.Static, QRhiBuffer.StorageBuffer, count * 8)
            self.resources.extend((self.source, self.destination))
            if not self.source.create() or not self.destination.create():
                raise GpuComputeUnavailable("Could not allocate mask dispatch buffers.")
            self.bindings = rhi.newShaderResourceBindings()
            self.resources.append(self.bindings)
            binding = QRhiShaderResourceBinding
            self.bindings.setBindings([
                binding.bufferLoad(0, binding.ComputeStage, self.source),
                binding.bufferLoadStore(1, binding.ComputeStage, self.destination),
            ])
            if not self.bindings.create():
                raise GpuComputeUnavailable("Could not bind the GPU mask inputs and output.")
            self.pipeline = rhi.newComputePipeline()
            self.resources.append(self.pipeline)
            self.pipeline.setShaderResourceBindings(self.bindings)
            self.pipeline.setShaderStage(QRhiShaderStage(QRhiShaderStage.Compute, shader))
            if not self.pipeline.create():
                raise GpuComputeUnavailable(f"Could not create the {backend} mask compute pipeline.")
            self.capacity = data_size

        def render(self, cb):
            if self.packet is not None and not self.error:
                packet, self.packet = self.packet, None
                try:
                    count = int(packet[0, 0])
                    self.ensure_resources(packet.nbytes, count)
                    updates = self.rhi().nextResourceUpdateBatch()
                    updates.uploadStaticBuffer(self.source, 0, QByteArray(packet.tobytes()))
                    self.result = QRhiReadbackResult()
                    reads = self.rhi().nextResourceUpdateBatch()
                    reads.readBackBuffer(self.destination, 0, count * 8, self.result)
                    cb.beginComputePass(updates)
                    cb.setComputePipeline(self.pipeline)
                    cb.setShaderResources(self.bindings)
                    cb.dispatch(math.ceil(count / _THREADS), 1, 1)
                    cb.endComputePass(reads)
                except (TypeError, ValueError, RuntimeError, AttributeError) as error:
                    self.error = str(error)
            cb.beginPass(self.renderTarget(), QColor(0, 0, 0, 0), QRhiDepthStencilClearValue(), None)
            cb.endPass()

        def dispatch(self, packet):
            self.result = None
            self.packet = packet
            self.grabFramebuffer()
            if self.error or not self.device or self.result is None:
                raise GpuComputeUnavailable(self.error or f"No {backend} mask frame under Qt {app.platformName()}.")
            return _readback(bytes(self.result.data), int(packet[0, 0]), packet[2, 1])

    widget = MaskWidget()
    try:
        widget.show()
        yield widget
    finally:
        widget.releaseResources()
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(widget, QEvent.DeferredDelete)


def sample_mask_gpu(layer, u, v, seconds=0., *, backend="vulkan", **inputs):
    """Return GPU coverage and measured dispatch/readback telemetry. Call on the Qt main thread."""
    start = time.perf_counter()
    header, stride = _program_rows(layer, seconds)
    arrays = _coordinates(u, v, inputs)
    result = np.empty(arrays[0].shape, dtype=np.float32)
    elapsed = uploaded = 0
    with _device(backend) as gpu:
        for first in range(0, result.size, _CHUNK):
            count = min(result.size - first, _CHUNK)
            packet = _packet(header, stride, arrays, first, count)
            before = time.perf_counter()
            result.flat[first:first+count] = gpu.dispatch(packet)
            elapsed += time.perf_counter() - before
            uploaded += packet.nbytes
        device = dict(gpu.device)
    return result, dict(
        **device, sample_count=result.size, dispatches=math.ceil(result.size / _CHUNK),
        upload_bytes=uploaded, readback_bytes=result.size * 8,
        dispatch_and_readback_ms=round(elapsed * 1000, 3),
        wall_ms=round((time.perf_counter() - start) * 1000, 3),
        reference="instantaneous UV field snapshot",
    )


def verify_material_mask_gpu(layer, *, width=64, height=64, seconds=0., backend="vulkan", **inputs):
    """Compare every GPU sample to the CPU interpreter on a texel-centered grid."""
    if any(type(side) is not int or not 1 <= side <= 4096 for side in (width, height)):
        raise ValueError("Use the Garden bake range of 1 to 4096 samples along each axis.")
    if np.broadcast_shapes((height, width), *(np.shape(value) for value in inputs.values())) != (height, width):
        raise ValueError("Mask input grids must broadcast to the requested dimensions.")
    v = (np.arange(height, dtype=np.float32)[:, None] + .5) / height
    u = (np.arange(width, dtype=np.float32)[None, :] + .5) / width
    gpu, report = sample_mask_gpu(layer, u, v, seconds, backend=backend, **inputs)
    reference = sample_mask(layer, u, v, seconds,
                            **{key: np.asarray(value, dtype=np.float32) for key, value in inputs.items()})
    if gpu.shape != (height, width) or reference.shape != gpu.shape:
        raise ValueError("Mask input grids must broadcast to the requested dimensions.")
    difference = np.abs(gpu - reference)
    tolerance = 1.e-4
    failed = int(np.count_nonzero(~np.isfinite(difference) | (difference > tolerance)))
    return dict(report, verified=not failed, mismatches=failed, tolerance=tolerance, width=width, height=height,
                max_error=float(np.max(difference)), mean_error=float(np.mean(difference, dtype=np.float64)),
                minimum=float(np.min(gpu)), maximum=float(np.max(gpu)))


def _run_comparison(stream):
    try:
        result = verify_material_mask_gpu(**json.load(stream))
        return 0, json.dumps(result, allow_nan=False)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        return 1, json.dumps({"verified": False, "error": str(exc)})


def main(argv=None):
    """Run in a separate Qt process. Windowed packages have no standard streams."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args and not getattr(sys, "frozen", False):
        status, text = _run_comparison(sys.stdin)
        print(text)
        return status

    # Accept only a fresh job name under the local temp root. No file paths,
    # user-selected output names, or overwriting a previous result.
    if len(args) != 2 or args[0] != "--job" or not re.fullmatch(r"tc-mask-[a-zA-Z0-9_-]{8,32}", args[1]):
        return 2
    try:
        folder = Path(tempfile.gettempdir()).resolve() / args[1]
        source = folder / "request.json"
        if source.resolve(strict=True) != source or not source.is_file():
            return 2
        with (folder / "result.json").open("x", encoding="utf8") as output:
            with source.open(encoding="utf8") as stream:
                status, text = _run_comparison(stream)
            output.write(text)
        return status
    except (OSError, RuntimeError):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
