"""Inspect frames actually rendered from a native input recording.

Capture is opt-in. Review flags point to specific evidence for an artist or
developer to inspect. A clean report cannot establish fun or animation quality.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import shutil
import statistics
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from ..runtime.player_renderer import DEFAULT_RENDERER, checked_adapter, player_renderer
from .template_visual_performance_qualification_service import _image_metrics


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _summary(samples):
    if not samples:
        return None
    ordered = sorted(samples)
    return {"count": len(samples), "median": statistics.median(ordered),
            "p95": ordered[math.ceil(len(ordered) * .95) - 1]}


def _tracked_motion(state, frames, names):
    replay = state["replay"]
    if (state["frame"] != frames or not replay["complete"]
            or len(replay["event_counts"]) != frames + 1
            or replay["fields"][:3] != ["x", "y", "z"]):
        raise ValueError("Incomplete native replay history")
    result = {}
    for track in replay["tracks"]:
        name = names[track["id"]]
        samples = track["samples"]
        if len(samples) != frames + 1 or name in result or any(
                len(row) != len(replay["fields"]) or not all(map(math.isfinite, row)) for row in samples):
            raise ValueError(f"Invalid or ambiguous replay trajectory for {name}")
        distances = [math.dist(a[:3], b[:3]) for a, b in zip(samples, samples[1:])]
        peak = max(distances)
        result[name] = {"path_m": sum(distances), "max_step_m": peak,
                        "peak_frame": distances.index(peak) + 1, "steps_m": _summary(distances)}
    return result


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Non-finite or missing native motion measurement")
    return value


def _center(values):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("Expected a three-dimensional sole center")
    return tuple(map(_number, values))


class _FootTrack:
    """Measure the skinned contact patch, independently of the solver's target."""

    def __init__(self):
        self.samples = self.planted = self.unknown_support = self.reach_limited = 0
        self.steps = self.last_tick = 0
        self.support = self.anchor = None
        self.first_step = True
        self.plant_peaks = []
        self.drift_tick = self.penetration_tick = None
        self.peak_drift = self.peak_penetration = None
        self.penetrations = []
        self.gaps = []

    def observe(self, tick, contact):
        if self.last_tick == tick:
            raise ValueError(f"Duplicate sole measurement at tick {tick}")
        previous, self.last_tick = self.last_tick, tick
        if type(contact.get("planted")) is not bool or type(contact.get("vertices")) is not int:
            raise ValueError(f"Invalid sole measurement at tick {tick}")
        if contact["vertices"] < 3:
            self.support = None
            return
        self.samples += 1
        center = _center(contact.get("center"))
        self.reach_limited += _number(contact.get("reach_limit", 0)) > 0
        if "maximum_penetration" in contact:
            penetration = _number(contact["maximum_penetration"])
            if penetration < 0:
                raise ValueError(f"Invalid penetration at tick {tick}")
            if self.peak_penetration is None or penetration > self.peak_penetration:
                self.peak_penetration, self.penetration_tick = penetration, tick
            self.penetrations.append(penetration)
        if not contact["planted"]:
            self.support = None
            return

        self.planted += 1
        if "minimum_gap" in contact:
            self.gaps.append(_number(contact["minimum_gap"]))
        support = contact.get("support_id")
        deforming = contact.get("support_deforming") is True
        fixed = contact.get("support_static") is True and not deforming
        # A moving platform can rotate as well as translate. Use measured
        # coordinates in its own rigid frame, never a world-space lock target.
        has_frame = fixed or (support and contact.get("support_local_center") is not None)
        if type(support) is not int or support < 0 or not has_frame:
            self.unknown_support += 1
            self.support = None
            return
        if not fixed:
            center = _center(contact["support_local_center"])
            if deforming:
                if contact.get("support_deformation_y") is None:
                    self.unknown_support += 1
                    self.support = None
                    return
                # Only cancel actual motion of the supporting triangle.
                # Horizontal slip and any vertical residual remain visible.
                center = (center[0], center[1] - _number(contact["support_deformation_y"]), center[2])
        # A round reset can release and replant on the same floor in a single
        # tick. Segment by actual acquisition, never by displacement magnitude.
        serial = contact.get("plant_serial", 0)
        if type(serial) is not int or serial < 0:
            raise ValueError(f"Invalid plant serial at tick {tick}")
        key = support, fixed, contact["vertices"], serial
        if self.support != key or previous + 1 != tick:
            self.support, self.anchor = key, center
            self.first_step = True
            return

        # Accumulate displacement from the first sample, not frame-to-frame
        # jitter. Single-frame plants provide no evidence of zero slip.
        drift = math.dist(self.anchor, center)
        self.steps += 1
        if self.first_step:
            self.plant_peaks.append(drift)
            self.first_step = False
        else:
            self.plant_peaks[-1] = max(self.plant_peaks[-1], drift)
        if self.peak_drift is None or drift > self.peak_drift:
            self.peak_drift, self.drift_tick = drift, tick

    def report(self):
        return {"sample_frames": self.samples, "planted_frames": self.planted,
                "unknown_support_frames": self.unknown_support, "reach_limited_frames": self.reach_limited,
                "measured_steps": self.steps, "plant_drift_m": _summary(self.plant_peaks),
                "peak_drift_m": self.peak_drift, "peak_drift_tick": self.drift_tick,
                "penetration_m": _summary(self.penetrations),
                "peak_penetration_m": self.peak_penetration,
                "peak_penetration_tick": self.penetration_tick,
                "planted_gap_m": _summary(self.gaps), "deepest_gap_m": min(self.gaps, default=None)}


class _FaceTrack:
    """Keep measured ranges per rig and actor, without retaining per-frame arrays."""

    def __init__(self):
        self.lods = Counter()
        self.controls = defaultdict(dict)
        self.frames = 0

    def observe(self, tick, actor):
        if "face_lod" in actor:
            lod = actor["face_lod"]
            if type(lod) is not int or lod < 0:
                raise ValueError(f"Invalid face LOD at tick {tick}")
            self.lods[str(lod)] += 1
        if "face_controls" not in actor:
            return
        controls = actor["face_controls"]
        if not isinstance(controls, list):
            raise ValueError(f"Invalid face controls at tick {tick}")
        self.frames += 1
        seen = set()
        for row in controls:
            if (not isinstance(row, list) or len(row) != 3 or not isinstance(row[0], str)
                    or not row[0] or not isinstance(row[1], str) or not row[1]):
                raise ValueError(f"Invalid face control at tick {tick}")
            rig, key, value = row
            value = _number(value)
            if (rig, key) in seen:
                raise ValueError(f"Duplicate face control {rig}/{key} at tick {tick}")
            seen.add((rig, key))
            group = self.controls[rig]
            if key not in group:
                group[key] = {"min": value, "max": value, "min_tick": tick, "max_tick": tick, "frames": 1}
            else:
                bounds = group[key]
                if value < bounds["min"]:
                    bounds["min"], bounds["min_tick"] = value, tick
                if value > bounds["max"]:
                    bounds["max"], bounds["max_tick"] = value, tick
                bounds["frames"] += 1

    def report(self):
        return {"lod_frames": dict(self.lods) or None, "control_frames": self.frames,
                "controls": dict(self.controls) if self.frames else None}


class _RagdollTrack:
    """A missing observation ends a measured interval without proving release."""

    def __init__(self):
        self.phases = Counter()
        self.transitions = []
        self.periods = []
        self.recoveries = []
        self.last_tick = self.phase = self.locked = None
        self.conflicts = 0
        self.low = self.high = None

    def observe(self, tick, body, delta):
        if (not isinstance(body, dict) or not isinstance(body.get("phase"), str) or not body["phase"]
                or type(body.get("locked")) is not bool):
            raise ValueError(f"Invalid ragdoll state at tick {tick}")
        phase, locked = body["phase"], body["locked"]
        if phase in ("recovering", "getting_up") and "procedural" in body:
            if type(body["procedural"]) is not bool or type(body.get("face_up")) is not bool:
                raise ValueError(f"Invalid get-up choice at tick {tick}")
            if self.last_tick != tick - 1 or self.phase not in ("recovering", "getting_up"):
                self.recoveries.append({"tick": tick, "face_up": body["face_up"],
                                        "procedural": body["procedural"], "clip": body.get("get_up_clip")})
            if phase == "getting_up" and body["procedural"]:
                current = self.recoveries[-1]
                current["rise_frames"] = current.get("rise_frames", 0) + 1
                if "standing_height_ratio" in body:
                    ratio = _number(body["standing_height_ratio"])
                    current.setdefault("start_ratio", ratio)
                    current["end_ratio"] = ratio
                    current["measured_frames"] = current.get("measured_frames", 0) + 1
        blend = _number(body.get("blend"))
        if not 0 <= blend <= 1:
            raise ValueError(f"Invalid physics blend at tick {tick}")
        self.low = blend if self.low is None else min(self.low, blend)
        self.high = blend if self.high is None else max(self.high, blend)
        self.phases[phase] += 1
        if phase == "active":
            self.conflicts += locked or blend > 1e-6
        elif phase in ("entering", "ragdoll", "recovering", "getting_up"):
            self.conflicts += not locked

        consecutive = self.last_tick == tick - 1
        if consecutive and phase != self.phase:
            self.transitions.append({"tick": tick, "from": self.phase, "to": phase})
        if locked:
            if not consecutive or not self.locked:
                self.periods.append({"start_tick": tick, "frames": 0, "seconds": 0.0, "release_tick": None})
            period = self.periods[-1]
            period["frames"] += 1
            if delta is None or period["seconds"] is None:
                period["seconds"] = None
            else:
                if _number(delta) <= 0:
                    raise ValueError(f"Invalid simulation step at tick {tick}")
                period["seconds"] += delta
        elif consecutive and self.locked:
            self.periods[-1]["release_tick"] = tick
        self.last_tick, self.phase, self.locked = tick, phase, locked

    def report(self, frames):
        durations = [period["seconds"] for period in self.periods]
        releases = [p["release_tick"] for p in self.periods if p["release_tick"] is not None]
        return {"phase_frames": dict(self.phases), "phase_changes": self.transitions,
                "recoveries": self.recoveries,
                "blend_min": self.low, "blend_max": self.high, "lock_periods": self.periods,
                "locked_frames": sum(p["frames"] for p in self.periods),
                "locked_seconds": None if None in durations else sum(durations),
                "release_ticks": releases, "inconsistent_frames": self.conflicts,
                "final_locked": self.locked if self.last_tick == frames else None,
                "final_phase": self.phase if self.last_tick == frames else None}


def _platform_frame(nav, prefix=""):
    """Build an independent deck transform. Rigid local points already include scale."""
    # The native anchors describe the sole, with the character's root
    # offset always measured along world up, including on a tilted deck.
    origin = _center(nav.get(prefix + "platform_position"))
    root_y = origin[1] + _number(nav.get("ground_offset"))
    rotation = nav.get(prefix + "platform_rotation")
    if rotation is None:
        rotation = [0, nav.get(prefix + "platform_yaw"), 0]
    rx, ry, rz = map(math.radians, _center(rotation))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)

    def world(point):
        x, y, z = point
        y, z = y * cx - z * sx, y * sx + z * cx
        x, z = x * cy + z * sy, z * cy - x * sy
        return origin[0] + x * cz - y * sz, root_y + x * sz + y * cz, origin[2] + z

    return world


class _PlatformTrack:
    """Check a moving goal against the initial deck frame and reconstructed world transforms."""

    def __init__(self, nav):
        self.name = nav["goal_platform"]
        self.local_goal = _center(nav.get("goal_local_position"))
        self.initial_goal = _platform_frame(nav, "initial_")(self.local_goal)
        self.frames = self.riding = self.wrong_support = self.arrival_contacts = 0
        self.max_error = self.travel = self.max_drift = 0.0
        self.anchor = self.last_position = self.last_support = None

    def observe(self, nav, position, goal, local_position, mesh):
        world = _platform_frame(nav)
        self.frames += 1
        self.max_error = max(self.max_error,
                             math.dist(self.local_goal, _center(nav.get("goal_local_position"))),
                             math.dist(goal, world(self.local_goal)))
        aboard = nav.get("support") == self.name and local_position is not None
        if aboard:
            self.riding += 1
            self.max_error = max(self.max_error, math.dist(position, world(local_position)))
            if self.last_position is not None:
                # Predict how far the previous rider position would move with
                # the platform alone, independent of locomotion or counters.
                self.travel += math.dist(self.last_position, world(self.last_support))
            self.last_position, self.last_support = position, local_position
        else:
            self.last_position = None
        if not nav["arrived"]:
            self.anchor = None
        elif not aboard or (mesh and mesh.get("contact_vertices") and mesh.get("support_id") != nav["support_id"]):
            self.wrong_support += 1
        else:
            if mesh and mesh.get("contact_vertices"):
                self.arrival_contacts += 1
            if self.anchor is None:
                self.anchor = local_position
            self.max_drift = max(self.max_drift, math.dist(self.anchor, local_position))

    def report(self):
        return {"name": self.name, "frames": self.frames, "riding_frames": self.riding,
                "initial_goal": list(self.initial_goal), "local_goal": list(self.local_goal),
                "max_transform_error_m": self.max_error, "measured_carry_m": self.travel,
                "wrong_support_frames": self.wrong_support, "arrival_contact_captures": self.arrival_contacts,
                "max_arrival_drift_m": self.max_drift}


class _NavigationTrack:
    """Measure travel and destination error from transforms, independently of path status."""

    def __init__(self):
        self.frames = self.failed_frames = self.stationary = self.longest_stop = 0
        self.travel = self.error = 0.0
        self.terrain_frames = self.support_frames = self.missing_support = 0
        self.ground_travel = self.carried = 0.0
        self.support = self.local = self.platform = self.agent_height = None
        self.shuttle = self.authored_height = None
        self.wait_frames = self.terrain_goal_frames = 0
        self.shuttle_travel = {}
        self.support_sequence = []
        self.max_carriage_error = 0.0
        self.low = self.high = self.y = self.goal_y = None
        self.peak_slope = self.ground_error = 0.0
        self.position = self.goal = self.last_tick = self.first_arrival = None
        self.moving_clips = Counter()
        self.arrived = False
        self.plans = self.avoidance_steps = 0

    def observe(self, tick, nav, clip, advancing, mesh=None):
        if not isinstance(nav, dict) or any(type(nav.get(k)) is not bool for k in ("arrived", "failed")):
            raise ValueError(f"Invalid navigation state at tick {tick}")
        for key in ("position", "goal"):
            if not isinstance(nav.get(key), list) or len(nav[key]) != 2:
                raise ValueError(f"Expected an XZ navigation {key} at tick {tick}")
        position = tuple(map(_number, nav["position"]))
        goal = tuple(map(_number, nav["goal"]))
        radius = _number(nav.get("radius"))
        if radius <= 0 or any(type(nav.get(k)) is not int or nav[k] < 0 for k in ("plans", "avoidance_steps")):
            raise ValueError(f"Invalid navigation radius or counters at tick {tick}")
        support = local = shuttle = None
        if nav.get("follows_terrain"):
            if type(nav.get("waiting_for_deck", False)) is not bool:
                raise ValueError(f"Invalid shuttle waiting flag at tick {tick}")
            self.wait_frames += nav.get("waiting_for_deck", False)
            if "terrain_goal_height" in nav:
                self.terrain_goal_frames += 1
                authored = _number(nav["terrain_goal_height"])
                if self.authored_height is not None and self.authored_height != authored:
                    raise ValueError(f"Terrain goal changed during transit at tick {tick}")
                self.authored_height = authored
            self.terrain_frames += 1
            self.y, self.goal_y = _number(nav.get("height")), _number(nav.get("goal_height"))
            self.low = self.y if self.low is None else min(self.low, self.y)
            self.high = self.y if self.high is None else max(self.high, self.y)
            self.peak_slope = max(self.peak_slope, abs(_number(nav.get("slope_degrees"))))
            surface = _number(nav.get("ground_height")) + _number(nav.get("ground_offset"))
            self.ground_error = max(self.ground_error, abs(self.y - surface))
            if "agent_height" in nav:
                height = _number(nav["agent_height"])
                if height <= 0:
                    raise ValueError(f"Invalid agent height at tick {tick}")
                self.agent_height = height
            if "support_id" in nav:
                support = nav["support_id"]
                if type(support) is not int or support < 0:
                    raise ValueError(f"Invalid terrain support at tick {tick}")
                if support:
                    self.support_frames += 1
                    local = _center(nav.get("support_local_position"))
                    if support != self.support:
                        self.support_sequence.append(nav.get("support", support))
                    if "shuttle_position" in nav:
                        shuttle = _center(nav["shuttle_position"])
                        if (self.last_tick == tick-1 and support == self.support and self.shuttle is not None
                                and self.local is not None):
                            # Shuttle translation is measured independently of the path counter.
                            # Subtract walking in deck space from the observed root movement.
                            delta = tuple(b-a for a, b in zip(self.shuttle, shuttle))
                            moved = (position[0]-self.position[0], self.y-self.previous_y,
                                     position[1]-self.position[1])
                            relative = tuple(b-a for a, b in zip(self.local, local))
                            error = abs(math.dist(moved, delta) - math.hypot(*relative))
                            self.max_carriage_error = max(self.max_carriage_error, error)
                            self.shuttle_travel[support] = self.shuttle_travel.get(support, 0.) + math.hypot(*delta)
                else:
                    self.missing_support += 1
                self.carried = _number(nav.get("carried_distance", 0))
            if nav.get("goal_platform"):
                if self.platform is None:
                    self.platform = _PlatformTrack(nav)
                if nav["goal_platform"] != self.platform.name:
                    raise ValueError(f"Changed goal platform at tick {tick}")
                self.platform.observe(nav, (position[0], self.y, position[1]), (goal[0], self.goal_y, goal[1]),
                                      local, mesh)
        self.frames += 1
        self.plans = nav["plans"]
        self.avoidance_steps = nav["avoidance_steps"]
        self.failed_frames += nav["failed"]
        self.arrived = nav["arrived"]
        if self.arrived and self.first_arrival is None:
            self.first_arrival = tick
        if self.last_tick == tick - 1:
            step = math.dist(position, self.position)
            self.travel += step
            if local is not None and support == self.support and self.local is not None:
                step = math.hypot(local[0] - self.local[0], local[2] - self.local[2])
            self.ground_travel += step
            if advancing and step > 1e-6:
                self.moving_clips[clip] += 1
            self.stationary = self.stationary + 1 if step < 1e-6 and not self.arrived else 0
            self.longest_stop = max(self.stationary, self.longest_stop)
        else:
            self.stationary = 0
        self.shuttle, self.previous_y = shuttle, self.y
        self.support, self.local = support, local
        self.last_tick, self.position, self.goal = tick, position, goal
        self.error = math.dist(position, goal)

    def report(self, frames):
        return {"frames": self.frames, "travel_xz": self.travel, "final_distance_xz": self.error,
                "final_xz": list(self.position), "goal_xz": list(self.goal),
                "terrain_frames": self.terrain_frames, "final_y": self.y, "goal_y": self.goal_y,
                "agent_height": self.agent_height, "final_support_id": self.support,
                "support_frames": self.support_frames, "missing_support_frames": self.missing_support,
                "relative_travel_xz": self.ground_travel, "reported_carry_m": self.carried,
                "platform": self.platform.report() if self.platform else None,
                "support_sequence": self.support_sequence, "deck_wait_frames": self.wait_frames,
                "shuttle_travel_m": self.shuttle_travel, "max_carriage_error_m": self.max_carriage_error,
                "terrain_goal_frames": self.terrain_goal_frames, "authored_goal_y": self.authored_height,
                "min_y": self.low, "max_y": self.high, "peak_slope_degrees": self.peak_slope,
                "max_ground_error_m": self.ground_error if self.terrain_frames else None,
                "moving_clips": dict(self.moving_clips),
                "first_arrival": self.first_arrival, "failed_frames": self.failed_frames,
                "longest_stop_frames": self.longest_stop, "plans": self.plans,
                "avoidance_steps": self.avoidance_steps,
                "final_arrived": self.arrived if self.last_tick == frames else None}


def _crowd_overlap(walkers):
    """Find the worst intersecting agent pair without scanning all pairs in a crowd."""
    width = 2 * max(row["radius"] for _, row in walkers)
    cells = defaultdict(list)
    worst, pair = 0.0, None
    for actor, row in walkers:
        x, z = row["position"]
        bottom = row.get("ground_height") if row.get("follows_terrain") else None
        top = bottom + row.get("agent_height", 1.8) if bottom is not None else None
        cx, cz = math.floor(x / width), math.floor(z / width)
        for i in (cx - 1, cx, cx + 1):
            for j in (cz - 1, cz, cz + 1):
                for other, px, pz, r, low, high in cells.get((i, j), ()):
                    if low is not None and bottom is not None and min(top, high) <= max(bottom, low) + 1e-6:
                        continue
                    overlap = row["radius"] + r - math.hypot(x - px, z - pz)
                    if overlap > worst:
                        worst, pair = overlap, [other, actor]
        cells[cx, cz].append((actor, x, z, row["radius"], bottom, top))
    return worst, pair


class _MeshContactTrack:
    """Check captured skin against colliders, separately from IK and animation flags."""

    def __init__(self):
        self.captures = self.vertices = self.measured = self.penetrating = self.touching = 0
        self.worst = self.highest = self.highest_tick = None
        self.phases = defaultdict(Counter)
        self.plants = self.recoveries = self.unsupported = 0
        self.worst_gap = None

    def observe(self, tick, sample, phase):
        counts = ("sections", "vertices", "supported_vertices", "contact_vertices", "penetrating_vertices")
        if not isinstance(sample, dict) or any(type(sample.get(k)) is not int or sample[k] < 0 for k in counts):
            raise ValueError(f"Invalid skinned vertex counts at tick {tick}")
        sections, total, supported, touching, penetrating = (sample[k] for k in counts)
        if not sections or not total or not touching + penetrating <= supported <= total:
            raise ValueError(f"Inconsistent mesh contact counts at tick {tick}")
        self.captures += 1
        self.vertices += total
        stats = self.phases[phase]
        stats["captures"] += 1
        if not supported:
            if sample.get("min_clearance_m") is not None:
                raise ValueError(f"Mesh clearance without support at tick {tick}")
            return
        clearance = _number(sample.get("min_clearance_m"))
        tolerance = _number(sample.get("tolerance_m"))
        depth = _number(sample.get("max_penetration_m"))
        support = sample.get("support_id")
        joint = sample.get("worst_joint")
        if (not 0 < tolerance <= .01 or type(support) is not int or support < 0 or not isinstance(joint, str)
                or not math.isclose(depth, max(0, -clearance), abs_tol=1e-6)
                or (bool(penetrating) != (clearance < -tolerance) and abs(clearance + tolerance) > 1e-6)
                or (touching and clearance > tolerance + 1e-6)):
            raise ValueError(f"Inconsistent mesh contact measurement at tick {tick}")
        self.measured += 1
        self.penetrating += bool(penetrating)
        self.touching += bool(touching)
        stats["in_tolerance"] += bool(touching and not penetrating)
        stats["penetrating"] += bool(penetrating)
        stats["above_surface"] += not (touching or penetrating)
        if self.highest is None or clearance > self.highest:
            self.highest, self.highest_tick = clearance, tick
        if self.worst is None or clearance < self.worst["clearance_m"]:
            self.worst = {"tick": tick, "phase": phase, "joint": joint, "support_id": support,
                          "point": list(_center(sample.get("worst_point"))), "clearance_m": clearance,
                          "penetration_m": depth, "vertices_below_tolerance": penetrating}

    def check_support(self, tick, actor, planted):
        # Compare the animation's claim to this actor's submitted skin on this
        # tick. Grounded controllers alone still allow a normal flight phase.
        sample = actor["mesh_contact"]
        phase = actor.get("ragdoll", {}).get("phase")
        recovering = phase in ("recovering", "getting_up")
        self.plants += planted
        self.recoveries += recovering
        if not (planted or recovering) or sample["contact_vertices"] or sample["penetrating_vertices"]:
            return
        self.unsupported += 1
        gap = sample["min_clearance_m"] if sample["supported_vertices"] else None
        if gap is not None and (not self.worst_gap or gap > self.worst_gap["clearance_m"]):
            self.worst_gap = {"tick": tick, "clearance_m": gap, "during": phase if recovering else "foot plant"}

    def report(self):
        return {"captures": self.captures, "vertex_samples": self.vertices, "supported_captures": self.measured,
                "planted_captures": self.plants, "recovery_captures": self.recoveries,
                "unsupported_captures": self.unsupported, "worst_support_gap": self.worst_gap,
                "contact_captures": self.touching, "penetrating_captures": self.penetrating,
                "highest_clearance_m": self.highest, "highest_tick": self.highest_tick, "worst": self.worst,
                "phases": {key: dict(stats) for key, stats in self.phases.items()}}


class _ActorTrack:
    def __init__(self):
        self.clips = Counter()
        self.markers = Counter()
        self.poses = Counter()
        self.mesh = self.face = self.ragdoll = self.navigation = None
        self.speeds = []
        self.advancing_frames = 0
        self.feet = defaultdict(_FootTrack)
        self.last_tick = self.clip = self.time = None
        self.grounded_frames = self.unfitted_frames = self.supported_frames = 0
        self.last_grounded = self.unlocked = self.longest_unlocked = 0

    def observe(self, tick, actor, delta):
        clip = actor.get("clip")
        if self.last_tick == tick or not isinstance(clip, str):
            raise ValueError(f"Duplicate or invalid character motion at tick {tick}")
        time = _number(actor.get("time_seconds"))
        speed = _number(actor.get("playback_speed"))
        advancing = self.last_tick == tick - 1 and self.clip == clip and time > self.time
        if advancing:
            self.advancing_frames += 1
        self.last_tick, self.clip, self.time = tick, clip, time
        self.clips[clip] += 1
        pose = actor.get("pose", "")
        if not isinstance(pose, str):
            raise ValueError(f"Invalid pose identity at tick {tick}")
        if pose:
            self.poses[pose] += 1
        if "face_lod" in actor or "face_controls" in actor:
            if self.face is None:
                self.face = _FaceTrack()
            self.face.observe(tick, actor)
        if "navigation" in actor:
            if self.navigation is None:
                self.navigation = _NavigationTrack()
            self.navigation.observe(tick, actor["navigation"], clip, advancing, actor.get("mesh_contact"))
        if "ragdoll" in actor:
            if self.ragdoll is None:
                self.ragdoll = _RagdollTrack()
            self.ragdoll.observe(tick, actor["ragdoll"], delta)
        if "mesh_contact" in actor:
            if self.mesh is None:
                self.mesh = _MeshContactTrack()
            phase = actor.get("ragdoll", {}).get("phase") or clip or "unanimated"
            self.mesh.observe(tick, actor["mesh_contact"], phase)
        markers = actor.get("markers", [])
        if not isinstance(markers, list) or any(not isinstance(key, str) for key in markers):
            raise ValueError(f"Invalid animation markers at tick {tick}")
        self.markers.update(markers)
        self.speeds.append(speed)
        return clip, time, speed

    def measure_support(self, tick, actor):
        if "mesh_contact" in actor:
            planted = any(f.last_tick == tick and f.support is not None for f in self.feet.values())
            self.mesh.check_support(tick, actor, planted)
        # A low drift number means little if a foot reacquires every tick.
        # Count only uninterrupted observations on a known support. Missing
        # ground state in legacy captures or clip-only playback is unknown.
        if "grounded" not in actor:
            return
        if type(actor["grounded"]) is not bool or type(actor.get("soles_fitted")) is not bool:
            raise ValueError(f"Invalid character support at tick {tick}")
        # A ragdoll intentionally releases gait locks during physical control.
        if not actor["grounded"] or ("ragdoll" in actor and actor["ragdoll"]["locked"]):
            return
        self.grounded_frames += 1
        self.unfitted_frames += not actor["soles_fitted"]
        if self.last_grounded + 1 != tick:
            self.unlocked = 0
        self.last_grounded = tick
        if any(f.last_tick == tick and f.support is not None and not f.first_step
               for f in self.feet.values()):
            self.supported_frames += 1
            self.unlocked = 0
        else:
            self.unlocked += 1
            self.longest_unlocked = max(self.longest_unlocked, self.unlocked)

    def report(self, name, frames):
        return {"name": name, "grounded_frames": self.grounded_frames,
                "poses": dict(self.poses) or None, "face": self.face.report() if self.face else None,
                "ragdoll": self.ragdoll.report(frames) if self.ragdoll else None,
                "navigation": self.navigation.report(frames) if self.navigation else None,
                "mesh_contact": self.mesh.report() if self.mesh else None,
                "final_clip": self.clip if self.last_tick == frames else None,
                "grounded_without_fit": self.unfitted_frames,
                "sustained_contact_frames": self.supported_frames,
                "longest_grounded_without_contact": self.longest_unlocked, "frames": len(self.speeds), "clips": dict(self.clips),
                "markers": dict(self.markers), "playback_speed": _summary(self.speeds), "advancing_frames": self.advancing_frames,
                "feet": {side: foot.report() for side, foot in self.feet.items()}}


class _JointError:
    """Peak scene constraint error over the supplied simulation ticks."""

    def __init__(self):
        self.frames = 0
        self.peak = self.peak_tick = None
        self.metres = self.metres_tick = None
        self.unscaled = self.unscaled_tick = None

    def observe(self, tick, error, scale):
        self.frames += 1
        if self.peak is None or error > self.peak:
            self.peak, self.peak_tick = error, tick
        if scale is None:
            if self.unscaled is None or error > self.unscaled:
                self.unscaled, self.unscaled_tick = error, tick
        else:
            distance = _number(error * scale)
            if self.metres is None or distance > self.metres:
                self.metres, self.metres_tick = distance, tick

    def report(self):
        if not self.frames:
            return None
        return {"sample_frames": self.frames, "maximum_joint_position_error": self.peak,
                "peak_tick": self.peak_tick, "peak_m": self.metres, "peak_m_tick": self.metres_tick,
                "unscaled_peak": self.unscaled, "unscaled_peak_tick": self.unscaled_tick}


class _GroundTracks:
    """Correlate stamps with the measured contacts, independent of the rendered image."""

    def __init__(self):
        from ..runtime.ground_response import ground_response_presets
        self.materials = set(ground_response_presets()) - {"dry"}
        self.shapes, self.surfaces = Counter(), Counter()
        self.plants = {}
        self.sequence = self.transfers = self.peak = self.checked = 0

    def observe(self, item, names, tick):
        count = item.get("ground_track_count")
        sequence = item.get("ground_track_sequence")
        marks = item.get("new_ground_tracks")
        if (type(count) is not int or type(sequence) is not int or not isinstance(marks, list)
                or not len(marks) <= count <= min(1024, sequence)
                or sequence != self.sequence + len(marks)):
            raise ValueError(f"Incomplete ground track capture at tick {tick}")
        self.peak = max(self.peak, count)
        if not marks:
            return
        contacts = {(c.get("actor_id"), c["side"]): c for c in item.get("sole_contacts", ())}
        for mark in marks:
            self.sequence += 1
            actor, receiver = mark["source"], mark["receiver"]
            shape, material = mark["shape"], mark["surface"]
            center = _center(mark["center"])
            normal, forward = _center(mark["normal"]), _center(mark["forward"])
            if (mark["sequence"] != self.sequence or type(actor) is not int or actor <= 0
                    or type(receiver) is not int or receiver <= 0 or actor == receiver
                    or not mark["receiver_name"] or names.get(receiver, mark["receiver_name"]) != mark["receiver_name"]
                    or shape not in ("left_foot", "right_foot", "tire") or material not in self.materials
                    or abs(math.hypot(*normal) - 1.) > .001 or abs(math.hypot(*forward) - 1.) > .001
                    or abs(sum(x * y for x, y in zip(normal, forward))) > .001
                    or min(_number(mark["width"]), _number(mark["length"])) <= 0
                    or not 0 < _number(mark["opacity"]) <= 1 or not 0 <= _number(mark["slip"]) <= 1
                    or not .1 <= _number(mark["lifetime"]) <= 600 or not 0 <= _number(mark["depth_m"]) <= .15
                    or type(mark["transfer"]) is not bool or (mark["transfer"] and mark["depth_m"])):
                raise ValueError(f"Invalid ground track {self.sequence} at tick {tick}")
            if shape != "tire":
                key = actor, shape.split("_")[0]
                sole = contacts.get(key)
                if (not sole or not sole["planted"] or sole["support_id"] != receiver
                        or not sole.get("plant_serial") or self.plants.get(key) == sole["plant_serial"]
                        or math.dist(center, _center(sole["center"])) > math.hypot(mark["width"], mark["length"])):
                    raise ValueError(f"Footprint without a matching new plant at tick {tick}")
                self.plants[key] = sole["plant_serial"]
                self.checked += 1
            self.shapes[shape] += 1
            self.surfaces[material] += 1
            self.transfers += mark["transfer"]

    def report(self):
        return {"marks": self.sequence, "peak_active": self.peak, "shapes": dict(self.shapes),
                "surfaces": dict(self.surfaces), "transfers": self.transfers, "verified_plants": self.checked}


def _review_water(rows, tick, tracks):
    """Summarize actual wet ticks per body without counting dry periods as samples."""
    if not isinstance(rows, list):
        raise ValueError(f"Invalid water contacts at tick {tick}")
    for row in rows:
        if not isinstance(row, dict) or type(row.get("frame")) is not int or row["frame"] != tick:
            raise ValueError(f"Invalid water contact tick {tick}")
        name, surface = row.get("body"), row.get("surface")
        if not all(isinstance(key, str) and key for key in (name, surface)):
            raise ValueError(f"Missing water contact identity at tick {tick}")
        displaced = _number(row.get("displaced_m3"))
        submerged = _number(row.get("submerged"))
        speed = _number(row.get("relative_speed_m_s"))
        lift = _number(row.get("lift_newtons"))
        wakes = row.get("wake_count")
        if (not 0 < submerged <= 1 or displaced <= 0 or speed < 0
                or type(wakes) is not int or wakes < 0):
            raise ValueError(f"Invalid water measurements at tick {tick}")
        position = row.get("position")
        if not isinstance(position, list) or len(position) != 3:
            raise ValueError(f"Missing body position at tick {tick}")
        for value in (*position, row.get("seconds"), row.get("surface_y")):
            _number(value)
        track = tracks.setdefault(name, {
            "first_tick": tick, "last_tick": 0, "wet_ticks": 0, "surfaces": {},
            "mean_displaced_m3": 0., "mean_lift_newtons": 0., "max_submerged": 0.,
            "max_relative_speed_m_s": 0., "peak_surface_wakes": 0,
        })
        if track["last_tick"] >= tick:
            raise ValueError(f"Duplicate water contact for {name} at tick {tick}")
        track["last_tick"] = tick
        track["wet_ticks"] += 1
        track["surfaces"][surface] = track["surfaces"].get(surface, 0) + 1
        for key, value in (("mean_displaced_m3", displaced), ("mean_lift_newtons", lift)):
            track[key] += (value - track[key]) / track["wet_ticks"]
        track["max_submerged"] = max(track["max_submerged"], submerged)
        track["max_relative_speed_m_s"] = max(track["max_relative_speed_m_s"], speed)
        track["peak_surface_wakes"] = max(track["peak_surface_wakes"], wakes)


def _inspect_profiles(path, frames, captures, names, *, measure_all=False, renderer=None):
    # Receipts predating backend selection were Direct3D 11 only, sometimes without adapter flags.
    legacy = renderer is None
    renderer = DEFAULT_RENDERER if legacy else player_renderer(renderer)
    ground = None
    effects = Counter()
    water = {}
    frame_work = []
    fx_times = []
    gpu, cpu, render, foot_ms, mesh_ms = [], [], [], [], []
    actors = defaultdict(_ActorTrack)
    differences = Counter()
    concurrent = unassigned = shared_clip_different_speeds = 0
    pose_checks = pose_conflicts = 0
    separation = {"frames": 0, "overlap_frames": 0, "maximum_overlap_xz": 0.0, "tick": None, "pair": None}
    first_conflict = None
    scene_error, ragdoll_error = _JointError(), _JointError()
    dimensions, adapters = set(), set()
    seen = ankle_frames = 0
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            item = json.loads(line)
            if (item["type"] != "frame" or item["frame"] != seen
                    or _number(item["render_wall_ms"]) <= 0):
                raise ValueError(f"Missing or out-of-order rendered profile at tick {seen + 1}")
            seen += 1
            if "water_contacts" in item:
                _review_water(item["water_contacts"], seen, water)
            if "effects" in item:
                fx = item["effects"]
                elapsed = _number(fx["simulation_ms"])
                if elapsed < 0 or not math.isfinite(elapsed):
                    raise ValueError(f"Invalid effect duration at tick {seen}")
                fx_times.append(elapsed)
                for metric in ("active", "live", "buffer_bytes", "systems"):
                    effects["peak_" + metric] = max(effects["peak_" + metric], int(fx[metric]))
                for metric in ("accepted", "rejected", "spawned", "dropped", "render_overflow"):
                    effects[metric] = max(effects[metric], int(fx[metric]))
                effects["peak_draws"] = max(effects["peak_draws"], int(item["fx_draws"]))
                effects["peak_submitted"] = max(effects["peak_submitted"], int(item["fx_particles"]))
                effects["drawn_frames"] += int(item["fx_draws"] > 0)
                effects["traces"] += len(fx["traces"])
            dimensions.add((item["render_width"], item["render_height"]))
            adapters.add(checked_adapter(item, renderer, legacy=legacy))
            if len(adapters) != 1:
                raise ValueError(f"The replay changed graphics adapter at tick {seen}.")
            ankle_frames += int(bool(item.get("ankle_model_positions")))
            clocks = []
            characters = item.get("character_motion", ())
            if "mesh_contact_ms" in item:
                if not measure_all and seen not in captures:
                    raise ValueError(f"Unexpected mesh measurement outside capture at tick {seen}")
                mesh_ms.append(_number(item["mesh_contact_ms"]))
            elif any("mesh_contact" in actor for actor in characters):
                raise ValueError(f"Missing mesh profiling cost at tick {seen}")
            for actor in characters:
                actor_id = actor.get("actor_id")
                if type(actor_id) is not int or actor_id <= 0:
                    raise ValueError(f"Missing character identity at tick {seen}")
                clocks.append(actors[actor_id].observe(seen, actor, item.get("simulation_delta_seconds")))
                nav = actor.get("navigation")
                if nav and nav.get("support_id") in names and nav.get("support") != names[nav["support_id"]]:
                    raise ValueError(f"Support identity disagrees with the scene at tick {seen}")
            walkers = [(actor["actor_id"], actor["navigation"]) for actor in characters if "navigation" in actor]
            if len(walkers) > 1:
                depth, pair = _crowd_overlap(walkers)
                separation["frames"] += 1
                if depth > 1e-5:
                    separation["overlap_frames"] += 1
                if depth > separation["maximum_overlap_xz"]:
                    separation.update(maximum_overlap_xz=depth, tick=seen, pair=pair)
            if len(clocks) > 1:
                # Clips and source rig definitions can be shared. The runtime
                # pose is mutable and must belong to one actor at a time.
                owners = {}
                observed = 0
                for actor in characters:
                    pose = actor.get("pose")
                    if not pose:
                        continue
                    observed += 1
                    if pose in owners:
                        pose_conflicts += 1
                        if first_conflict is None:
                            first_conflict = {"tick": seen, "pose": pose,
                                              "actor_ids": sorted((owners[pose], actor["actor_id"]))}
                        break
                    owners[pose] = actor["actor_id"]
                if observed >= 2:
                    pose_checks += 1
                concurrent += 1
                shared_clip_different_speeds += (
                    len({(clip, speed) for clip, _, speed in clocks}) > len({c[0] for c in clocks}))
                differences.update(name for name, values in zip(("clip", "clock", "speed"), zip(*clocks))
                                   if len(set(values)) > 1)
            for contact in item.get("sole_contacts", ()):
                actor_id = contact.get("actor_id")
                if actor_id is None:
                    # Legacy profiles cannot prove which actor owned a foot.
                    unassigned += 1
                    continue
                side = contact.get("side")
                if type(actor_id) is not int or actor_id <= 0 or not isinstance(side, str) or not side:
                    raise ValueError(f"Missing sole identity at tick {seen}")
                actors[actor_id].feet[side].observe(seen, contact)
            if "ground_track_sequence" in item or "new_ground_tracks" in item or "ground_track_count" in item:
                if ground is None:
                    ground = _GroundTracks()
                ground.observe(item, names, seen)
            ragdoll = False
            for actor in characters:
                actors[actor["actor_id"]].measure_support(seen, actor)
                if "ragdoll" in actor and actor["ragdoll"]["phase"] in (
                        "entering", "ragdoll", "recovering", "getting_up"):
                    ragdoll = True
            # Include warm-up and screenshot ticks. The solver emits one peak
            # for the whole scene even if several actors fall simultaneously.
            if "maximum_joint_position_error" in item:
                error = _number(item["maximum_joint_position_error"])
                scale = item.get("meters_per_world_unit")
                if error < 0 or (scale is not None and _number(scale) <= 0):
                    raise ValueError(f"Invalid scene joint error or world scale at tick {seen}")
                scene_error.observe(seen, error, scale)
                if ragdoll:
                    ragdoll_error.observe(seen, error, scale)
            if seen > 10:
                if "foot_placement_ms" in item:
                    foot_ms.append(item["foot_placement_ms"])
                cpu.append(item["frame_ms"])
                # GPU timestamps arrive asynchronously. Sampling a screenshot
                # adds CPU readback time, so exclude it from render wall time.
                gpu.extend(item["gpu_samples_ms"])
                if seen not in captures:
                    render.append(item["render_wall_ms"])
                    # GPU queries are asynchronous. Don't double count GPU time
                    # by adding it to the wall interval that submitted the frame.
                    frame_work.append(item["frame_ms"] + item["render_wall_ms"])
    if seen != frames or any(v < 0 or not math.isfinite(v) for seq in (gpu, cpu, render, foot_ms, mesh_ms) for v in seq):
        raise ValueError("Incomplete or invalid replay timings")
    timing = {"renderer": renderer, "render_sizes": sorted(dimensions), "adapters": sorted(adapters),
              "ankle_frames": ankle_frames, "gpu_ms": _summary(gpu), "simulation_ms": _summary(cpu),
              "render_wall_ms": _summary(render), "foot_placement_ms": _summary(foot_ms),
              "mesh_contact_ms": _summary(mesh_ms)}
    characters = {"actors": {str(key): track.report(names.get(key), frames) for key, track in actors.items()},
                  "scene_solver": {"all_frames": scene_error.report(),
                                   "during_ragdoll": ragdoll_error.report()},
                  "crowd_separation": separation if separation["frames"] else None,
                  "pose_checked_frames": pose_checks,
                  "pose_conflict_frames": pose_conflicts if pose_checks else None,
                  "first_pose_conflict": first_conflict,
                  "concurrent_frames": concurrent, "unassigned_sole_samples": unassigned,
                  "same_clip_distinct_speed_frames": shared_clip_different_speeds,
                  "distinct_clip_frames": differences["clip"], "distinct_speed_frames": differences["speed"],
                  "distinct_clock_frames": differences["clock"]}
    if water:
        timing["water_contacts"] = water
    if frame_work:
        timing["simulation_plus_render_ms"] = {
            **_summary(frame_work), "max": max(frame_work),
            "over_60hz_budget": sum(t > 1000 / 60 for t in frame_work),
        }
    if ground is not None:
        timing["ground_tracks"] = ground.report()
    if fx_times:
        timing["effects"] = dict(effects, simulation_ms=_summary(fx_times))
    return timing, characters


def _contact_warnings(characters):
    # Human-scale review targets only. These alerts never certify a rig.
    solver = characters["scene_solver"]["during_ragdoll"]
    if solver:
        if solver["peak_m"] is not None and solver["peak_m"] > .05:
            yield (f"Scene solver joint error reached {solver['peak_m']:.4g} m during ragdoll on tick "
                   f"{solver['peak_m_tick']}. Inspect all scene constraints before attributing it to a character.")
        elif solver["unscaled_peak"] is not None and solver["unscaled_peak"] > .05:
            yield (f"Scene solver joint error reached {solver['unscaled_peak']:.4g} world units during ragdoll "
                   f"on tick {solver['unscaled_peak_tick']}. This exceeds 5 cm at the default metre scale. "
                   "Check world units and all scene constraints.")
    separation = characters.get("crowd_separation")
    if separation and separation["overlap_frames"]:
        yield (f"Navigation radii overlapped on {separation['overlap_frames']} frames. "
               f"Deepest overlap {separation['maximum_overlap_xz']:.4g} world units on tick "
               f"{separation['tick']} between actors {separation['pair']}.")
    conflict = characters["first_pose_conflict"]
    if conflict:
        a, b = conflict["actor_ids"]
        yield f"Actors {a} and {b} share pose {conflict['pose']} on tick {conflict['tick']}. Check pose ownership."
    for actor_id, actor in characters["actors"].items():
        name = actor["name"] or actor_id
        nav = actor.get("navigation")
        if nav and nav["failed_frames"]:
            yield f"{name} could not find a route for {nav['failed_frames']} frames. Check bounds and clearance."
        if nav and nav["missing_support_frames"]:
            yield f"{name} lost its terrain support on {nav['missing_support_frames']} frames."
        deck = nav and nav.get("platform")
        if deck and (deck["wrong_support_frames"] or deck["max_transform_error_m"] > 1e-4):
            yield f"{name} lost alignment with {deck['name']}. Check support identity and local transforms."
        if deck and deck["max_arrival_drift_m"] > .02:
            yield f"{name} drifted {deck['max_arrival_drift_m']:.4g} m on {deck['name']} after arriving."
        body = actor["ragdoll"]
        if body and body["inconsistent_frames"]:
            yield f"{name} has {body['inconsistent_frames']} inconsistent physics and movement lock samples."
        for rise in body["recoveries"] if body else ():
            if not rise["procedural"] or rise.get("rise_frames", 0) < 2:
                continue
            if rise.get("measured_frames") != rise["rise_frames"]:
                yield f"{name} is missing pose measurements during the procedural rise at tick {rise['tick']}."
            elif rise["end_ratio"] <= rise["start_ratio"]:
                yield f"{name} played a get-up without raising its pelvis. Inspect the recovery pose."
        if actor["grounded_without_fit"]:
            yield f"{name} lacks a sole fit on {actor['grounded_without_fit']} grounded frames. Check the rig and skin."
        elif actor["longest_grounded_without_contact"] >= 30:
            yield (f"{name} spent {actor['longest_grounded_without_contact']} consecutive grounded ticks "
                   "without a sustained plant. Check gait timing and leg reach.")
        for side, foot in actor["feet"].items():
            label = f"{actor['name'] or actor_id} {side}"
            if foot["planted_frames"] and not foot["measured_steps"]:
                yield f"{label} has no continuous plant samples on a known support. Foot drift is unverified."
            for key, limit in (("drift", .02), ("penetration", .01)):
                value = foot[f"peak_{key}_m"]
                if value is not None and value > limit:
                    tick = foot[f"peak_{key}_tick"]
                    yield f"{label} sole {key} reached {value:.3f} m on tick {tick}. Inspect contacts."


def inspect_gameplay_render(directory: Path) -> dict:
    """Recheck the saved render bundle without invoking a model or opening a window."""
    directory = Path(directory)
    receipt = json.loads((directory / "capture.json").read_text(encoding="utf-8"))
    frames, step = receipt["frames"], receipt["cadence"]
    if frames < 1 or step < 1:
        raise ValueError("Expected positive replay length and capture interval")
    ticks = sorted(set(range(step, frames + 1, step)) | {frames})
    expected = [f"frame_{tick:06d}.png" for tick in ticks]
    if receipt["images"] != expected or sorted(p.name for p in directory.glob("frame_*.png")) != expected:
        raise ValueError("Missing, stale or misnumbered gameplay renders")
    hashes = receipt.get("sha256", {})
    if not isinstance(hashes, dict) or set(hashes) != {*expected, "state.json.gz", "profile.jsonl.gz"}:
        raise ValueError("Incomplete or unexpected render evidence hashes")
    for filename, digest in hashes.items():
        if _digest(directory / filename) != digest:
            raise ValueError(f"Render evidence changed for {filename}")
    with gzip.open(directory / "state.json.gz", "rt", encoding="utf-8") as stream:
        state = json.load(stream)
    names = {entity["id"]: entity["name"] for entity in state["entities"]}
    if len(names) != len(state["entities"]):
        raise ValueError("Ambiguous replay entity identity")
    motion = _tracked_motion(state, frames, names)
    measure_all = receipt.get("mesh_contacts_requested") == "all"
    expected_measurements = frames if measure_all else len(ticks)
    timing, characters = _inspect_profiles(
        directory / "profile.jsonl.gz", frames, set(ticks), names, measure_all=measure_all, renderer=receipt.get("renderer"),
    )
    warnings, samples = list(_contact_warnings(characters)), []
    fx = timing.get("effects")
    if fx and (fx["dropped"] or fx["rejected"] or fx["render_overflow"]):
        warnings.append(f"Effect budget exceeded. {fx['rejected']} triggers rejected, "
                        f"{fx['dropped']} particles dropped and {fx['render_overflow']} draw entries omitted.")
    if receipt.get("mesh_contacts_requested"):
        if (timing["mesh_contact_ms"] or {}).get("count") != expected_measurements:
            raise ValueError("Missing skinned mesh inspection on one or more captured frames")
        if not characters["actors"]:
            warnings.append("No animated actors were recorded. Skinned mesh contact is unverified.")
        for actor_id, actor in characters["actors"].items():
            name = actor["name"] or actor_id
            mesh = actor["mesh_contact"] or {}
            if mesh.get("supported_captures", 0) < expected_measurements:
                warnings.append(f"{name} lacks a submitted skin or support on some captures. Check visibility and colliders.")
            if mesh.get("highest_clearance_m") is not None and mesh["highest_clearance_m"] > .75:
                warnings.append(f"{name} cleared the surface by {mesh['highest_clearance_m']:.4g} m on "
                                f"tick {mesh['highest_tick']}. Check for a jump, fall or skin offset.")
            gap = mesh.get("worst_support_gap")
            if gap:
                warnings.append(f"{name} had no mesh contact during {gap['during']} on tick {gap['tick']} "
                                f"(gap {gap['clearance_m']:.4g} m). Check pose and ground alignment.")
            if mesh.get("penetrating_captures"):
                worst = mesh["worst"]
                warnings.append(f"{name} penetrated a support on {mesh['penetrating_captures']} captures. "
                                f"Deepest {worst['penetration_m']:.4g} m at {worst['joint']} on tick {worst['tick']}.")
            elif mesh.get("supported_captures") and not mesh["contact_captures"]:
                warnings.append(f"{name} had no mesh contact on the sampled frames. Check clearance or airborne motion.")
    for name, track in motion.items():
        if track["max_step_m"] > max(.75, 4 * track["steps_m"]["p95"]):
            warnings.append(f"{name} moved {track['max_step_m']:.2f} m on tick {track['peak_frame']}. Check for a cut or teleport.")
    previous = None
    for tick, filename in zip(ticks, expected):
        path = directory / filename
        metrics = _image_metrics(path)
        with Image.open(path) as image:
            # Measure inside the HUD margins so text animation alone cannot
            # disguise a stalled scene or an opaque object covering the lens.
            center = image.convert("RGB").resize((160, 90)).crop((32, 18, 128, 72))
        contrast = ImageStat.Stat(center.convert("L")).stddev[0]
        delta = None if previous is None else statistics.mean(
            ImageStat.Stat(ImageChops.difference(center, previous)).mean)
        previous = center
        samples.append({"frame": tick, "file": filename, "sha256": hashes[filename],
                        "center_delta": delta,
                        "center_contrast": contrast, **metrics})
        if contrast < 3 or metrics["luminance_entropy"] < .5:
            warnings.append(f"Low visible detail on tick {tick}. Inspect lighting and lens obstruction.")
    if len(samples) > 1 and any(t["path_m"] > .5 for t in motion.values()) and all(
            s["center_delta"] < .1 for s in samples[1:]):
        warnings.append("Tracked movement with a stationary picture. Inspect the active camera.")
    return {"frames": frames, "images": samples, "motion": motion, "timing": timing,
            "mesh_contacts_requested": receipt.get("mesh_contacts_requested", False),
            "character_motion": characters, "review": warnings}


def compare_gameplay_renders(baseline: Path, candidate: Path) -> dict:
    """Measure matched gameplay frames. Changed pixels alone cannot establish artistic intent."""
    reports = [inspect_gameplay_render(directory) for directory in (baseline, candidate)]
    first, second = [json.loads((folder / "capture.json").read_text(encoding="utf-8"))
                     for folder in (baseline, candidate)]
    for key in ("player", "input", "frames", "images", "cadence"):
        if first[key] != second[key]:
            raise ValueError(f"Gameplay comparison requires matching {key}")
    changes = []
    for name in first["images"]:
        with Image.open(baseline / name) as left, Image.open(candidate / name) as right:
            if left.size != right.size:
                raise ValueError("Cannot compare different gameplay resolutions")
            delta = ImageChops.difference(left.convert("RGB"), right.convert("RGB"))
            r, g, b = delta.split()
            magnitude = ImageChops.lighter(ImageChops.lighter(r, g), b)
            histogram = magnitude.histogram()
            changes.append({"image": name, "bounds": magnitude.getbbox(),
                            "changed_pixels": sum(histogram[1:]), "pixels_over_8": sum(histogram[9:]),
                            "maximum_delta": magnitude.getextrema()[1]})
    return {"frames": changes, "changed_frames": sum(bool(row["changed_pixels"]) for row in changes),
            "timing": [report["timing"] for report in reports]}


def save_render_review(destination, log, state, events, cadence, player, manifest, inputs, *, mesh_contacts=False,
                       renderer=None):
    """Publish only a complete set from the current isolated run."""
    if state["replay"]["event_counts"][-1] != len(events):
        raise ValueError("Rendered replay and event history disagree")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # A private Windows temp directory leaves its owner-only ACL on a renamed
    # child. Stage directly under the requested parent to inherit project access.
    folder = destination.parent / f".{uuid.uuid4().hex}.partial"
    folder.mkdir()
    try:
        with log.open(encoding="utf-8") as source, gzip.open(
                folder / "profile.jsonl.gz", "wt", encoding="utf-8", compresslevel=3) as output:
            for line in source:
                if line.startswith("{"):
                    output.write(line)
        with gzip.open(folder / "state.json.gz", "wt", encoding="utf-8") as output:
            json.dump(state, output)
        images = []
        for bmp in sorted(log.parent.glob("frame_*.bmp")):
            filename = bmp.stem + ".png"
            with Image.open(bmp) as image:
                image.save(folder / filename, compress_level=3)
            images.append(filename)
        receipt = {"manifest": _digest(manifest), "player": _digest(player), "input": _digest(inputs),
                   "frames": state["frame"], "cadence": cadence, "images": images,
                   "sha256": {f.name: _digest(f) for f in folder.iterdir()}}
        if renderer is not None:
            receipt["renderer"] = player_renderer(renderer)
        if mesh_contacts:
            receipt["mesh_contacts_requested"] = mesh_contacts
        (folder / "capture.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        report = inspect_gameplay_render(folder)
        (folder / "review.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        folder.rename(destination)
    except BaseException:
        shutil.rmtree(folder)
        raise
    return report
