"""Level Sequence helpers for AI Studio Unreal operations."""

from __future__ import annotations

import json


def _result(**payload):
    return json.dumps(payload, indent=2, default=str)


def _load_sequence(unreal, sequence_path):
    asset = unreal.EditorAssetLibrary.load_asset(sequence_path)
    if not asset:
        raise ValueError(f"Level Sequence not found: {sequence_path}")
    return asset


def get_tracks(sequence_path):
    import unreal

    sequence = _load_sequence(unreal, sequence_path)
    tracks = []
    try:
        for binding in sequence.get_bindings():
            for track in binding.get_tracks():
                tracks.append({
                    "binding": binding.get_display_name(),
                    "track_name": track.get_display_name(),
                    "track_class": track.get_class().get_name(),
                })
        for track in sequence.get_tracks():
            tracks.append({"binding": "", "track_name": track.get_display_name(), "track_class": track.get_class().get_name()})
    except Exception as exc:
        return _result(ok=False, error=str(exc), sequence_path=sequence_path)
    return _result(ok=True, sequence_path=sequence_path, tracks=tracks, count=len(tracks))


def _handoff_planning_findings(animation, transforms, overlaps):
    """Describe observable authority candidates, never infer the runtime result."""
    findings = []
    for index, row in enumerate(animation):
        if row.get("active") is False:
            continue
        swap = row.get("swap_root_bone") or ""
        root_to_actor = "SWAP_ROOT_BONE_ACTOR" in swap
        keyed = [
            edge["transform_section"] for edge in overlaps
            if edge["animation_section"] == index and edge.get("both_active") is not False
            and any(transforms[edge["transform_section"]].get("key_counts", {}).values())
        ]
        if root_to_actor and row.get("root_motion") is False:
            findings.append({"section":index,"kind":"root_extraction_disabled",
                "detail":"The clip is set to swap root motion to the actor but root motion is disabled on its asset."})
        if root_to_actor and keyed:
            findings.append({"section":index,"kind":"potential_competing_motion_authorities","transform_sections":keyed,
                "detail":"Actor root swap overlaps authored transform keys. Check their blend and channel mask before choosing a single authority."})
        if ("SWAP_ROOT_BONE_NONE" in swap or "SWAP_ROOT_BONE_COMPONENT" in swap) and not keyed:
            findings.append({"section":index,"kind":"actor_displacement_not_established",
                "detail":"This section does not establish capsule displacement. An animated mesh can move while the actor and collision capsule stay put."})
        if row.get("ends_before_sequence"):
            findings.append({"section":index,"kind":"section_ends_before_sequence",
                "detail":"Sample the last active clip frame and again after sequence completion. They are not the same boundary."})
    return findings


def inspect_character_handoff(sequence_path, binding_name):
    """Read authored animation and transform tracks before planning a gameplay handoff."""
    import unreal

    if not isinstance(binding_name, str) or not binding_name.strip():
        raise ValueError("Specify the character binding by exact name")
    if not isinstance(sequence_path, str) or not sequence_path.startswith("/Game/"):
        raise ValueError("Specify a project Level Sequence asset path under /Game")
    sequence = _load_sequence(unreal, sequence_path)
    if not isinstance(sequence, unreal.LevelSequence):
        raise TypeError("Expected a Level Sequence asset")
    candidates = [row for row in sequence.get_bindings() if str(row.get_display_name()) == binding_name]
    if len(candidates) != 1:
        raise ValueError(f"Expected one binding named {binding_name!r}; found {len(candidates)}")
    binding = candidates[0]
    sections = unreal.MovieSceneSectionExtensions
    playback_end = sequence.get_playback_end()

    def property_value(owner, name):
        try:
            return owner.get_editor_property(name)
        except (AttributeError, RuntimeError, TypeError):
            return None

    def section_range(section):
        return [
            sections.get_start_frame(section) if sections.has_start_frame(section) else None,
            sections.get_end_frame(section) if sections.has_end_frame(section) else None,
        ]

    def completion(section):
        getter = getattr(section, "get_completion_mode", None)
        value = getter() if callable(getter) else property_value(section, "completion_mode")
        return None if value is None else str(value)

    def components(owner, property_name, names):
        value = property_value(owner, property_name)
        numbers = {name: getattr(value, name, None) for name in names}
        return numbers if all(isinstance(number, (int, float)) for number in numbers.values()) else None

    animation, transforms = [], []
    for track_index, track in enumerate(binding.get_tracks()):
        if not isinstance(track, (unreal.MovieScene3DTransformTrack, unreal.MovieSceneSkeletalAnimationTrack)):
            continue
        for section in track.get_sections():
            start, end = section_range(section)
            record = dict(
                track_index=track_index, range=[start, end], completion_mode=completion(section),
                active=property_value(section, "is_active"),
                ends_before_sequence=end is not None and end < playback_end,
            )
            if isinstance(track, unreal.MovieSceneSkeletalAnimationTrack):
                params = property_value(section, "params")
                asset = property_value(params, "animation")
                swap = property_value(params, "swap_root_bone")
                record.update(animation=asset.get_path_name() if asset else None,
                              swap_root_bone=str(swap) if swap is not None else None,
                              root_motion=property_value(asset, "enable_root_motion") if asset else None,
                              force_root_lock=property_value(asset, "force_root_lock") if asset else None,
                              start_location_offset=components(section, "start_location_offset", ("x", "y", "z")),
                              start_rotation_offset=components(section, "start_rotation_offset", ("roll", "pitch", "yaw")),
                              matched_location_offset=components(section, "matched_location_offset", ("x", "y", "z")),
                              matched_rotation_offset=components(section, "matched_rotation_offset", ("roll", "pitch", "yaw")))
                animation.append(record)
            else:
                channels = sections.get_all_channels(section)
                record["key_counts"] = {str(channel.get_name()):len(channel.get_keys()) for channel in channels
                                        if callable(getattr(channel, "get_keys", None))}
                transforms.append(record)
    def overlaps(a,b):
        lo = max(x['range'][0] if x['range'][0] is not None else float('-inf') for x in (a,b))
        hi = min(x['range'][1] if x['range'][1] is not None else float('inf') for x in (a,b))
        return lo < hi

    # A range overlap is evidence to inspect, not proof that two systems
    # drive the actor. An inactive section cannot compete at runtime.
    overlaps_found = [
        {"animation_section": i, "transform_section": j,
         "both_active": False if False in (a["active"], b["active"])
         else True if a["active"] is True and b["active"] is True else None}
        for i, a in enumerate(animation) for j, b in enumerate(transforms) if overlaps(a, b)
    ]
    return _result(ok=True,read_only=True,sequence_path=sequence.get_path_name(),binding=binding_name,
                   playback_range=[sequence.get_playback_start(),playback_end],
                   animation_sections=animation,transform_sections=transforms,overlaps=overlaps_found,
                   planning_findings=_handoff_planning_findings(animation,transforms,overlaps_found),
                   limitations=[
                       "Authored tracks only. Playback overrides, instance origin, evaluated capsule motion and post-sequence gameplay state require a live test.",
                       "Authored completion mode is not proof of the actor's final transform. Observe the same bound actor, capsule and possessed Character at and after handoff.",
                   ])



def _handoff_fingerprint(value):
    import hashlib

    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _handoff_settings(edits):
    import math

    if not isinstance(edits, list) or not 1 <= len(edits) <= 24:
        raise ValueError("Specify 1–24 exact animation sections")
    ordered = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {
            "start", "end", "root", "completion", "start_offset"
        }:
            raise ValueError("Supply start, end, root, completion and start_offset for each section")
        a, b, offset = edit["start"], edit["end"], edit["start_offset"]
        if type(a) is not int or type(b) is not int or a >= b:
            raise ValueError("A section needs ordered integer display frames")
        if edit["root"] not in ("actor", "component", "none") or edit["completion"] not in ("keep", "restore"):
            raise ValueError("Unknown root destination or completion mode")
        if not isinstance(offset, list) or len(offset) != 3 or any(
                type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1_000_000 for x in offset):
            raise ValueError("Start offsets must be three finite bounded coordinates")
        ordered.append({**edit, "start_offset":[float(v) for v in offset]})
    ordered.sort(key=lambda row:(row["start"],row["end"]))
    if any(a["end"] > b["start"] for a, b in zip(ordered, ordered[1:])):
        raise ValueError("Requested sections overlap. Resolve motion authority before changing them.")
    return ordered


def _handoff_edits(sequence_path, binding_name, edits):
    """Resolve the authored section identities before a possible mutation."""
    import unreal

    edits = _handoff_settings(edits)
    before = json.loads(inspect_character_handoff(sequence_path, binding_name))
    rows = before["animation_sections"]
    candidates = []
    for edit in edits:
        target_range = [edit["start"],edit["end"]]
        matches = [i for i, row in enumerate(rows) if row["range"] == target_range]
        if len(matches) != 1:
            raise ValueError(f"Expected only one authored animation section at {target_range}; found {len(matches)}")
        i = matches[0]
        row = rows[i]
        if row["active"] is not True or not row["animation"]:
            raise ValueError("The exact section must be active and have an assigned clip")
        if edit["root"] == "actor" and row["root_motion"] is not True:
            raise ValueError("Enable and validate root motion on the clip first; the sequence edit does not change shared clips")
        if edit["root"] == "actor" and any(edge["animation_section"] == i and edge["both_active"] is not False
                                           for edge in before["overlaps"]):
            raise ValueError("A potentially active transform section overlaps actor root motion. Resolve it separately.")
        candidates.append((i, edit))
    sequence = _load_sequence(unreal, sequence_path)
    binding = next(row for row in sequence.get_bindings() if str(row.get_display_name()) == binding_name)
    section_objects = [section for track in binding.get_tracks() if isinstance(track, unreal.MovieSceneSkeletalAnimationTrack)
                       for section in track.get_sections()]
    if len(section_objects) != len(rows):
        raise RuntimeError("The active binding's sections changed while resolving the edit")
    return before, [(section_objects[i], edit) for i, edit in candidates], _handoff_fingerprint([before, edits])


def preview_character_handoff(sequence_path, binding_name, sections):
    """Bind proposed changes to exact active sections without starting playback."""
    report, _, fingerprint = _handoff_edits(sequence_path, binding_name, sections)
    return _result(ok=True, read_only=True, context_fingerprint=fingerprint, authored=report,
                   planned_sections=_handoff_settings(sections), runtime_verified=False)


def _verify_character_handoff(report, sections, unreal):
    roots = {"actor":unreal.SwapRootBone.SWAP_ROOT_BONE_ACTOR,
             "component":unreal.SwapRootBone.SWAP_ROOT_BONE_COMPONENT,
             "none":unreal.SwapRootBone.SWAP_ROOT_BONE_NONE}
    ends = {"keep":unreal.MovieSceneCompletionMode.KEEP_STATE, "restore":unreal.MovieSceneCompletionMode.RESTORE_STATE}
    for edit in sections:
        hits = [row for row in report["animation_sections"] if row["range"] == [edit["start"],edit["end"]]]
        if (len(hits) != 1 or hits[0]["swap_root_bone"] != str(roots[edit["root"]])
                or hits[0]["completion_mode"] != str(ends[edit["completion"]])
                or hits[0]["start_location_offset"] != dict(zip(("x", "y", "z"), edit["start_offset"]))):
            raise RuntimeError("Exact authored section did not match the requested handoff settings")


def apply_character_handoff(sequence_path, binding_name, sections, expected_context_fingerprint):
    """Set only the approved root and completion settings, without saving."""
    import unreal

    before, targets, fingerprint = _handoff_edits(sequence_path, binding_name, sections)
    if expected_context_fingerprint != fingerprint:
        raise ValueError("The handoff preview or authored section state changed; review it again")
    roots = {"actor":unreal.SwapRootBone.SWAP_ROOT_BONE_ACTOR,
             "component":unreal.SwapRootBone.SWAP_ROOT_BONE_COMPONENT,
             "none":unreal.SwapRootBone.SWAP_ROOT_BONE_NONE}
    ends = {"keep":unreal.MovieSceneCompletionMode.KEEP_STATE, "restore":unreal.MovieSceneCompletionMode.RESTORE_STATE}

    def set_section(section, root, completion, offset):
        params = section.get_editor_property("params")
        params.set_editor_property("swap_root_bone", root)
        section.set_editor_property("params", params)
        section.set_completion_mode(completion)
        section.set_editor_property("start_location_offset", offset)

    before_rows = before["animation_sections"]
    edits = _handoff_settings(sections)
    backups = []
    for section, edit in targets:
        backups.append((section, section.get_editor_property("params").get_editor_property("swap_root_bone"),
                        section.get_completion_mode(), section.get_editor_property("start_location_offset")))
    try:
        with unreal.ScopedEditorTransaction("Configure Character Sequencer Handoff"):
            for section, edit in targets:
                section.modify()
                set_section(section, roots[edit["root"]], ends[edit["completion"]], unreal.Vector(*edit["start_offset"]))
            fresh = json.loads(inspect_character_handoff(sequence_path,binding_name))
            _verify_character_handoff(fresh, edits, unreal)
            for key in ("sequence_path","binding","playback_range","transform_sections","overlaps"):
                if before[key] != fresh[key]:
                    raise RuntimeError(f"Non-target Sequencer data changed: {key}")
            changes = {(row["start"],row["end"]) for row in edits}
            allowed = {"swap_root_bone","completion_mode","start_location_offset"}
            if len(before_rows) != len(fresh["animation_sections"]):
                raise RuntimeError("Animation section count changed")
            for prev, now in zip(before_rows, fresh["animation_sections"]):
                keys = set(prev) if tuple(prev["range"]) not in changes else set(prev)-allowed
                if any(prev[key] != now[key] for key in keys):
                    raise RuntimeError("A non-target animation section property changed")
    except Exception as exc:
        try:
            for section, root, completion, offset in backups:
                set_section(section, root, completion, offset)
            if json.loads(inspect_character_handoff(sequence_path,binding_name)) != before:
                raise RuntimeError("The original section state did not match its preview")
        except Exception as recovery:
            raise RuntimeError(f"Authored handoff failed and rollback could not be verified: {recovery}") from exc
        raise RuntimeError(f"Authored handoff failed. The previously inspected section state was restored: {exc}") from exc
    return _result(ok=True, saved=False, runtime_verified=False, authored_checks_passed=True,
                   audit={"sequence_path":sequence_path,"binding_name":binding_name,
                          "sections":edits,"authored_fingerprint":_handoff_fingerprint(fresh)})


def inspect_character_handoff_result(audit):
    """Re-read the authored handoff and require the exact edit's state."""
    import unreal

    report = json.loads(inspect_character_handoff(audit["sequence_path"],audit["binding_name"]))
    if _handoff_fingerprint(report) != audit.get("authored_fingerprint"):
        raise ValueError("Authored handoff state changed after the edit")
    _verify_character_handoff(report, _handoff_settings(audit["sections"]), unreal)
    return _result(ok=True, authored=report, runtime_verified=False)

def delete_track(sequence_path, track_name, save=True):
    import unreal

    sequence = _load_sequence(unreal, sequence_path)
    target = str(track_name).lower()
    removed = False
    for binding in sequence.get_bindings():
        for track in list(binding.get_tracks()):
            if track.get_display_name().lower() == target:
                removed = bool(binding.remove_track(track)) or removed
    for track in list(sequence.get_tracks()):
        if track.get_display_name().lower() == target:
            removed = bool(sequence.remove_track(track)) or removed
    if save:
        unreal.EditorAssetLibrary.save_loaded_asset(sequence, False)
    return _result(ok=removed, sequence_path=sequence_path, track_name=track_name, removed=removed, saved=bool(save))


def validate_playback(sequence_path="", expected_assets=None, open_sequence=False):
    """Read back a Level Sequence enough to prove it can be validated."""
    import unreal

    expected_assets = list(expected_assets or [])
    if not sequence_path:
        return _result(ok=False, status="sequence_path_required", expected_assets=expected_assets)
    sequence = _load_sequence(unreal, sequence_path)
    tracks = json.loads(get_tracks(sequence_path))
    warnings = []
    if open_sequence:
        try:
            unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([sequence])
        except Exception as exc:
            warnings.append(f"open_sequence warning: {exc}")
    found_assets = []
    for asset_path in expected_assets:
        try:
            asset = unreal.EditorAssetLibrary.load_asset(str(asset_path))
            found_assets.append({"asset_path": str(asset_path), "exists": bool(asset)})
        except Exception as exc:
            found_assets.append({"asset_path": str(asset_path), "exists": False, "error": str(exc)})
    missing = [item["asset_path"] for item in found_assets if not item.get("exists")]
    return _result(
        ok=bool(tracks.get("ok")) and not missing,
        status="sequence_readback_complete" if not missing else "expected_assets_missing",
        sequence_path=sequence_path,
        tracks=tracks.get("tracks", []),
        track_count=tracks.get("count", 0),
        expected_assets=found_assets,
        warnings=warnings,
    )


def create_float_track(
    sequence_path,
    track_name,
    keys,
    display_rate=30,
    replace_existing=True,
    save=True,
):
    """
        Creates a keyed master float track in a Level Sequence.
    :param sequence_path: Unreal Level Sequence content path
    :param track_name: display name for the float track
    :param keys: frame/value pairs
    :param display_rate: display frames per second
    :param replace_existing: whether to replace tracks with the same display name
    :param save: whether to save the sequence package
    :return: JSON authoring and key readback receipt
    """
    import unreal

    sequence = _load_sequence(unreal, sequence_path)
    rows = []
    for item in list(keys or []):
        if isinstance(item, dict):
            frame = int(item.get("frame", 0))
            value = float(item.get("value", 0.0))
        else:
            frame, value = int(item[0]), float(item[1])
        rows.append((frame, value))
    if not rows:
        raise ValueError("At least one Sequencer key is required")
    rows.sort(key=lambda item: item[0])
    if rows[0][0] < 0:
        raise ValueError("Sequencer key frames cannot be negative")

    target = str(track_name or "Float Track").strip() or "Float Track"
    existing = [
        track for track in list(sequence.get_tracks())
        if isinstance(track, unreal.MovieSceneFloatTrack)
        and str(track.get_display_name()).casefold() == target.casefold()
    ]
    if existing and not replace_existing:
        raise ValueError("Float track already exists: " + target)
    sequence.modify()
    for track in existing:
        sequence.remove_track(track)

    track = None
    try:
        rate = max(1, int(display_rate))
        end_frame = rows[-1][0]
        unreal.MovieSceneSequenceExtensions.set_display_rate(sequence, unreal.FrameRate(rate, 1))
        unreal.MovieSceneSequenceExtensions.set_playback_start(sequence, rows[0][0])
        unreal.MovieSceneSequenceExtensions.set_playback_end(sequence, end_frame + 1)
        track = sequence.add_track(unreal.MovieSceneFloatTrack)
        if track is None:
            raise RuntimeError("Unreal did not create a MovieSceneFloatTrack")
        track.set_display_name(target)
        section = track.add_section()
        if section is None:
            raise RuntimeError("Unreal did not create a float track section")
        unreal.MovieSceneSectionExtensions.set_range(section, rows[0][0], end_frame + 1)
        channels = list(unreal.MovieSceneSectionExtensions.get_all_channels(section))
        if len(channels) != 1 or not isinstance(channels[0], unreal.MovieSceneScriptingFloatChannel):
            raise RuntimeError("Float section did not expose exactly one scripting float channel")
        channel = channels[0]
        for frame, value in rows:
            channel.add_key(
                unreal.FrameNumber(frame),
                value,
                interpolation=unreal.MovieSceneKeyInterpolation.LINEAR,
            )
        saved = bool(unreal.EditorAssetLibrary.save_loaded_asset(sequence, False)) if save else False
        key_rows = []
        for key in channel.get_keys():
            time = key.get_time(unreal.MovieSceneTimeUnit.DISPLAY_RATE)
            key_rows.append({
                "frame": int(time.frame_number.value),
                "sub_frame": float(time.sub_frame),
                "value": float(key.get_value()),
                "interpolation": str(key.get_interpolation_mode()),
            })
        return _result(
            ok=bool(len(key_rows) == len(rows) and (saved or not save)),
            status="authored_and_saved" if saved else "authored",
            sequence_path=sequence_path,
            track_name=target,
            display_rate=rate,
            playback_range=[rows[0][0], end_frame + 1],
            key_count=len(key_rows),
            keys=key_rows,
            saved=saved,
        )
    except Exception:
        if track is not None:
            sequence.remove_track(track)
            if save:
                unreal.EditorAssetLibrary.save_loaded_asset(sequence, False)
        raise


def _camera_key_rows(camera_spec):
    """
        Normalizes one camera's transform keys.

    :param camera_spec: camera specification containing transform keys
    :return: sorted camera transform key rows
    """
    rows = []
    for item in list(camera_spec.get("keys") or []):
        if not isinstance(item, dict):
            raise ValueError("Camera keys must be objects")
        location = list(item.get("location") or (0.0, 0.0, 0.0))
        rotation = list(item.get("rotation") or (0.0, 0.0, 0.0))
        if len(location) != 3 or len(rotation) != 3:
            raise ValueError("Camera key location and rotation must contain three values")
        rows.append({
            "frame": int(item.get("frame", camera_spec.get("start_frame", 0))),
            "location": [float(value) for value in location],
            "rotation": [float(value) for value in rotation],
        })
    if not rows:
        rows.append({
            "frame": int(camera_spec.get("start_frame", 0)),
            "location": [float(value) for value in list(camera_spec.get("location") or (0.0, 0.0, 100.0))],
            "rotation": [float(value) for value in list(camera_spec.get("rotation") or (0.0, 0.0, 0.0))],
        })
    rows.sort(key=lambda row: row["frame"])
    if rows[0]["frame"] < 0:
        raise ValueError("Camera key frames cannot be negative")
    return rows


def author_camera_cuts(
    sequence_path,
    cameras,
    display_rate=30,
    replace_existing=False,
    save=True,
):
    """
        Authors spawnable cinematic cameras, transform keys, and camera cuts.

    :param sequence_path: Unreal Level Sequence content path
    :param cameras: ordered camera specifications with names, ranges, and transform keys
    :param display_rate: display frames per second
    :param replace_existing: whether to replace existing camera cuts and same-named bindings
    :param save: whether to save the sequence package
    :return: JSON authoring and structural readback receipt
    """
    import unreal

    specs = []
    names = set()
    for index, raw_spec in enumerate(list(cameras or [])):
        if not isinstance(raw_spec, dict):
            raise ValueError("Camera specifications must be objects")
        spec = dict(raw_spec)
        name = str(spec.get("name") or f"Camera_{index + 1:02d}").strip()
        if not name:
            raise ValueError("Camera names cannot be blank")
        folded_name = name.casefold()
        if folded_name in names:
            raise ValueError("Camera names must be unique: " + name)
        names.add(folded_name)
        keys = _camera_key_rows(spec)
        start_frame = int(spec.get("start_frame", keys[0]["frame"]))
        end_frame = int(spec.get("end_frame", keys[-1]["frame"] + 1))
        if start_frame < 0 or end_frame <= start_frame:
            raise ValueError(f"Invalid camera range for {name}: [{start_frame}, {end_frame})")
        if keys[0]["frame"] < start_frame or keys[-1]["frame"] >= end_frame:
            raise ValueError(f"Camera keys for {name} must fall inside its cut range")
        specs.append({
            "name": name,
            "start_frame": start_frame,
            "end_frame": end_frame,
            "keys": keys,
        })
    if not specs:
        raise ValueError("At least one camera specification is required")
    specs.sort(key=lambda row: (row["start_frame"], row["end_frame"]))
    for previous, current in zip(specs, specs[1:]):
        if current["start_frame"] < previous["end_frame"]:
            raise ValueError(
                f"Camera cut ranges overlap: {previous['name']} and {current['name']}"
            )

    sequence = _load_sequence(unreal, sequence_path)
    existing_cut_tracks = [
        track for track in list(sequence.get_tracks())
        if isinstance(track, unreal.MovieSceneCameraCutTrack)
    ]
    existing_bindings = [
        binding for binding in list(sequence.get_bindings())
        if str(binding.get_display_name()).casefold() in names
    ]
    if (existing_cut_tracks or existing_bindings) and not replace_existing:
        raise ValueError(
            "Sequence already contains camera cuts or same-named bindings; "
            "set replace_existing=True to replace them"
        )

    sequence.modify()
    if replace_existing:
        for track in existing_cut_tracks:
            sequence.remove_track(track)
        for binding in existing_bindings:
            binding.remove()

    created_bindings = []
    cut_track = None
    try:
        rate = max(1, int(display_rate))
        playback_start = specs[0]["start_frame"]
        playback_end = max(spec["end_frame"] for spec in specs)
        unreal.MovieSceneSequenceExtensions.set_display_rate(
            sequence, unreal.FrameRate(rate, 1)
        )
        unreal.MovieSceneSequenceExtensions.set_playback_start(sequence, playback_start)
        unreal.MovieSceneSequenceExtensions.set_playback_end(sequence, playback_end)

        cut_track = sequence.add_track(unreal.MovieSceneCameraCutTrack)
        if cut_track is None:
            raise RuntimeError("Unreal did not create a camera cut track")

        camera_receipts = []
        for spec in specs:
            binding = sequence.add_spawnable_from_class(unreal.CineCameraActor)
            if binding is None:
                raise RuntimeError("Unreal did not create CineCameraActor spawnable: " + spec["name"])
            created_bindings.append(binding)
            binding.set_display_name(spec["name"])

            transform_track = binding.add_track(unreal.MovieScene3DTransformTrack)
            if transform_track is None:
                raise RuntimeError("Unreal did not create camera transform track")
            transform_track.set_display_name("Transform")
            transform_section = transform_track.add_section()
            if transform_section is None:
                raise RuntimeError("Unreal did not create camera transform section")
            unreal.MovieSceneSectionExtensions.set_range(
                transform_section, spec["start_frame"], spec["end_frame"]
            )
            channels = list(
                unreal.MovieSceneSectionExtensions.get_all_channels(transform_section)
            )
            channel_map = {
                str(channel.get_name()).split("_", 1)[0]: channel
                for channel in channels
            }
            required_channels = (
                "Location.X", "Location.Y", "Location.Z",
                "Rotation.X", "Rotation.Y", "Rotation.Z",
            )
            missing_channels = [name for name in required_channels if name not in channel_map]
            if missing_channels:
                raise RuntimeError(
                    "Transform section is missing channels: " + ", ".join(missing_channels)
                )
            for key in spec["keys"]:
                frame = unreal.FrameNumber(key["frame"])
                values = key["location"] + key["rotation"]
                for channel_name, value in zip(required_channels, values):
                    channel_map[channel_name].add_key(
                        frame,
                        value,
                        interpolation=unreal.MovieSceneKeyInterpolation.LINEAR,
                    )

            cut_section = cut_track.add_section()
            if cut_section is None:
                raise RuntimeError("Unreal did not create camera cut section")
            unreal.MovieSceneSectionExtensions.set_range(
                cut_section, spec["start_frame"], spec["end_frame"]
            )
            cut_section.set_camera_binding_id(sequence.get_binding_id(binding))
            camera_receipts.append({
                "name": spec["name"],
                "binding_id": str(binding.get_id()),
                "cut_range": [spec["start_frame"], spec["end_frame"]],
                "transform_key_count": len(spec["keys"]),
                "channel_key_counts": {
                    name: int(channel_map[name].get_num_keys())
                    for name in required_channels
                },
            })

        saved = bool(unreal.EditorAssetLibrary.save_loaded_asset(sequence, False)) if save else False
        cut_sections = list(cut_track.get_sections())
        verified = (
            len(camera_receipts) == len(specs)
            and len(cut_sections) == len(specs)
            and all(
                all(count == receipt["transform_key_count"] for count in receipt["channel_key_counts"].values())
                for receipt in camera_receipts
            )
            and (saved or not save)
        )
        if not verified:
            raise RuntimeError("Camera-cut graph failed structural save/readback verification")
        return _result(
            ok=True,
            status="camera_cuts_authored_and_saved" if saved else "camera_cuts_authored",
            sequence_path=sequence_path,
            display_rate=rate,
            playback_range=[playback_start, playback_end],
            camera_count=len(camera_receipts),
            cut_count=len(cut_sections),
            cameras=camera_receipts,
            saved=saved,
        )
    except Exception:
        if cut_track is not None:
            sequence.remove_track(cut_track)
        for binding in created_bindings:
            binding.remove()
        if save:
            unreal.EditorAssetLibrary.save_loaded_asset(sequence, False)
        raise
