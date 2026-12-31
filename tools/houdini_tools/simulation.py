"""Observed DOP frame cooks. Cache contents and solver quality require separate inspection."""

from __future__ import annotations

from collections import OrderedDict
import math
from typing import Any, NamedTuple

from houdini_tools import operations as ops


class _Scope(NamedTuple):
    hip: str
    fps: float
    take: Any
    slot: ops._Slot
    children: tuple


class _Cook(NamedTuple):
    scope: _Scope
    first: int
    last: int
    substeps: int
    count: int


# The inspector needs same-session native identities. A missing or evicted
# observation is unknown, never a reason to cook a network again.
_OBSERVED = OrderedDict()


def _steps_name(network):
    names = [name for name in ("substeps", "substep") if network.parm(name) is not None]
    if len(names) != 1:
        raise RuntimeError("Cannot identify one direct DOP substeps parameter")
    return names[0]


def _children(network):
    return tuple(ops._binding(child) for child in network.children())


def _owner(hou, scope):
    if hou.hipFile.path() != scope.hip or ops._take() != scope.take:
        raise RuntimeError("Houdini scene or take changed during simulation")
    return ops._bound_node(scope.slot.target)


def _same_timeline(hou, scope):
    if (type(scope.fps) not in (int, float) or not math.isfinite(scope.fps)
            or scope.fps <= 0 or hou.fps() != scope.fps):
        raise RuntimeError("Houdini frame rate changed or is unavailable")
    if hou.isUIAvailable() and hou.playbar.isPlaying() is not False:
        raise RuntimeError("Pause playback before running a DOP frame range")


def _network(hou, scope):
    node = _owner(hou, scope)
    _same_timeline(hou, scope)
    if hou.simulationEnabled() is not True:
        raise RuntimeError("Houdini simulation is disabled")
    if (node.childTypeCategory() != hou.dopNodeTypeCategory()
            or not scope.children or _children(node) != scope.children
            or _steps_name(node) != scope.slot.name or node.isBypassed() is not False):
        raise RuntimeError("Expected the same populated, active DOP network")
    return node


def _timeline(hou):
    frame = hou.frame()
    if type(frame) not in (int, float) or not math.isfinite(frame):
        raise RuntimeError("No finite Houdini timeline position")
    return frame


def _count(node):
    count = node.cookCount()
    if type(count) is not int or count < 0:
        raise RuntimeError("Invalid native Houdini cook count")
    return count


def _observe(hou, scope, frame, steps, *, completed=False):
    """Bracket the observation with live ownership, frame and cook counters."""
    node = _network(hou, scope)
    count = _count(node)
    if completed:
        errors = node.errors()
        if not isinstance(errors, (list, tuple)) or errors:
            raise RuntimeError(f"DOP cook errors at frame {frame}: {errors}")
    observed = ops._read_slot(scope.slot, scope.take, writing=False).literal
    actual = _timeline(hou)
    if (actual != frame or type(observed) is not int or observed != steps
            or _count(_network(hou, scope)) != count or _timeline(hou) != actual):
        raise RuntimeError("DOP parameters, frame or native evaluation changed during observation")
    return node, actual, count


def _frame_range_observed(path, start, end):
    """Compare the exact completed sequence with fresh host state, without recooking."""
    if not ops._PARAMETER_BATCH.acquire(blocking=False):
        return False
    try:
        evidence = _OBSERVED.get(path)
        if evidence is None or (evidence.first, evidence.last) != (start, end):
            return False
        hou = ops._hou()
        for _ in range(2):
            _, _, count = _observe(hou, evidence.scope, end, evidence.substeps, completed=True)
            if count != evidence.count:
                return False
        return True
    except Exception:
        # A native object may have been destroyed by an editor callback.
        return False
    finally:
        ops._PARAMETER_BATCH.release()


def _restore(hou, scope, attempted, requested, original, owned, pending):
    """Preserve a competing scrub or parameter edit, even on partial setter failures."""
    _owner(hou, scope)
    try:
        _same_timeline(hou, scope)
        current = _timeline(hou)
        if current != original and current in (owned, pending):
            hou.setFrame(original)
    finally:
        if attempted:
            _owner(hou, scope)
            ops._restore_parameters(attempted, ops._Value(requested), scope.take)
    if _timeline(hou) != original:
        raise RuntimeError("A competing frame change prevented exact simulation rollback")


def run(dop_network_path: str, start_frame: int = 1, end_frame: int = 100, substeps: int = 1) -> dict[str, Any]:
    """Leave successful cooks at their final frame. Roll back owned controls on failure."""
    import hou

    if (any(type(v) is not int for v in (start_frame, end_frame, substeps))
            or end_frame < start_frame or substeps < 1):
        raise ValueError("Expected ordered integer frames and positive integer substeps")
    if not ops._PARAMETER_BATCH.acquire(blocking=False):
        raise RuntimeError("Another Houdini parameter edit or simulation is in progress")
    try:
        _OBSERVED.pop(dop_network_path, None)
        hip, fps, take, original = hou.hipFile.path(), hou.fps(), ops._take(), _timeline(hou)
        bound = ops._bind_path(dop_network_path)
        network = ops._bound_node(bound)
        required = ("cook", "cookCount", "errors", "isBypassed", "childTypeCategory", "children", "parm")
        if not all(callable(getattr(network, name, None)) for name in required):
            raise RuntimeError("The host cannot independently observe this DOP network")
        slot = ops._bind_slot(bound.path, _steps_name(network))
        if slot.target != bound:
            raise RuntimeError("DOP network changed before sampling")
        scope = _Scope(hip, fps, take, slot, _children(network))
        prior = ops._read_slot(slot, take, writing=False)
        if type(prior.literal) is not int or prior.literal < 1:
            raise ValueError("Expected a direct integer DOP substep count")
        _, _, after = _observe(hou, scope, original, prior.literal)
        attempted, cooked = [], []
        owned, pending = original, None
        try:
            if prior.literal != substeps:
                if ops._read_slot(slot, take) != prior or _timeline(hou) != original:
                    raise RuntimeError("DOP settings changed before assignment")
                _network(hou, scope)
                attempted.append((slot, prior))
                slot.parm.set(substeps, follow_parm_reference=False)
            for frame in range(start_frame, end_frame + 1):
                if frame != owned:
                    _observe(hou, scope, owned, substeps)
                    pending = frame
                    hou.setFrame(frame)
                node, owned, before = _observe(hou, scope, frame, substeps)
                pending = None
                if before < after:
                    raise RuntimeError("The DOP cook counter reset during evaluation")
                node.cook(force=True)
                _, actual, after = _observe(hou, scope, frame, substeps, completed=True)
                if after <= before:
                    raise RuntimeError(f"No new native DOP cook observed at frame {frame}")
                cooked.append(int(actual))
            _, _, current = _observe(hou, scope, end_frame, substeps, completed=True)
            if current != after:
                raise RuntimeError("The final DOP evaluation was superseded")
            observed = _Cook(scope, cooked[0], cooked[-1], substeps, after)
            _OBSERVED[bound.path] = observed
            # Bound retention of native handles, independently of frame count.
            while len(_OBSERVED) > 16:
                _OBSERVED.popitem(last=False)
            return {"ok": True, "dop_network_path": bound.path, "frames": cooked, "substeps": substeps}
        except BaseException:
            _OBSERVED.pop(bound.path, None)
            _restore(hou, scope, attempted, substeps, original, owned, pending)
            raise
    finally:
        ops._PARAMETER_BATCH.release()


__all__ = ["run"]
