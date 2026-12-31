"""Compile a project's pixel layer using Garden's own editor tool, never a project binary."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, suppress
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore, Lock

SHADER_INPUTS = {
    "shaded": "float4 lit RGBA", "uv": "float2 texture coordinates",
    "positionWS": "float3 world position", "normalWS": "float3 world normal",
    "toEye": "float3 direction to camera", "seconds": "float scene clock",
    "volume": "float2 normalized opacity field and temperature at this point (requires a level volume)",
}


def shader_inputs(source: str) -> frozenset[str]:
    """Accept a shader function body only. No includes, new entry points or unbounded iteration."""
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf8")) > 32768:
        raise ValueError("Provide a nonempty HLSL layer body up to 32 KiB.")
    if any(c in source for c in '#\\\x00') or any(ord(c)<32 and c not in '\t\r\n' for c in source):
        raise ValueError("Shader directives, line splices and control codes are unavailable.")
    clean = re.sub(r"//[^\r\n]*|/\*.*?\*/", " ", source, flags=re.S)
    depth = 0
    for brace in re.findall("[{}]", clean):
        depth += 1 if brace == "{" else -1
        if depth < 0:
            break
    if depth or "/*" in clean or "*/" in clean:
        raise ValueError("Close all blocks and comments inside the layer function.")
    names = frozenset(re.findall(r"[A-Za-z_]\w*", clean))
    if "return" not in names or names.intersection({"for", "while", "do", "discard", "clip"}):
        raise ValueError("Return a float4 RGBA color. Use branches and alpha instead of loops or discard.")
    if "SampleMaterialVolume" in names or "maskTime" in names:
        raise ValueError("Use the volume and seconds inputs for field and time dependencies.")
    return names.intersection(SHADER_INPUTS)


# Coverage in tc_runtime_shaders.h is also the fallback for these programs.
# Only row addresses and fixed expressions enter HLSL. The original parameter
# values, including animation keys and folded weights, stay in the draw buffer.
_MASK_INPUTS = (
    "program[{row}].y", "uv.x", "uv.y", "maskTime", "coord.x", "coord.y", "coord.z",
    "1-abs(normal.y)", "abs(dot(normal,normalize(eye)))", "length(eye)",
)
_MASK_OPERATIONS = {
    10: (2, "{a}+{b}"), 11: (2, "{a}-{b}"), 12: (2, "{a}*{b}"),
    13: (2, "abs({b})<1e-6?0:{a}/{b}"), 14: (2, "min({a},{b})"), 15: (2, "max({a},{b})"),
    16: (1, "abs({a})"), 17: (1, "sin({a})"), 18: (1, "cos({a})"), 19: (1, "saturate({a})"),
    20: (3, "k{row}*k{row}*(3-2*k{row})"), 21: (3, "lerp({a},{b},{c})"),
    22: (2, "DetailNoise(float2({a},{b}))"), 23: (1, "floor({a})"), 24: (1, "frac({a})"),
    25: (2, "step({a},{b})"),
    26: (2, "layerField.SampleLevel(panoramaSampler,"
             "(saturate(float2({a},{b}))*(fieldSide-1)+0.5)/max(fieldSide,1),0)"),
    27: (0, "SampleMaterialVolume(input.worldPosition).x"),
    28: (0, "SampleMaterialVolume(input.worldPosition).y"),
}


def mask_shader_body(program, detail=None) -> str | None:
    """Specialize mask topology only. Unknown encodings keep the ordinary interpreter."""
    if not isinstance(program, (list, tuple)) or not 8 <= len(program) <= 64:
        return None
    # Material family is fixed for one cooked draw. All authorable numeric
    # values, including time and animated detail parameters, stay live.
    from .surface_authoring import surface_fields

    family = -1 if detail is None else surface_fields(detail)[0]
    rows, lines = [], [f"// GardenSurface {family}"]
    for i, inst in enumerate(program):
        if (not isinstance(inst, (list, tuple)) or len(inst) != 4 or
                any(type(x) not in (int, float) or not math.isfinite(x) for x in inst)):
            return None
        op = inst[0]
        if op != int(op) or not 0 <= op <= 28:
            return None
        if op < len(_MASK_INPUTS):
            expression = _MASK_INPUTS[int(op)].format(row=i)
        else:
            count, template = _MASK_OPERATIONS[op]
            args = inst[1:1+count]
            if any(not 0 <= n < i or n != int(n) for n in args):
                return None
            operands = {key: rows[int(idx)] for key, idx in zip("abc", args)}
            if op == 20:
                lines.append(("precise float k{row}=({a}=={b})?step({a},{c}):"
                              "saturate(({c}-{a})/({b}-{a}));").format(row=i, **operands))
            expression = template.format(row=i, **operands)
        ref = f"m{i}"
        rows.append(ref)
        lines.append(f"precise float {ref}={expression};")
        lines.append(f"{ref}=isfinite({ref})?{ref}:0;")
    lines.append(f"return saturate({rows[-1]});")
    return "\n".join(lines)


def _mask_cache_dir() -> Path | None:
    # Never load shader code from a project-relative path or a redirected project cache.
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        return None
    path = local / "TechConnector" / "Cache" / "Garden" / "MaskV1"
    if not path.resolve().is_relative_to(Path.home().resolve()) or path.resolve() != path:
        return None
    return path


def _mask_cache(tool: Path, revision: tuple[int, int], source: str):
    """16 sets of four slots prevent two common materials evicting each other."""
    directory = _mask_cache_dir()
    if directory is None:
        return None
    abi = f"GardenMask-v1\0--mask\0ps_5_0\0{tool}\0{revision}\0"
    key = hashlib.sha256((abi + source).encode()).digest()
    return tuple(directory / f"{key[0] % 16:02x}-{i}.dxbc" for i in range(4)), key


def _cached_mask(slots: tuple[Path, ...], key: bytes) -> str | None:
    for path in slots:
        try:
            if path.is_symlink() or not 96 <= path.stat().st_size <= 1048576 + 64:
                continue
            with path.open("rb") as stream:
                if stream.read(32) != key:
                    continue
                check, code = stream.read(32), stream.read(1048577)
            if (code.startswith(b"DXBC") and 32 <= len(code) <= 1048576 and
                    hashlib.sha256(key + code).digest() == check):
                return code.hex()
        except OSError:
            continue  # Missing or unreadable slots are cache misses.
    return None


def _store_mask(slots: tuple[Path, ...], key: bytes, code: bytes) -> None:
    staged = None
    try:
        path = min(slots, key=lambda p: p.stat().st_mtime_ns if p.exists() else 0)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            staged = Path(tmp.name)
            tmp.write(key)
            tmp.write(hashlib.sha256(key + code).digest())
            tmp.write(code)
        staged.replace(path)
    except OSError:
        if staged is not None:
            with suppress(OSError):
                staged.unlink(missing_ok=True)


# A cache-only pass uses the identical lru_cache key as the final cook.
# Its private exception is never cached. Only cold topology changes need workers.
_mask_probe = ContextVar("garden_probe_mask", default=False)
_mask_workers = 2
_mask_processes = BoundedSemaphore(_mask_workers)
_mask_write_lock = Lock()


class _ColdMask(Exception):
    pass


def prepare_mask_kernels(bodies) -> dict[str, str]:
    """Warm independent programs on one surface without keeping a worker pool alive."""
    sources = dict.fromkeys(source for source in bodies if source)
    if len(sources) < 2:
        return {}
    try:
        tool = compiler_path()
        stamp = tool.stat()
    except (ValueError, OSError):
        return dict.fromkeys(sources, "")
    revision = (stamp.st_mtime_ns, stamp.st_size)

    def compile_one(source):
        return _compile(tool, revision, source, mask=True)

    pending, ready = [], {}
    token = _mask_probe.set(True)
    try:
        for source in sources:
            try:
                ready[source] = compile_one(source)
            except _ColdMask:
                pending.append(source)
    finally:
        _mask_probe.reset(token)
    if len(pending) >= 2:
        with ThreadPoolExecutor(max_workers=_mask_workers, thread_name_prefix="garden-mask") as pool:
            ready.update(zip(pending, pool.map(compile_one, pending)))
    elif pending:
        ready[pending[0]] = compile_one(pending[0])
    return ready


@lru_cache(maxsize=64)
def _compile(tool: Path, revision: tuple[int, int], source: str, *, mask: bool = False) -> str:
    # The tool revision is part of the cache key so rebuilding a player invalidates its ABI.
    slot = None
    if mask:
        with suppress(OSError, RuntimeError):
            slot = _mask_cache(tool, revision, source)
        if slot and (cached := _cached_mask(*slot)):
            return cached
        if _mask_probe.get():
            raise _ColdMask
    # An older tool accepts a single output filename. The second switch lets
    # it decline this optional optimization without writing a file named --mask.
    switches = ["--mask", "--stdin"] if mask else ["--layer"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if mask:
        flags |= getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    try:
        with (_mask_processes if mask else nullcontext()):
            output = subprocess.run(
                [str(tool), *switches], input=source.encode("utf8"), capture_output=True,
                creationflags=flags, timeout=90, cwd=tool.parent,
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        if mask:
            return ""
        raise ValueError(f"Could not run the Garden shader compiler. {exc}") from exc
    if output.returncode:
        if mask:
            return ""
        message = output.stderr.decode("utf8", "replace").strip()
        raise ValueError(message or "The Garden shader compiler rejected this layer.")
    code = output.stdout
    if (len(code) % 2 or not 64 <= len(code) <= 2097152
            or not re.fullmatch(rb"44584243[0-9a-f]+", code)):
        if mask:
            return ""
        raise ValueError("Invalid compiler output. Rebuild the Garden editor shader compiler.")
    text = code.decode("ascii")
    if slot:
        with _mask_write_lock:
            _store_mask(*slot, bytes.fromhex(text))
    return text


def compiler_path() -> Path:
    """Use a shipped or locally built editor tool, independent of project paths and player overrides."""
    from ..runtime.tc_player_build_service import _bounded_player_executable_candidates

    native = Path(__file__).resolve().parents[1] / "native"
    paths = _bounded_player_executable_candidates(native, "tc_bake_shaders.exe")
    tool = max((p.resolve() for p in paths if p.resolve().is_relative_to(native)),
               key=lambda path: path.stat().st_mtime_ns, default=None)
    if not tool:
        raise ValueError("Custom layers require the Windows Garden editor compiler. Build tc_bake_shaders first.")
    return tool


def compile_layer(source: str) -> tuple[str, frozenset[str]]:
    inputs = shader_inputs(source)
    tool = compiler_path()
    stamp = tool.stat()
    return _compile(tool, (stamp.st_mtime_ns, stamp.st_size), source), inputs


def compile_mask(body: str) -> str:
    """Return optional bytecode. Never require a new tool to use existing layers."""
    try:
        tool = compiler_path()
        stamp = tool.stat()
        return _compile(tool, (stamp.st_mtime_ns, stamp.st_size), body, mask=True)
    except (OSError, ValueError):
        return ""


def check_material_shader(source: str) -> dict:
    code, inputs = compile_layer(source)
    return {"verified": True, "verification": "compiled_pixel_shader", "profile": "ps_5_0",
            "bytes": len(code)//2, "inputs": sorted(inputs),
            "fingerprint": hashlib.sha256(bytes.fromhex(code)).hexdigest()}
