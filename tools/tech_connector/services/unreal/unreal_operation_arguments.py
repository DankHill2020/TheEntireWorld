"""Bind Unreal asset and authoring parameters from a resolved request."""

from __future__ import annotations

import json
import re
from typing import Any


def build_unreal_editable_character_fx_params(text: str) -> dict[str, Any]:
    """Build niagara.attach_editable_character_fx params from a natural-language prompt."""
    q = (text or "").lower()

    # Determine target blueprint
    blueprint_path = "BP_ThirdPersonCharacter"
    for token in re.findall(r'\bBP_\w+', text):
        blueprint_path = token
        break

    # Determine socket
    socket_match = re.search(
        r'\b(spine_0[0-9]|hand_[lr]|pelvis|root|head|neck_0[0-9]|chest)\b', q
    )
    socket_name = socket_match.group(1) if socket_match else "spine_03"

    # Determine profile / component name and system path
    component_name = "AIStudio_AuraFX"
    system_path = "/Game/AIStudio/Prototypes/Niagara/NS_AIStudio_CharacterAura"
    profile = "default"

    if "silhouette" in q or "outline" in q or "camera" in q:
        component_name = "AIStudio_CameraSilhouetteOutlineFX"
        system_path = "/Game/AIStudio/Prototypes/Niagara/NS_AIStudio_CameraSilhouetteOutline"
        profile = "camera_silhouette_outline"

    # Base parameters
    params: dict[str, Any] = {
        "blueprint_path": blueprint_path,
        "component_name": component_name,
        "socket_name": socket_name,
        "system_path": system_path,
        "parameters": {
            "FX_Profile": profile,
            "FX_Color": [0.0, 0.85, 1.0, 1.0] if profile == "camera_silhouette_outline" else [0.2, 0.85, 1.0, 1.0],
            "FX_Intensity": 6.0,
            "FX_SpawnRate": 160.0,
            "FX_Radius": 72.0,
            "FX_Lifetime": 1.25,
            "FX_PulseSpeed": 2.5,
        },
    }

    # Source mode for camera-facing profiles
    if profile == "camera_silhouette_outline":
        params["parameters"]["FX_SourceMode"] = "camera_facing_character_outline"
        params["parameters"]["FX_EdgeThickness"] = 2.0
        params["parameters"]["FX_CameraFade"] = 0.85

    # Optional tunable expansion based on prompt keywords
    if "color" in q:
        params["parameters"].setdefault("FX_SecondaryColor", [0.75, 0.15, 1.0, 1.0])
    if "spawn" in q or "rate" in q:
        params["parameters"].setdefault("FX_SpawnRate", 160.0)
    if "lifetime" in q:
        params["parameters"].setdefault("FX_Lifetime", 1.25)
    if "radius" in q:
        params["parameters"].setdefault("FX_Radius", 72.0)
    if "pulse" in q:
        params["parameters"].setdefault("FX_PulseSpeed", 2.5)
    if "velocity" in q:
        params["parameters"].setdefault("FX_Velocity", [0.0, 0.0, 100.0])
    if "noise" in q:
        params["parameters"].setdefault("FX_NoiseStrength", 1.0)
    if "offset" in q:
        params["parameters"].setdefault("FX_AttachOffset", [0.0, 0.0, 0.0])
    if "auto activate" in q or "auto_activate" in q:
        params["parameters"].setdefault("FX_AutoActivate", True)

    return params


def parse_operation_arguments(
    operation, op, raw_text, target_assets, intent, *,
    domain_asset_terms,
    select_asset_path,
    extract_blackboard_key_specs,
    extract_sequencer_key_specs,
    extract_requested_color,
):
    """Bind domain-specific fields and add any newly inferred asset paths to target_assets."""
    lower = raw_text.lower()
    if operation == "pcg.create_grid_transform_graph":
        graph_path = select_asset_path(target_assets, ("pcg_",))
        params = {"graph_path": graph_path} if graph_path else {}
    elif operation == "pcg.inspect_graph":
        graph_path = select_asset_path(target_assets, ("pcg_",))
        params = {"graph_path": graph_path} if graph_path else {}
    elif operation == "pcg.apply_graph_spec":
        graph_path = select_asset_path(target_assets, ("pcg_",))
        params = {"graph_path": graph_path} if graph_path else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("graph_spec", specification)
                if isinstance(specification, dict):
                    if isinstance(specification.get("nodes"), list):
                        params["nodes"] = specification["nodes"]
                    if isinstance(specification.get("edges"), list):
                        params["edges"] = specification["edges"]
    elif operation == "metasound.create_sine_tone_source":
        asset_path = select_asset_path(target_assets, ("ms_", "metasound_"))
        params = {"asset_path": asset_path} if asset_path else {}
        frequency_match = re.search(
            r"\b(\d+(?:\.\d+)?)\s*(?:hz|hertz)\b",
            raw_text,
            re.IGNORECASE,
        )
        if frequency_match:
            params["frequency"] = float(frequency_match.group(1))
    elif operation == "metasound.create_source_from_spec":
        asset_path = select_asset_path(target_assets, ("ms_", "metasound_"))
        params = {"asset_path": asset_path} if asset_path else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("graph_spec", specification)
                if isinstance(specification, dict):
                    if isinstance(specification.get("nodes"), list):
                        params["nodes"] = specification["nodes"]
                    if isinstance(specification.get("connections"), list):
                        params["connections"] = specification["connections"]
    elif operation in {"blackboard.set_schema", "blackboard.inspect_schema"}:
        asset_path = select_asset_path(target_assets, ("bb_",))
        params = {"asset_path": asset_path} if asset_path else {}
        if operation == "blackboard.set_schema":
            keys = extract_blackboard_key_specs(raw_text)
            if keys:
                params["keys"] = keys
    elif operation == "widget.author_canvas_text":
        widget_path = select_asset_path(target_assets, ("wbp_",))
        params = {"widget_blueprint_path": widget_path} if widget_path else {}
        text_match = re.search(
            r"\b(?:text|label|title)\s+(?:to\s+)?[\"']([^\"']+)[\"']",
            raw_text,
            re.IGNORECASE,
        )
        if text_match:
            params["text"] = text_match.group(1)
    elif operation == "widget.author_from_spec":
        widget_path = select_asset_path(target_assets, ("wbp_",))
        params = {"widget_blueprint_path": widget_path} if widget_path else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("widget_spec", specification)
                if isinstance(specification, dict) and isinstance(
                    specification.get("widgets"), list
                ):
                    params["widgets"] = specification["widgets"]
    elif operation == "behavior_tree.author_baseline":
        tree_path = select_asset_path(target_assets, ("bt_",))
        blackboard_path = select_asset_path(target_assets, ("bb_",))
        params = {"behavior_tree_path": tree_path} if tree_path else {}
        if blackboard_path and blackboard_path != tree_path:
            params["blackboard_path"] = blackboard_path
        wait_match = re.search(
            r"\bwait(?:\s+(?:for|time))?\s+(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?\b",
            raw_text,
            re.IGNORECASE,
        )
        if wait_match:
            params["wait_seconds"] = float(wait_match.group(1))
    elif operation == "behavior_tree.author_wait_graph":
        tree_path = select_asset_path(target_assets, ("bt_",))
        blackboard_path = select_asset_path(target_assets, ("bb_",))
        params = {"behavior_tree_path": tree_path} if tree_path else {}
        params["composite_type"] = "sequence" if "sequence" in lower else "selector"
        if blackboard_path and blackboard_path != tree_path:
            params["blackboard_path"] = blackboard_path
        waits_match = re.search(
            r"\b(?:wait\s+tasks?|waits)\s+([0-9.,\s]+(?:and\s+)?[0-9.]+)",
            raw_text,
            re.IGNORECASE,
        )
        if waits_match:
            params["wait_seconds"] = [
                float(value)
                for value in re.findall(r"\d+(?:\.\d+)?", waits_match.group(1))
            ]
        else:
            wait_values = re.findall(
                r"\bwait(?:\s+(?:for|time))?\s+(\d+(?:\.\d+)?)",
                raw_text,
                re.IGNORECASE,
            )
            if wait_values:
                params["wait_seconds"] = [float(value) for value in wait_values]
    elif operation == "behavior_tree.author_task_graph":
        tree_path = select_asset_path(target_assets, ("bt_",))
        blackboard_path = select_asset_path(target_assets, ("bb_",))
        params = {"behavior_tree_path": tree_path} if tree_path else {}
        if blackboard_path and blackboard_path != tree_path:
            params["blackboard_path"] = blackboard_path
        elif tree_path:
            tree_folder, _, tree_name = tree_path.rpartition("/")
            blackboard_name = re.sub(
                r"^BT_",
                "BB_",
                tree_name,
                count=1,
                flags=re.IGNORECASE,
            )
            if blackboard_name == tree_name:
                blackboard_name = f"BB_{tree_name}"
            params["blackboard_path"] = (
                f"{tree_folder}/{blackboard_name}"
                if tree_folder
                else f"/Game/{blackboard_name}"
            )
        params["composite_type"] = "selector" if "selector" in lower else "sequence"
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("behavior_tree_spec", specification)
                if isinstance(specification, dict):
                    if isinstance(specification.get("tasks"), list):
                        params["tasks"] = specification["tasks"]
                    if specification.get("composite_type"):
                        params["composite_type"] = str(specification["composite_type"])
        if "tasks" not in params:
            task_matches = []
            for match in re.finditer(
                r"\bmove\s*to\s+(?:(?:the\s+)?blackboard\s+key\s+)?([A-Za-z_][A-Za-z0-9_]*)"
                r"|\bwait(?:\s+(?:for|time))?\s+(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?",
                raw_text,
                re.IGNORECASE,
            ):
                if match.group(1):
                    task_matches.append({"type": "move_to", "blackboard_key": match.group(1)})
                else:
                    task_matches.append({"type": "wait", "seconds": float(match.group(2))})
            if task_matches:
                params["tasks"] = task_matches
        if "tasks" not in params:
            task_matches = []
            for match in re.finditer(
                r"\bmoves?\s*to\s+(?:(?:the\s+)?blackboard\s+key\s+)?([A-Za-z_][A-Za-z0-9_]*)"
                r"|\bwaits?(?:\s+(?:for|time))?\s+(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?",
                raw_text,
                re.IGNORECASE,
            ):
                if match.group(1):
                    task_matches.append({"type": "move_to", "blackboard_key": match.group(1)})
                else:
                    task_matches.append({"type": "wait", "seconds": float(match.group(2))})
            if task_matches:
                params["tasks"] = task_matches
    elif operation == "sequencer.create_float_track":
        sequence_path = select_asset_path(target_assets, ("ls_",))
        params = {"sequence_path": sequence_path} if sequence_path else {}
        track_match = re.search(
            r"\b(?:float\s+track|track)\s+(?:named\s+)?(?:\"([^\"]+)\"|'([^']+)'|([A-Za-z_][A-Za-z0-9_-]*))",
            raw_text,
            re.IGNORECASE,
        )
        if track_match:
            params["track_name"] = next(
                group.strip() for group in track_match.groups() if group
            )
        keys = extract_sequencer_key_specs(raw_text)
        if keys:
            params["keys"] = keys
    elif operation == "sequencer.author_camera_cuts":
        sequence_path = select_asset_path(target_assets, ("ls_",))
        params = {"sequence_path": sequence_path} if sequence_path else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("camera_cut_spec", specification)
                if isinstance(specification, dict):
                    if isinstance(specification.get("cameras"), list):
                        params["cameras"] = specification["cameras"]
                    if "display_rate" in specification:
                        params["display_rate"] = specification["display_rate"]
                    if "replace_existing" in specification:
                        params["replace_existing"] = bool(specification["replace_existing"])
        if "cameras" not in params:
            between_match = re.search(
                r"\bbetween\s+([A-Za-z_][A-Za-z0-9_]*)\s+and\s+([A-Za-z_][A-Za-z0-9_]*)",
                raw_text,
                re.IGNORECASE,
            )
            camera_names = list(between_match.groups()) if between_match else []
            frame_match = re.search(
                r"\b(?:at|starting at|on)\s+frames?\s+([0-9,\s]+(?:and\s+[0-9]+)?)",
                raw_text,
                re.IGNORECASE,
            )
            frames = [int(value) for value in re.findall(r"\d+", frame_match.group(1))] if frame_match else []
            if camera_names and len(frames) >= len(camera_names):
                positive_deltas = [b - a for a, b in zip(frames, frames[1:]) if b > a]
                fallback_duration = positive_deltas[-1] if positive_deltas else 30
                params["cameras"] = [
                    {
                        "name": name,
                        "start_frame": frames[index],
                        "end_frame": frames[index + 1] if index + 1 < len(frames) else frames[index] + fallback_duration,
                    }
                    for index, name in enumerate(camera_names)
                ]
        if "cameras" not in params:
            count_match = re.search(
                r"\b(\d+|one|two|three|four|five|six|seven|eight)\s+"
                r"(?:cinematic\s+|shot\s+)?cameras?\b",
                raw_text,
                re.IGNORECASE,
            )
            if count_match:
                count_words = {
                    "one": 1,
                    "two": 2,
                    "three": 3,
                    "four": 4,
                    "five": 5,
                    "six": 6,
                    "seven": 7,
                    "eight": 8,
                }
                raw_count = count_match.group(1).casefold()
                camera_count = int(raw_count) if raw_count.isdigit() else count_words[raw_count]
                camera_count = max(1, min(camera_count, 8))
                shot_length = 30
                params["cameras"] = [
                    {
                        "name": f"Camera_{index + 1:02d}",
                        "start_frame": index * shot_length,
                        "end_frame": (index + 1) * shot_length,
                        "location": [float(index * 300), -600.0, 180.0],
                        "rotation": [0.0, -10.0, 0.0],
                    }
                    for index in range(camera_count)
                ]
    elif operation == "level.organize_actors":
        params = {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("outliner_spec", specification)
                if isinstance(specification, dict):
                    if isinstance(specification.get("actors"), list):
                        params["actor_specs"] = specification["actors"]
                    if "save" in specification:
                        params["save"] = bool(specification["save"])
        if "actor_specs" not in params:
            actor_match = re.search(
                r"\b(?:organize|actors?)\s+(?:actors?\s+)?(.+?)\s+into\s+(?:the\s+)?folder\s+([A-Za-z0-9_./-]+)",
                raw_text,
                re.IGNORECASE,
            )
            if actor_match:
                actor_text, folder = actor_match.groups()
                actor_names = [
                    value.strip(" \t\"'")
                    for value in re.split(r"\s*,\s*|\s+and\s+", actor_text)
                    if value.strip(" \t\"'")
                ]
                tag_match = re.search(
                    r"\btag\s+(?:them\s+)?(?:as\s+)?([A-Za-z_][A-Za-z0-9_]*)",
                    raw_text,
                    re.IGNORECASE,
                )
                hidden_match = re.search(
                    r"\bhide\s+([A-Za-z_][A-Za-z0-9_]*)",
                    raw_text,
                    re.IGNORECASE,
                )
                hidden_name = hidden_match.group(1).casefold() if hidden_match else ""
                params["actor_specs"] = [
                    {
                        "query": name,
                        "folder": folder,
                        **({"add_tags": [tag_match.group(1)]} if tag_match else {}),
                        **({"hidden": True} if name.casefold() == hidden_name else {}),
                    }
                    for name in actor_names
                ]
    elif operation == "domain_asset.create":
        asset_type = next(
            (key for key, pattern in domain_asset_terms if re.search(pattern, lower)),
            "",
        )
        params = {"asset_type": asset_type}
        if target_assets:
            params["asset_path"] = target_assets[0]
        if params.get("asset_path"):
            target_assets.append(params["asset_path"])
    elif operation == "domain_asset.inspect":
        params = {"expected_type": ""}
        if target_assets:
            params["asset_path"] = target_assets[0]
    elif operation == "material.create_from_spec":
        params = {"asset_path": target_assets[0]} if target_assets else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("material_spec", specification)
                if isinstance(specification, dict):
                    for key in (
                        "nodes", "connections", "outputs", "material_domain",
                        "material_properties", "overwrite",
                    ):
                        if key in specification:
                            params[key] = specification[key]
        if "nodes" not in params and "post" in lower and "scene" in lower and "texture" in lower:
            color_values = {
                "red": [1.0, 0.0, 0.0, 1.0], "green": [0.0, 1.0, 0.0, 1.0],
                "blue": [0.0, 0.0, 1.0, 1.0], "cyan": [0.0, 1.0, 1.0, 1.0],
                "magenta": [1.0, 0.0, 1.0, 1.0], "yellow": [1.0, 1.0, 0.0, 1.0],
                "white": [1.0, 1.0, 1.0, 1.0], "black": [0.0, 0.0, 0.0, 1.0],
            }
            tint = color_values.get(extract_requested_color(raw_text), [0.0, 1.0, 0.0, 1.0])
            params.update({
                "material_domain": "MD_POST_PROCESS",
                "nodes": [
                    {"id": "scene", "class": "MaterialExpressionSceneTexture", "properties": {"scene_texture_id": "PPI_POST_PROCESS_INPUT0"}},
                    {"id": "tint", "class": "MaterialExpressionVectorParameter", "properties": {"parameter_name": "Tint", "default_value": tint}},
                    {"id": "multiply", "class": "MaterialExpressionMultiply"},
                ],
                "connections": [
                    {"source": "scene", "target": "multiply", "target_input": "A"},
                    {"source": "tint", "target": "multiply", "target_input": "B"},
                ],
                "outputs": [{"source": "multiply", "material_property": "MP_EMISSIVE_COLOR"}],
            })
    elif operation == "sound_cue.create_from_wave":
        cue_path = select_asset_path(target_assets, ("sc_", "soundcue_"))
        params = {"asset_path": cue_path} if cue_path else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("sound_cue_spec", specification)
                if isinstance(specification, dict):
                    for key in (
                        "asset_path", "sound_wave_path", "looping",
                        "volume_multiplier", "pitch_multiplier", "overwrite",
                    ):
                        if key in specification:
                            params[key] = specification[key]
        if "sound_wave_path" not in params:
            wave_path = next((path for path in target_assets if path != cue_path), "")
            if wave_path:
                params["sound_wave_path"] = wave_path
        if "modulator" in lower and "processors" not in params:
            params["processors"] = [{"class": "SoundNodeModulator"}]
        params["looping"] = bool(re.search(r"\bloop(?:ing|ed)?\b", lower))
        for key, pattern in (
            ("volume_multiplier", r"\bvolume(?:\s+multiplier)?\s*(?:to|=|of)?\s*(\d+(?:\.\d+)?)"),
            ("pitch_multiplier", r"\bpitch(?:\s+multiplier)?\s*(?:to|=|of)?\s*(\d+(?:\.\d+)?)"),
        ):
            scalar_match = re.search(pattern, raw_text, re.IGNORECASE)
            if scalar_match:
                params[key] = float(scalar_match.group(1))
    elif operation == "sound_cue.inspect":
        cue_path = select_asset_path(target_assets, ("sc_", "soundcue_"))
        params = {"asset_path": cue_path} if cue_path else {}
    elif operation == "data_table.create_from_rows":
        table_path = select_asset_path(target_assets, ("dt_",))
        params = {"asset_path": table_path} if table_path else {}
        json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
        if json_match:
            try:
                specification = json.loads(json_match.group(1))
            except (TypeError, ValueError):
                specification = {}
            if isinstance(specification, dict):
                specification = specification.get("data_table_spec", specification)
                if isinstance(specification, dict):
                    for key in ("asset_path", "row_struct_path", "rows", "overwrite"):
                        if key in specification:
                            params[key] = specification[key]
                    if (
                        "rows" not in params
                        and re.search(r"\brows?\s*\{", raw_text, re.IGNORECASE)
                        and not any(
                            key in specification
                            for key in (
                                "asset_path",
                                "row_struct_path",
                                "overwrite",
                            )
                        )
                    ):
                        params["rows"] = specification
        if "row_struct_path" not in params:
            struct_path = next((path for path in target_assets if path != table_path), "")
            if struct_path:
                params["row_struct_path"] = struct_path
        if "rows" not in params:
            rows_match = re.search(r"\brows?\s+(.+?)(?:\s+with\s+|[.;]|$)", raw_text, re.IGNORECASE)
            if rows_match:
                row_names = [
                    value.strip(" \t\"'")
                    for value in re.split(r"\s*,\s*|\s+and\s+", rows_match.group(1))
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value.strip(" \t\"'"))
                ]
                if row_names:
                    params["rows"] = [{"Name": name} for name in row_names]
    elif operation == "data_table.inspect":
        table_path = select_asset_path(target_assets, ("dt_",))
        params = {"asset_path": table_path} if table_path else {}
    elif operation in {"material.create", "material.create_parameterized_pbr", "material.inspect"}:
        params = {}
        if target_assets:
            params["asset_path"] = target_assets[0]
    elif operation == "project.scan_assets" and intent and intent.asset_class:
        params = {
            "mode": "standard",
            "directory": intent.directory or "/Game/",
            "asset_class": intent.asset_class,
        }
    elif operation == "project.scan_assets":
        params = {"mode": "standard", "directory": "/Game/"}
    elif operation == "project.snapshot":
        params = {"mode": "standard", "directory": "/Game/"}
    elif operation == "assets.inspect":
        asset_path = target_assets[0] if target_assets else ""
        params = {"asset_path": asset_path} if asset_path else {"directory": "/Game/"}
    else:
        params = {}
        if target_assets:
            if "asset_path" in op.required or "asset_path" in op.optional:
                params["asset_path"] = target_assets[0]
            elif "target_path" in op.required or "target_path" in op.optional:
                params["target_path"] = target_assets[0]
            elif "blueprint_path" in op.required or "blueprint_path" in op.optional:
                params["blueprint_path"] = target_assets[0]

        num_match = re.search(r"\b(\d+(?:\.\d+)?)\b", raw_text)
        if num_match:
            val = float(num_match.group(1))
            if val.is_integer():
                val = int(val)
            if "value" in op.required or "value" in op.optional:
                params["value"] = val

        words = [
            w for w in re.findall(r"\b[A-Za-z0-9_]{3,}\b", raw_text)
            if w.lower() not in {
                "unreal", "set", "physics", "body", "property", "value",
                "parameter", "niagara", "emitter", "system", "component"
            }
        ]
        if words:
            if "property_name" in op.required or "property_name" in op.optional:
                params["property_name"] = words[0]
            if "body_name" in op.required or "body_name" in op.optional:
                params["body_name"] = words[-1] if len(words) > 1 else words[0]
            if "parameter_name" in op.required or "parameter_name" in op.optional:
                params["parameter_name"] = words[0]
    return params
