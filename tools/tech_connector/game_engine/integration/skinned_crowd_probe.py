"""Stress actual DCC skin draws on Windows without modifying the source package.

The package probe measures repeated-instance GPU draws. For independently
clocked characters use add_animated_crowd and review_animated_crowd around
a native gameplay replay. For actual movement, use add_navigating_characters
on the source world, compile it and check routes with review_navigating_crowd.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess

from tech_connector.game_engine.integration.third_person_acceptance_service import (
    compare_bmp_baseline, host_hardware_receipt, steady_profile,
)


def author_crowd_manifest(source: Path, destination: Path | None, count: int,
                          *, crowd_shadows: bool = True,
                          shadow_casters: int | None = None,
                          unique_rigs: int = 0,
                          source_actor: str = "Player") -> str:
    if count < 1 or count > 512:
        raise ValueError("Skinned crowd count must be between 1 and 512")
    if shadow_casters is None:
        shadow_casters = count if crowd_shadows else 0
    if not 0 <= shadow_casters <= count:
        raise ValueError("Skinned shadow caster count must be between 0 and crowd count")
    if not 0 <= unique_rigs <= count:
        raise ValueError("Unique rig count must be between 0 and crowd count")
    lines = source.read_text(encoding="utf-8").splitlines()
    if not source_actor or any(ord(character) < 32 for character in source_actor):
        raise ValueError("Crowd source actor must be a single manifest identifier")
    player_render = next((row for row in lines if row.startswith(f"RENDER\t{source_actor}\t") and
                          "native_fbx::" in row), None)
    player_transform = next((row for row in lines if row.startswith(f"TRANSFORM\t{source_actor}\t")), None)
    scene_ids = [index for index, row in enumerate(lines) if row.startswith("SCENEID\t")]
    if player_render is None or player_transform is None or len(scene_ids) != 1:
        raise ValueError(f"Crowd probe requires a scene-bound DCC-skinned {source_actor}")
    original_scene = lines[scene_ids[0]].split("\t", 1)[1]
    scene_id = hashlib.sha256(
        f"{original_scene}:skinned-crowd:{source_actor}:{count}:shadow-casters={shadow_casters}:rigs={unique_rigs}".encode()
    ).hexdigest()[:24]
    lines[scene_ids[0]] = f"SCENEID\t{scene_id}"
    render_parts = player_render.split("\t")
    transform_parts = player_transform.split("\t")
    if unique_rigs:
        binding_id = render_parts[15]
        binding = next((row.split("\t") for row in lines
                        if row.startswith(f"SKIN\t{binding_id}\t")), None)
        if binding is None or len(binding) < 8:
            raise ValueError("Unique rig probe requires a packaged skin binding")
        joint_count = int(binding[7])
        if len(binding) != 8 + joint_count + 5:
            raise ValueError("Unique rig probe requires a complete skin binding")
        skeleton_id = binding[3]
        skeleton = next((row.split("\t") for row in lines
                         if row.startswith(f"SKELETON\t{skeleton_id}\t")), None)
        joints = [row.split("\t") for row in lines
                  if row.startswith(f"JOINT\t{skeleton_id}\t")]
        if (skeleton is None or len(joints) != int(skeleton[2]) or
                not {binding[index] for index in range(8, 8 + joint_count)}.issubset(
                    {joint[2] for joint in joints})):
            raise ValueError("Unique rig probe requires the complete source skeleton")
        for rig_index in range(unique_rigs):
            new_skeleton_id = f"CrowdSkeleton_{rig_index:03d}"
            new_binding_id = f"CrowdSkin_{rig_index:03d}"
            new_skeleton = skeleton.copy()
            new_skeleton[1] = new_skeleton_id
            lines.append("\t".join(new_skeleton))
            for joint in joints:
                clone = joint.copy()
                clone[1] = new_skeleton_id
                clone[2] = f"{new_skeleton_id}::{joint[2]}"
                clone[3] = f"{new_skeleton_id}::{joint[3]}" if joint[3] else ""
                lines.append("\t".join(clone))
            new_binding = binding.copy()
            new_binding[1] = new_binding_id
            new_binding[3] = new_skeleton_id
            for joint_index in range(8, 8 + joint_count):
                new_binding[joint_index] = f"{new_skeleton_id}::{binding[joint_index]}"
            lines.append("\t".join(new_binding))
    columns = math.ceil(math.sqrt(count))
    for index in range(count):
        actor = f"CrowdRig_{index:03d}"
        transform = transform_parts.copy()
        transform[1] = actor
        transform[2] = f"{(index % columns - (columns - 1) / 2) * 1.6:.4f}"
        transform[3] = "1.25"
        transform[4] = f"{3.0 + (index // columns) * 1.6:.4f}"
        render = render_parts.copy()
        render[1] = actor
        render[9] = "1" if index < shadow_casters else "0"
        if unique_rigs:
            render[15] = f"CrowdSkin_{index % unique_rigs:03d}"
        lines.extend((f"ENTITY\t{actor}", "\t".join(transform), "\t".join(render)))
    manifest = "\n".join(lines) + "\n"
    if destination is not None:
        destination.write_text(manifest, encoding="utf-8")
    return manifest


def add_animated_crowd(source: Path, destination: Path, count: int, *,
                       clip: str, source_actor: str = "Player", spacing: float = 1.8) -> list[str]:
    """Add independently clocked actors to a disposable native gameplay manifest.

    Keep the source player's gameplay graph and each attached skinned section.
    The additional characters animate in place. They do not inherit the player's
    input, collision bodies or gameplay tags. Share all geometry and clip data.
    """
    if source.resolve() == destination.resolve() or destination.parent.resolve() != source.parent.resolve():
        raise ValueError("Use a separate manifest beside the source to preserve relative asset paths")
    if type(count) is not int or not 1 <= count <= 512 or not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("Supply a positive spacing and 1 to 512 additional actors")
    if any(not name or any(ord(c) < 32 for c in name) for name in (clip, source_actor)):
        raise ValueError("Expected a clip and source actor identifier")
    rows = [line.split("\t") for line in source.read_text(encoding="utf-8").splitlines()]
    entities = {r[1] for r in rows if r[0] == "ENTITY"}
    records = {(r[0], r[1]): r for r in rows if len(r) > 1}
    scene = [r for r in rows if r[0] == "SCENEID"]
    rig = records.get(("ANIMATION", clip), [])
    transform = records.get(("TRANSFORM", source_actor), [])
    if len(scene) != 1 or len(scene[0]) < 2 or len(rig) < 4 or len(transform) < 11 or source_actor not in entities:
        raise ValueError("Expected an actor and a real clip in a scene-bound manifest")
    # Include only parts that follow the same skeleton. Exclude unrelated props.
    parts = [source_actor]
    for part in parts:
        for row in rows:
            if row[0] != "ATTACH" or len(row) < 3 or row[2] != part:
                continue
            render = records.get(("RENDER", row[1]), [])
            if len(render) > 15 and records.get(("SKIN", render[15]), [])[3:4] == [rig[3]]:
                if row[1] in parts:
                    raise ValueError("Repeated or cyclic character attachment")
                parts.append(row[1])
    for part in parts:
        render = records.get(("RENDER", part), [])
        if (part not in entities or len(records.get(("TRANSFORM", part), [])) < 11 or
                len(render) <= 15 or records.get(("SKIN", render[15]), [])[3:4] != [rig[3]]):
            raise ValueError(f"Clip and rendered skin disagree for {part}")
    width = math.ceil(math.sqrt(count))
    names = []
    for index in range(count):
        actor = f"CrowdRig_{index:03d}"
        copies = {part: (actor if i == 0 else f"{actor}__Part{i}") for i, part in enumerate(parts)}
        if not entities.isdisjoint(copies.values()):
            raise ValueError("Crowd actor already exists")
        names.append(actor)
        offset_x = (index % width - (min(width, count - index // width * width) - 1) / 2) * spacing
        offset_z = spacing * (1 + index // width)
        for part, name in copies.items():
            position = records["TRANSFORM", part].copy()
            position[1] = name
            position[2] = str(float(position[2]) + offset_x)
            position[4] = str(float(position[4]) + offset_z)
            render = records["RENDER", part].copy()
            render[1] = name
            if len(render) > 35:
                render[35] = "0"  # Only the actual player owns the first-person camera.
            rows.extend((["ENTITY", name], position, render))
            if part != source_actor:
                link = records["ATTACH", part]
                rows.append(["ATTACH", name, copies[link[2]], *link[3:]])
        speed = _crowd_rate(index, count)
        rows.append(["GRAPH", "begin", actor + "_start", "animation.play", "crowd", "0", clip, "restart", actor])
        rows.append(["GRAPH", "begin", actor + "_rate", "animation.set_speed", "crowd", "0", str(speed), actor])
    identity = json.dumps([scene[0][1], source_actor, clip, count, spacing], separators=(",", ":"))
    scene[0][1] = hashlib.sha256(identity.encode()).hexdigest()[:24]
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write("\t".join(row) + "\n")
    return names


def review_animated_crowd(review: dict, actors: list[str], clip: str) -> dict:
    """Check each requested clock against the replay. Camera visibility is separate."""
    motion = review["character_motion"]
    frames = review["frames"]
    issues = []
    if not actors or len(set(actors)) != len(actors) or frames < 2 or not review.get("images"):
        raise ValueError("Expected distinct actor names, recorded frames and render captures")
    by_name = {actor["name"]: actor for actor in motion["actors"].values()}
    if motion.get("pose_checked_frames") != frames or motion.get("pose_conflict_frames") != 0:
        issues.append("Could not establish exclusive ownership of each character pose.")
    poses = set()
    for index, name in enumerate(actors):
        actor = by_name.get(name)
        if not actor or actor["frames"] != frames or actor["clips"] != {clip: frames}:
            issues.append(f"{name} did not play {clip} for the entire recording.")
            continue
        pose = actor.get("poses") or {}
        if len(pose) != 1 or sum(pose.values()) != frames or not poses.isdisjoint(pose):
            issues.append(f"{name} has missing, changing or shared pose data.")
        poses.update(pose)
        rate = _crowd_rate(index, len(actors))
        if not actor["advancing_frames"] or not math.isclose(
                actor["playback_speed"]["median"], rate, abs_tol=1e-6):
            issues.append(f"{name} did not advance at the requested playback rate.")
    if len(actors) > 1 and not motion["same_clip_distinct_speed_frames"]:
        issues.append("No concurrent playback of the same clip with different speeds.")
    return {"actors_requested": len(actors), "unique_poses": len(poses),
            "independent_playback": not issues, "issues": issues}


def review_navigating_crowd(review: dict, intents: list[dict], *, walk_clip: str,
                            idle_clip: str = "", follow_terrain: bool = False, agent_height: float = 1.8,
                            goal_platform: str = "", minimum_carry_m: float = 0.0,
                            minimum_shuttle_rides: int = 0) -> dict:
    """Check authored world goals, including deck-local movement and optional minimum transport."""
    names = [str(row.get("character_id") or row.get("id") or "").strip() for row in intents]
    frames = review["frames"]
    if (not names or not all(names) or len(set(names)) != len(names)
            or not walk_clip or frames < 2 or not review.get("images")):
        raise ValueError("Expected distinct walkers, a walk clip, recorded frames and render captures")
    motion = review["character_motion"]
    actors = {actor["name"]: actor for actor in motion["actors"].values()}
    separation = motion.get("crowd_separation") or {}
    issues = []
    reached = 0
    if motion["pose_conflict_frames"] or (len(names) > 1 and motion["pose_checked_frames"] != frames):
        issues.append("The characters did not have independent poses for the entire replay.")
    if separation.get("overlap_frames", 0) or (len(names) > 1 and separation.get("frames") != frames):
        issues.append("The replay did not establish continuous separation between walkers.")
    for name, route in zip(names, intents):
        actor = actors.get(name) or {}
        nav = actor.get("navigation") or {}
        if nav.get("frames") != frames or actor.get("frames") != frames or not nav.get("final_xz"):
            issues.append(f"{name} is missing continuous route or position data.")
            continue
        goal = [float(route["goal"][i]) for i in (0, 2)]
        start = [float(route["position"][i]) for i in (0, 2)]
        target_y = float(route["goal"][1])
        platform = route.get("goal_platform", goal_platform)
        minimum_carry = float(route.get("minimum_carry_m", minimum_carry_m))
        rides = route.get("minimum_shuttle_rides", minimum_shuttle_rides)
        if type(rides) is not int or rides < 0:
            raise ValueError("Expected a non-negative number of distinct shuttle rides.")
        if not math.isfinite(minimum_carry) or minimum_carry < 0 or (minimum_carry and not platform and not rides):
            raise ValueError("Specify a goal platform to verify a non-negative minimum carry distance.")
        radius = float(route.get("radius", .5))
        stop = float(route.get("stop_distance", min(.08, radius * .25)))
        if sum((actor.get("poses") or {}).values()) != frames:
            issues.append(f"{name} is missing pose data.")
        if review.get("mesh_contacts_requested"):
            mesh = actor.get("mesh_contact") or {}
            expected = frames if review["mesh_contacts_requested"] == "all" else len(review["images"])
            if mesh.get("supported_captures") != expected or not mesh.get("contact_captures"):
                issues.append(f"{name} lacks captured mesh contact evidence.")
            if mesh.get("penetrating_captures"):
                issues.append(f"{name} penetrated a support during the walk.")
            if mesh.get("unsupported_captures"):
                issues.append(f"{name} lost mesh contact during an expected plant.")
        for side, foot in (actor.get("feet") or {}).items():
            if (foot.get("peak_drift_m") or 0.) > .02:
                issues.append(f"{name} slid on its {side} support during a plant.")
            if (foot.get("peak_penetration_m") or 0.) > .01:
                issues.append(f"{name}'s {side} foot penetrated the support.")
        if nav["failed_frames"]:
            issues.append(f"{name} reported a route failure.")
        terrain = route.get("follow_terrain", follow_terrain or bool(nav.get("terrain_frames")))
        height_error = 0.0
        if terrain:
            if (nav.get("terrain_frames") != frames or nav.get("missing_support_frames")
                    or nav.get("max_ground_error_m", math.inf) > 1e-4):
                issues.append(f"{name} is missing continuous support along the route.")
            requested_height = float(route.get("agent_height", agent_height))
            if (nav.get("agent_height") is not None or requested_height != 1.8) and (
                    nav.get("agent_height") is None or nav.get("support_frames") != frames
                    or not math.isclose(nav["agent_height"], requested_height, abs_tol=1e-5)):
                issues.append(f"{name} did not establish the requested clearance and support.")
        needs_walk = math.dist(start, goal) > stop or (terrain and abs(float(route["position"][1]) - target_y) > stop)
        deck = nav.get("platform") or {}
        if platform or deck:
            if (not terrain or not platform or deck.get("name") != platform or deck.get("frames") != frames
                    or not deck.get("riding_frames") or deck.get("wrong_support_frames") != 0
                    or deck.get("max_transform_error_m", math.inf) > 1e-4
                    or not deck.get("initial_goal") or math.dist(deck["initial_goal"], [goal[0], target_y, goal[1]]) > 1e-4):
                issues.append(f"{name} did not establish its original target and support on {platform or 'the deck'}.")
                continue
            if review.get("mesh_contacts_requested") and not deck.get("arrival_contact_captures"):
                issues.append(f"{name} has no measured skin contact on {platform} after arrival.")
            if deck["max_arrival_drift_m"] > .02:
                issues.append(f"{name} drifted on {platform} after arriving.")
            if deck["measured_carry_m"] + 1e-5 < minimum_carry:
                issues.append(f"{name} did not ride {platform} for the requested distance.")
            goal, target_y = nav["goal_xz"], nav["goal_y"]
        if rides or nav.get("shuttle_travel_m"):
            distances = list((nav.get("shuttle_travel_m") or {}).values())
            if (not terrain or sum(value > 1e-5 for value in distances) < rides
                    or sum(distances) + 1e-5 < minimum_carry or nav.get("max_carriage_error_m", math.inf) > 1e-4):
                issues.append(f"{name} did not establish the requested movement with the shuttles.")
        if terrain and nav.get("terrain_goal_frames"):
            if (nav["terrain_goal_frames"] != frames or nav.get("authored_goal_y") is None
                    or abs(nav["authored_goal_y"] - target_y) > 1e-5):
                issues.append(f"{name} did not keep the original goal on the deforming surface.")
            target_y = nav["goal_y"]
        if terrain:
            height_error = abs(nav["final_y"] - target_y) if nav.get("final_y") is not None else math.inf
        distance = math.hypot(math.dist(nav["final_xz"], goal), height_error)
        if not nav["final_arrived"] or not distance <= stop + 1e-5:
            issues.append(f"{name} did not reach the requested destination.")
        else:
            reached += 1
        if needs_walk and (
                not nav.get("relative_travel_xz", nav["travel_xz"]) or not nav["moving_clips"].get(walk_clip)):
            issues.append(f"{name} did not walk along the route with {walk_clip}.")
        if idle_clip and actor.get("final_clip") != idle_clip:
            issues.append(f"{name} did not play {idle_clip} after arriving. Record a longer replay.")
    return {"actors_requested": len(names), "reached": reached, "verified": not issues, "issues": issues}


def _crowd_rate(index: int, count: int) -> float:
    return 0.7 + 0.6 * (index + 1) / (count + 1)


def author_unicode_mesh_source(scene: Path) -> dict[str, str]:
    """Relocate the rendered Player OBJ within a copied package for a path probe."""
    lines = scene.read_text(encoding="utf-8").splitlines()
    render = next((row.split("\t") for row in lines if row.startswith("RENDER\tPlayer\t")), None)
    if render is None:
        raise ValueError("Unicode mesh probe requires a Player render record")
    asset_index = next((index for index, row in enumerate(lines)
                        if row.startswith(f"ASSET\t{render[2]}\tmesh\t")), None)
    if asset_index is None:
        raise ValueError("Unicode mesh probe requires a packaged Player mesh")
    asset = lines[asset_index].split("\t")
    original = (scene.parent / asset[3]).resolve()
    if scene.parent.resolve() not in original.parents or not original.is_file():
        raise ValueError("Unicode mesh probe requires a package-local mesh file")
    relocated = original.with_name("mesh-保存" + original.suffix)
    if relocated.exists():
        raise FileExistsError(relocated)
    shutil.copy2(original, relocated)
    asset[3] = relocated.relative_to(scene.parent).as_posix()
    lines[asset_index] = "\t".join(asset)
    scene.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"source": asset[3], "sha256": hashlib.sha256(relocated.read_bytes()).hexdigest()}


def crowd_draw_coverage(steady: dict, count: int, shadow_casters: int,
                        *, unsynced: bool = False, unique_rigs: int = 0,
                        cpu_skinning: bool = False,
                        base_skin_sets: int = 1) -> bool:
    return (steady["skinned_draws_min"] >= count + shadow_casters + 1 and
            ((steady["gpu_skinned_draws_min"] == 0 and
              steady["cpu_skinned_draws_min"] >= count + shadow_casters + 1)
             if cpu_skinning else
             (steady["gpu_skinned_draws_min"] >= count + shadow_casters + 1 and
              steady["cpu_skinned_draws_max"] == 0)) and
            (cpu_skinning or unique_rigs == 0 or
             (steady["gpu_skin_stream_sets_max"] == base_skin_sets and
              steady["gpu_skin_palette_sets_min"] >= unique_rigs + base_skin_sets)) and
            (unique_rigs == 0 or
             # Decoded inverse-bind sidecars persist across frames. A cold
             # sample may still contain the initial reads, while every warm
             # sample must cover every palette through cache hits. This keeps
             # the qualification valid without requiring per-frame disk I/O.
             (steady["inverse_bind_reads_max"] <= unique_rigs + base_skin_sets and
              steady["inverse_bind_cache_hits_min"] >= unique_rigs + base_skin_sets)) and
            steady["submitted_geometry_draws_min"] >= count + 1 and
            steady["submitted_shadow_draws_min"] >= shadow_casters and
            steady["graphics_adapter"]["status"] == "passed" and
            steady["vsync_mode"] == ("unsynced" if unsynced else "vsynced"))


def crowd_visual_coverage(screenshot: Path, *, static_dcc_scene: bool = False) -> dict:
    """Require the fixture's lit floor in the lower half, not just draw calls/HUD.

    A malformed skin palette can submit every draw while a giant blue mesh
    hides the whole scene. This is a coarse fixture-specific smoke check, not
    a substitute for image comparison or a human graphical review.
    """
    data = screenshot.read_bytes()
    if len(data) < 54 or data[:2] != b"BM":
        raise ValueError("Crowd visual check requires a 24-bit BMP screenshot")
    offset = struct.unpack_from("<I", data, 10)[0]
    width, height = struct.unpack_from("<ii", data, 18)
    depth = struct.unpack_from("<H", data, 28)[0]
    compression = struct.unpack_from("<I", data, 30)[0]
    if width < 400 or height < 200 or depth != 24 or compression != 0 or offset < 54:
        raise ValueError("Crowd screenshot has unsupported dimensions or pixel format")
    row_bytes = (width * 3 + 3) & ~3
    if len(data) < offset + row_bytes * height:
        raise ValueError("Crowd screenshot is truncated")
    floor = actor = sampled = actor_region_samples = 0
    for y in range(height // 2, height, 4):
        row = offset + (height - 1 - y) * row_bytes
        for x in range(0, width, 4):
            blue, green, red = data[row + x * 3:row + x * 3 + 3]
            if static_dcc_scene:
                floor += (80 <= red <= 175 and 95 <= green <= 185 and
                          105 <= blue <= 195 and abs(red - green) <= 30)
            else:
                floor += red > 180 and green > 180 and blue > 180
            sampled += 1
            if width * 0.30 <= x < width * 0.70 and y < height * 0.95:
                actor_region_samples += 1
                if static_dcc_scene:
                    actor += red > 185 and 140 < green < 235 and blue < 160
                else:
                    actor += (red < 100 and green < 160 and blue > 140 and
                              blue > red + 60 and green > red + 30)
    fraction = floor / sampled
    actor_fraction = actor / actor_region_samples
    return {"passed": fraction >= 0.10 and actor_fraction >= 0.0015,
            "lit_floor_fraction": fraction, "blue_actor_fraction": actor_fraction,
            "minimum_lit_floor_fraction": 0.10,
            "minimum_blue_actor_fraction": 0.0015, "sampled_pixels": sampled,
            "palette": "static_dcc_gray_yellow" if static_dcc_scene else "starter_bright_blue"}


def classify_probe(*, draw_coverage: bool, visual_coverage: bool, budget_pass: bool,
                   shadow_casters: int, count: int, unsynced: bool,
                   unique_rigs: int = 0, cpu_skinning: bool = False,
                   unicode_mesh_source: bool = False,
                   source_actor: str = "Player") -> str:
    if not draw_coverage or not visual_coverage:
        return "blocked"
    if not unsynced and not budget_pass:
        return "performance_failed"
    if (unsynced or shadow_casters != count or unique_rigs or cpu_skinning or
            unicode_mesh_source or source_actor != "Player"):
        return "diagnostic_only"
    return "passed" if budget_pass else "performance_failed"


def run_probe(package: Path, player: Path, output: Path, *, count: int, frames: int,
              crowd_shadows: bool = True, shadow_casters: int | None = None,
              unsynced: bool = False, unique_rigs: int = 0,
              cpu_skinning: bool = False, unicode_mesh_source: bool = False,
              visual_reference: Path | None = None,
              source_actor: str = "Player") -> dict:
    package, player, output = package.resolve(), player.resolve(), output.resolve()
    if visual_reference is not None:
        visual_reference = visual_reference.resolve()
        if not visual_reference.is_file():
            raise FileNotFoundError(f"Crowd visual reference does not exist: {visual_reference}")
    if output.exists():
        raise FileExistsError(f"Probe output already exists: {output}")
    if package in output.parents:
        raise ValueError("Probe output must be outside the source package")
    if not (package / "Content" / "main.tcruntime").is_file() or not player.is_file():
        raise FileNotFoundError("A built motion-demo package and native Player are required")
    source_scene = package / "Content" / "main.tcruntime"
    base_skin_sets = len({parts[15] for row in source_scene.read_text(encoding="utf-8").splitlines()
                          if row.startswith("RENDER\t") and len(parts := row.split("\t")) > 15
                          and parts[15]})
    if shadow_casters is None:
        shadow_casters = count if crowd_shadows else 0
    authored_manifest = author_crowd_manifest(
        source_scene, None, count, shadow_casters=shadow_casters,
        unique_rigs=unique_rigs, source_actor=source_actor)
    shutil.copytree(package, output)
    scene = output / "Content" / "main.tcruntime"
    scene.write_text(authored_manifest, encoding="utf-8")
    unicode_mesh = author_unicode_mesh_source(scene) if unicode_mesh_source else None
    profile = output / "Content" / "skinned-crowd-profile.jsonl"
    screenshot = output / "Content" / "skinned-crowd.bmp"
    command = [str(player), "--scene", str(scene), "--renderer", "d3d11", "--require-renderer",
               "--frames", str(frames), "--log", str(profile), "--screenshot", str(screenshot),
               "--screenshot-frame", "60", "--save-dir", str(output / "ProbeSaves")]
    if unsynced:
        command.append("--benchmark-unsynced")
    if cpu_skinning:
        command.append("--cpu-skinning-diagnostic")
    completed = subprocess.run(
        command,
        cwd=output, capture_output=True, text=True, timeout=max(120, frames // 10), check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0 or not profile.is_file() or not screenshot.is_file():
        raise RuntimeError("Skinned crowd Player run failed: " +
                           (completed.stderr or completed.stdout)[-1200:])
    steady = steady_profile(profile, warmup_frames=min(60, frames // 4))
    draw_coverage = crowd_draw_coverage(steady, count, shadow_casters,
                                        unsynced=unsynced, unique_rigs=unique_rigs,
                                        cpu_skinning=cpu_skinning,
                                        base_skin_sets=base_skin_sets)
    visual_coverage = crowd_visual_coverage(
        screenshot, static_dcc_scene=source_actor != "Player")
    visual_parity = (compare_bmp_baseline(visual_reference, screenshot)
                     if visual_reference is not None else None)
    frame_p95 = steady["metrics_ms"]["frame_interval_ms"]["p95"]
    gpu_p95 = steady["metrics_ms"]["gpu_sample_ms"]["p95"]
    budget_pass = frame_p95 <= 17.167 and gpu_p95 <= 17.167
    result = {
        "schema": "tech_connector.skinned_crowd_probe.v1",
        "status": classify_probe(draw_coverage=draw_coverage,
                                 visual_coverage=(visual_coverage["passed"] and
                                                  (visual_parity is None or visual_parity["passed"])),
                                 budget_pass=budget_pass,
                                 shadow_casters=shadow_casters, count=count,
                                 unsynced=unsynced, unique_rigs=unique_rigs,
                                 cpu_skinning=cpu_skinning,
                                 unicode_mesh_source=unicode_mesh_source,
                                 source_actor=source_actor),
        "scope": "single-PC repeated DCC skin instances; not release qualification",
        "release_gate_status": "not_proven",
        "actors_added": count, "crowd_shadows": shadow_casters == count,
        "shadow_casters": shadow_casters, "frames": frames,
        "independent_static_rigs": unique_rigs,
        "source_actor": source_actor,
        "base_skin_sets": base_skin_sets,
        "unsynced_diagnostic": unsynced,
        "cpu_skinning_diagnostic": cpu_skinning,
        "unicode_mesh_source": unicode_mesh,
        "scene_id": scene_id_from_manifest(scene),
        "draw_coverage": draw_coverage,
        "visual_coverage": visual_coverage,
        "visual_parity": visual_parity,
        "visual_reference_sha256": (hashlib.sha256(visual_reference.read_bytes()).hexdigest()
                                    if visual_reference is not None else None),
        "budget_ms": {"frame_interval_p95": 16.667, "gpu_sample_p95": 16.667,
                      "tolerance": 0.5},
        "performance_budget": "passed" if budget_pass else "failed",
        "host_hardware": host_hardware_receipt(steady["graphics_adapter"]),
        "player_sha256": hashlib.sha256(player.read_bytes()).hexdigest(),
        "scene_sha256": hashlib.sha256(scene.read_bytes()).hexdigest(),
        "profile_sha256": hashlib.sha256(profile.read_bytes()).hexdigest(),
        "screenshot_sha256": hashlib.sha256(screenshot.read_bytes()).hexdigest(),
        "profile": str(profile), "screenshot": str(screenshot), "steady": steady,
    }
    (output / "skinned_crowd_probe.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def scene_id_from_manifest(path: Path) -> str:
    return next(row.split("\t", 1)[1] for row in path.read_text(encoding="utf-8").splitlines()
                if row.startswith("SCENEID\t"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("player", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=64)
    parser.add_argument("--frames", type=int, default=600)
    parser.add_argument("--no-crowd-shadows", action="store_true",
                        help="Separate crowd shadow cost from geometry skinning cost.")
    parser.add_argument("--shadow-casters", type=int,
                        help="Diagnostic number of crowd rigs that cast shadows (first N).")
    parser.add_argument("--unsynced", action="store_true",
                        help="GPU-work diagnostic only; never qualifies frame pacing.")
    parser.add_argument("--unique-rigs", type=int, default=0,
                        help="Diagnostic independent skeleton/skin bindings; no independent animation.")
    parser.add_argument("--source-actor", default="Player",
                        help="Scene-bound DCC-skinned actor to instance; non-Player sources are diagnostic only.")
    parser.add_argument("--cpu-skinning", action="store_true",
                        help="Force CPU fallback for visual/draw correctness; diagnostic only.")
    parser.add_argument("--unicode-mesh-source", action="store_true",
                        help="Render the packaged Player mesh from a relocated Unicode filename; diagnostic only.")
    parser.add_argument("--visual-reference", type=Path,
                        help="Optional same-scene BMP baseline; image mismatch blocks the probe.")
    args = parser.parse_args()
    if args.no_crowd_shadows and args.shadow_casters is not None:
        parser.error("--no-crowd-shadows cannot be combined with --shadow-casters")
    result = run_probe(args.package, args.player, args.output, count=args.count,
                       frames=args.frames, crowd_shadows=not args.no_crowd_shadows,
                       shadow_casters=args.shadow_casters, unsynced=args.unsynced,
                       unique_rigs=args.unique_rigs, cpu_skinning=args.cpu_skinning,
                       unicode_mesh_source=args.unicode_mesh_source,
                       visual_reference=args.visual_reference,
                       source_actor=args.source_actor)
    print(json.dumps({"status": result["status"], "actors_added": result["actors_added"],
                      "report": str(args.output / "skinned_crowd_probe.json")}))
    return 0 if result["status"] in {"passed", "diagnostic_only"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
