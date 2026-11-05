"""Explicit local-pose sampling and non-rebinding skeleton pose updates."""
from __future__ import annotations
from copy import deepcopy
import math
from typing import Any, Mapping, Iterable

POSE_SCHEMA = "tech_connector.local_pose.v1"
_CHANNELS = ("translation", "rotation", "scale")


def _vector(value: Any) -> list[float]:
    if not isinstance(value,(list,tuple)) or len(value)!=3:
        raise ValueError("Pose channels require three-component local vectors (Euler degrees for rotation)")
    result=[float(v) for v in value]
    if not all(math.isfinite(v) for v in result):raise ValueError("Pose vectors must be finite")
    return result


def sample_local_pose(source: Mapping[str, Any], *, animation: bool, frame: float = 0) -> dict[str, dict[str, list[float]]]:
    if not math.isfinite(frame) or frame<0:raise ValueError("Frame must be finite and nonnegative")
    if not animation:
        if source.get("pose_schema")!=POSE_SCHEMA or source.get("space")!="local":
            raise ValueError("Pose asset must declare local_pose.v1 and local space")
        result = {str(bone):{channel:_vector(value) for channel,value in pose.items() if channel in _CHANNELS}
                  for bone,pose in dict(source.get("bones") or {}).items()}
        if not result or any(not name or not transform for name,transform in result.items()):
            raise ValueError("Pose assets require named bones with supported local channels")
        return result
    if dict(source.get("additive") or {}).get("enabled"):
        raise ValueError("Bake additive animation to an absolute local pose first")
    rate=float(source.get("sample_rate",30));duration=float(source.get("duration_seconds",0))
    if not math.isfinite(rate) or rate<=0 or not math.isfinite(duration) or duration<0:
        raise ValueError("Animation sample rate/duration must be finite and valid")
    time=frame/rate
    if time>duration+1e-8:raise ValueError("Frame exceeds animation duration")
    result={}
    for track in source.get("tracks") or []:
        bone=str(track.get("bone") or "")
        if not bone or bone in result or track.get("space","local")!="local":
            raise ValueError("Tracks require unique bone names and local space")
        keys=sorted(track.get("keys") or [],key=lambda k:float(k["time"]))
        times=[float(k["time"]) for k in keys]
        if not keys or len(times)!=len(set(times)) or any(not math.isfinite(t) or t<0 or t>duration+1e-8 for t in times):
            raise ValueError("Animation keys require unique finite times within duration")
        pose={}
        for channel in _CHANNELS:
            samples=[(float(key["time"]),_vector(key[channel])) for key in keys if channel in key]
            if not samples:continue
            left=samples[0];right=samples[-1]
            if time<=left[0]:right=left
            elif time>=right[0]:left=right
            else:
                left,right=next((a,b) for a,b in zip(samples,samples[1:]) if a[0]<=time<=b[0])
            alpha=(time-left[0])/(right[0]-left[0]) if right[0]>left[0] else 0
            delta=[b-a for a,b in zip(left[1],right[1])]
            if channel=="rotation":delta=[(v+180)%360-180 for v in delta]
            pose[channel]=[a+alpha*d for a,d in zip(left[1],delta)]
        if not pose:raise ValueError("Animation track has no supported local transform channels")
        result[bone]=pose
    if not result:raise ValueError("Source contains no sampled pose tracks")
    return result


def update_skeleton_pose(values: Mapping[str, Any], pose: Mapping[str, Any], *, target: str = "reference",
                         channels: Iterable[str] = ("translation","rotation"), bones: Iterable[str] | None = None,
                         allow_partial: bool = True) -> dict[str, Any]:
    if target not in {"reference","retarget"}:raise ValueError("Target must be reference or retarget")
    channels=tuple(channels)
    if not channels or set(channels)-set(_CHANNELS):raise ValueError("Select valid transform channels")
    candidate=deepcopy(dict(values));rows=candidate.get("bones") or []
    names={str(r.get("name") or r.get("id") or "") for r in rows}
    selected=names if bones is None else set(bones)
    if selected-names:raise ValueError("Selected bones are absent from the target skeleton")
    if not allow_partial and (set(pose)-names or selected-set(pose)):
        raise ValueError("Source and selected skeleton bones do not match")
    changed=[]
    for row in rows:
        name=str(row.get("name") or row.get("id") or "")
        if name not in selected or name not in pose:continue
        patch={key:_vector(value) for key,value in pose[name].items() if key in channels}
        if not patch:continue
        if target=="reference":
            original=deepcopy(row.get("reference_pose") or row.get("transform") or {})
            original.update(patch);row["reference_pose"]=original
            if "translation" in patch and "reference_translation" in row:row["reference_translation"]=patch["translation"]
        else:
            original=deepcopy(candidate.setdefault("retarget_pose",{}).get(name) or {})
            original.update(patch);candidate["retarget_pose"][name]=original
        changed.append(name)
    if not changed:raise ValueError("No matching bone channels were sampled")
    return {"properties":candidate,"updated_bones":changed,"ignored_source_bones":sorted(set(pose)-names),
            "unchanged_bones":sorted(names-set(changed)),"target":target,
            "warnings":["Reference-pose change does not rebind skinned meshes or update inverse bind matrices."] if target=="reference" else []}
