"""Pose/trajectory search over a baked humanoid clip library.

This is a host-side selector. It produces a clip and sample time for animation
playback; a native player must explicitly consume its decision to display it.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping


SCHEMA = "tech_connector.retargeted_motion_library.v1"
_VELOCITIES = {
    "idle": (0.0, 0.0), "walk": (0.0, 2.2), "run": (0.0, 5.5),
    "walk_back": (0.0, -2.0), "strafe_left": (-3.5, 0.0),
    "strafe_right": (3.5, 0.0), "crouch_idle": (0.0, 0.0),
    "crouch_move": (0.0, 1.2), "crawl_idle": (0.0, 0.0), "crawl": (0.0, 0.65),
    "jump_start": (0.0, 0.0), "jump_air": (0.0, 0.0),
    "jump_land": (0.0, 0.0),
}
_JOINTS = ("l_hand", "r_hand", "l_ankle", "r_ankle")


@dataclass(frozen=True)
class MotionDecision:
    clip_id: str
    frame: int
    time_seconds: float
    cost: float
    blend_seconds: float


@dataclass(frozen=True)
class PoseSearchDecision:
    """A canonical feature-vector decision shared with external runtimes."""

    pose_index: int
    cost: float


def select_pose_search_vector(
    pose_values: list[list[float]], query_values: list[float],
    weights_sqrt: list[float] | None = None,
) -> PoseSearchDecision:
    """Choose the lowest weighted squared-distance pose.

    Pose Search databases store normalized feature vectors and square-root
    weights. Keeping this small canonical selector separate from the semantic
    clip-role helper lets TC consume the exact same database corpus as Unreal,
    while preserving deterministic lowest-index tie breaking.
    """
    if not pose_values:
        raise ValueError("Pose Search corpus is empty")
    cardinality = len(query_values)
    if cardinality <= 0:
        raise ValueError("Pose Search query is empty")
    weights = weights_sqrt if weights_sqrt is not None else [1.0] * cardinality
    if len(weights) != cardinality:
        raise ValueError("Pose Search weights do not match query cardinality")
    if not all(math.isfinite(float(value)) for value in (*query_values, *weights)):
        raise ValueError("Pose Search query and weights must be finite")

    best_index = -1
    best_cost = math.inf
    for pose_index, pose in enumerate(pose_values):
        if len(pose) != cardinality:
            raise ValueError(f"Pose {pose_index} does not match query cardinality")
        if not all(math.isfinite(float(value)) for value in pose):
            raise ValueError(f"Pose {pose_index} contains a non-finite value")
        cost = math.fsum(
            ((float(pose_value) - float(query_value)) * float(weight)) ** 2
            for pose_value, query_value, weight in zip(pose, query_values, weights)
        )
        if (cost, pose_index) < (best_cost, best_index):
            best_index = pose_index
            best_cost = cost
    return PoseSearchDecision(pose_index=best_index, cost=best_cost)


def load_motion_library(path: str | Path) -> dict[str, Any]:
    library = json.loads(Path(path).read_text(encoding="utf-8"))
    if library.get("schema") != SCHEMA:
        raise ValueError("Unsupported motion library schema")
    if not library.get("clips"):
        raise ValueError("Motion library has no clips")
    for clip_id, clip in library["clips"].items():
        if clip_id not in _VELOCITIES:
            raise ValueError(f"Unknown motion clip role: {clip_id}")
        frames = clip.get("pose_features") or []
        if len(frames) != clip.get("frames"):
            raise ValueError(f"Missing per-frame pose data: {clip_id}")
        if not Path(clip["path"]).is_file():
            raise FileNotFoundError(clip["path"])
        if clip.get("sha256"):
            digest = hashlib.sha256()
            with Path(clip["path"]).open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != clip["sha256"]:
                raise ValueError(f"Motion clip has changed since baking: {clip_id}")
    return library


def select_motion_frame(
    library: Mapping[str, Any], *, stance: str, desired_velocity: tuple[float, float],
    current_pose: Mapping[str, Any] | None = None, current_clip: str = "",
    current_frame: int = -1, jump_phase: str = "", elapsed_seconds: float | None = None,
) -> MotionDecision:
    """Choose a frame by desired 0.2/0.4s trajectory and four-joint pose.

    Horizontal velocity uses character-local (right, forward) metres/second.
    Jump phases are hard constraints, preventing a ground/crawl pose in midair.
    Clip/frame continuity lowers oscillation; locomotion still changes when the
    trajectory benefit exceeds that hysteresis.
    elapsed_seconds advances continuity by clip FPS between searches; omitting
    it preserves the legacy one-frame prediction. It does not advance playback.
    """
    if elapsed_seconds is not None and (not math.isfinite(elapsed_seconds) or elapsed_seconds < 0):
        raise ValueError("Motion search elapsed_seconds must be finite and nonnegative")
    if not all(math.isfinite(float(value)) for value in desired_velocity):
        raise ValueError("Motion search velocity must be finite")
    if jump_phase:
        if jump_phase not in {"start", "air", "land"}:
            raise ValueError(f"Unknown jump phase: {jump_phase}")
        candidates = [f"jump_{jump_phase}"]
    elif stance == "stand":
        candidates = ["idle", "walk", "run", "walk_back", "strafe_left", "strafe_right"]
    elif stance == "crouch":
        candidates = ["crouch_idle", "crouch_move"]
    elif stance == "crawl":
        candidates = ["crawl_idle", "crawl"]
    else:
        raise ValueError(f"Unknown stance: {stance}")
    best: MotionDecision | None = None
    for clip_id in candidates:
        clip = library["clips"].get(clip_id)
        if not clip:
            continue
        velocity = _VELOCITIES[clip_id]
        # Two future trajectory horizons, in metres, discriminate starts,
        # sprinting, backward motion and strafing without relying on clip names.
        trajectory_cost = sum(
            ((desired_velocity[0] - velocity[0]) * horizon) ** 2
            + ((desired_velocity[1] - velocity[1]) * horizon) ** 2
            for horizon in (0.2, 0.4)
        ) * 5.0
        for feature in clip["pose_features"]:
            frame = int(feature["frame"])
            cost = trajectory_cost
            if current_pose:
                cost += 2.0 * (float(current_pose.get("pelvis_height", 0.0))
                               - float(feature["pelvis_height"])) ** 2
                current_joints = current_pose.get("joints") or {}
                for name in _JOINTS:
                    if name in current_joints and name in feature["joints"]:
                        cost += sum((float(a) - float(b)) ** 2 for a, b in
                                    zip(current_joints[name], feature["joints"][name]))
            if clip_id == current_clip:
                cost -= 0.06
                if current_frame >= 0:
                    frame_count = int(clip["frames"])
                    advance = 1 if elapsed_seconds is None else max(0, int(round(elapsed_seconds * float(clip["fps"]))))
                    if clip.get("loop"):
                        predicted = (current_frame + advance) % frame_count
                        distance = abs(frame - predicted)
                        distance = min(distance, frame_count - distance)
                    else:
                        predicted = min(current_frame + advance, frame_count - 1)
                        distance = abs(frame - predicted)
                    cost += distance * 0.005
            decision = MotionDecision(clip_id, frame, frame / float(clip["fps"]),
                                      cost, 0.08 if clip_id.startswith("jump") else 0.14)
            if best is None or (decision.cost, decision.clip_id, decision.frame) < (
                    best.cost, best.clip_id, best.frame):
                best = decision
    if best is None:
        raise ValueError(f"No clips available for {jump_phase or stance}")
    return best
