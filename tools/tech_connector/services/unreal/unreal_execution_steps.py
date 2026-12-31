"""Describe the implementation and verification steps for Unreal operations."""

from __future__ import annotations

import json
import re
from typing import Any


def generate_gameplay_prototype_steps(feature_goal: str) -> list[str]:
    q = (feature_goal or "").lower()

    if any(w in q for w in ("rewind", "time rewind", "personal rewind")):
        return [
            "Create a modular Actor Component named 'BPC_TimeRewindComponent'.",
            "Define custom struct 'FTimeKeyframe' containing Location, Rotation, Velocity, ControlRotation, and AnimTime.",
            "Implement tick recording into a rolling ring-buffer bounded by MaxHistoryDuration (e.g. 5 seconds).",
            "Set up reverse-playback interpolation to retrace the keyframe location history smoothly.",
            "Integrate input bindings on the target character blueprint to trigger the rewind state.",
            "Disable standard character movement and gravity during rewind playback, and restore state upon completion."
        ]

    if any(w in q for w in ("zip line", "zipline", "grapple", "grappling", "hook")):
        return [
            "Create a line-trace or projectile detection system to find valid anchor points in the level.",
            "Spawn and attach a CableComponent to visually connect the character to the target anchor.",
            "Disable standard character movement and apply acceleration vectors pulling the actor towards the anchor.",
            "Interpolate sliding speed along the cable vector and update camera framing.",
            "Implement detaching logic when the player jumps, reaches the end of the line, or hits an obstacle."
        ]

    if any(w in q for w in ("goo", "sticky", "glue", "fluid launcher")):
        return [
            "Create a weapon projectile class named 'BP_GooProjectile' with a collision sphere.",
            "Configure on-impact logic to spawn decal visual effects and a physics puddle actor 'BP_GooPuddle'.",
            "Implement overlap triggers on the puddle to decelerate entering characters by modifying their CharacterMovement Component speed.",
            "Add a decay timeline to fade out the decal and destroy the puddle actor after a set duration.",
            "Hook up firing inputs on the character's weapon component and spawn muzzle flash effects."
        ]

    if any(w in q for w in ("dash", "blink", "warp", "air dash")):
        return [
            "Calculate the dash vector based on current movement input or actor forward vector.",
            "Apply a launch velocity or swept teleport to move the actor rapidly while preventing clipping through geometry.",
            "Disable gravity during the dash and spawn trail particle/decal effects.",
            "Implement a cooldown timer and restrict multiple activations in mid-air.",
            "Apply temporary invulnerability frames or collision channel modifications during the dash window."
        ]

    if any(w in q for w in ("climbing", "climb", "mantle", "ledge grab")):
        return [
            "Set up forward and upward line traces to detect ledges and walls in front of the character.",
            "Create a climbing movement state that restricts movement to the wall plane.",
            "Interpolate actor transform to snap to the ledge height during a mantle.",
            "Play mantling or ledge-grab animations synchronized with the movement transition.",
            "Restore standard walking movement mode once the character has climbed over the ledge."
        ]

    feature_name = "gameplay"
    feature_match = re.search(
        r"\b(?:prototype|create|implement|build|make|add|set up|setup)\s+(?:a|an|the|new)?\s*([A-Za-z0-9 _-]{3,40}?)(?:\s+(?:feature|system|mechanic|ability|prototype|in|for|inside|with)\b|$)",
        feature_goal,
        re.IGNORECASE,
    )
    if feature_match:
        feature_name = feature_match.group(1).strip()
    else:
        words = [w for w in q.split() if w not in ("i", "want", "to", "have", "an", "ability", "that", "allows", "my", "character", "please", "come", "up", "with", "implementation", "plan")]
        if words:
            feature_name = " ".join(words[:3])

    return [
        f"Define the conceptual architecture for the new custom system: '{feature_name}'.",
        f"Create a custom Blueprint class or Actor Component (e.g., 'BPC_{feature_name.title().replace(' ', '')}Component') to isolate logic.",
        "Bind input keys or trigger zones in the character blueprint to drive the feature's activation.",
        "Implement state transitions and variable tracking (e.g., cooldowns, resources, active states).",
        "Integrate movement physics modifications, timelines, or animation montages as needed.",
        "Add visual/audio feedback (particles, UI indicators, sounds) to polish the user experience.",
        "Verify compiled blueprint status, search for broken references, and test inside the active level."
    ]


def execution_steps(operation: str, params: dict[str, Any], raw_text: str, *, gameplay_steps) -> list[str]:
    if operation == "rollback.latest":
        return ["Read the latest rollback journal entry for the current Unreal project.",
                "Report the recorded entry or explain why the journal could not be read. Leave assets unchanged."]
    if operation == "rollback.record_asset_snapshot":
        return ["Confirm the exact saved source asset and the destination for its snapshot.",
                "Verify the saved copy before recording its identity and returning the journal token."]
    if operation == "rollback.restore_asset_snapshot":
        if not params.get("token"):
            return ["Obtain one explicit verified snapshot token before planning a restoration."]
        return ["Resolve the supplied token to one verified snapshot and confirm the saved copy still matches.",
                "Stop if the original asset path is occupied. Restore only to that vacant path and verify the result."]
    steps = []

    asset_path = params.get("asset_path") or params.get("target_path") or params.get("blueprint_path") or ""
    asset_name = asset_path.split("/")[-1] if asset_path else ""

    semantic_graph = {}
    if isinstance(params, dict):
        semantic_graph = (
            params.get("semantic_graph_understanding")
            or (params.get("parameters") or {}).get("semantic_graph_understanding")
            or {}
        )
    if semantic_graph:
        steps.append("Build a semantic graph understanding report before modifying graph structure.")
        steps.append("Present a visible planned-change preview and wait for confirmation when risk, ambiguity, or destructiveness requires it.")
        steps.append("Open and focus the affected Unreal asset/graph before applying graph changes.")
        steps.append("Re-verify the target graph, nodes, pins, connections, and stale-state assumptions immediately before mutation.")
        steps.append("Identify subsystem intent, existing behavior, integration points, and preservation checks.")
        steps.append("Reserve graph layout space, preserve local graph style, and group new logic with intent-based comments.")

    if operation == "niagara.attach_editable_character_fx":
        steps.extend(
            [
                "Duplicate or reuse Niagara System assets without modifying the source template.",
                "Attach the Niagara component to the validated character component, bone, or socket.",
                "Create editable Blueprint variables for every requested Niagara user parameter.",
                "Bind supported Blueprint variables into Niagara user parameters and verify readback.",
            ]
        )
        if str((params.get("parameters") or {}).get("FX_SourceMode") or "") == "camera_facing_character_outline":
            steps.append("Synthesize and validate the camera-facing silhouette/outline source strategy before emission.")
        if re.search(r"\b(?:play mode|play in editor|pie)\b", raw_text, re.I):
            steps.append("Run Play In Editor and capture source, attachment, parameter, and visible-state readback evidence.")
    elif operation == "niagara.create_emitter":
        steps.append(f"Create a new Niagara emitter asset named '{asset_name or 'NE_AIStudioEmitter'}' at '{asset_path or '/Game/AIStudio/Prototypes/Niagara/NE_AIStudioEmitter'}'.")
        q = raw_text.lower()
        if any(w in q for w in ("attach", "connect", "link", "parent")):
            joint_name = "hand_l" if "left hand" in q or "hand_l" in q else ("hand_r" if "right hand" in q or "hand_r" in q else "")
            target_bp = "BP_LesterPhoenix" if "bp lester" in q or "lester" in q else ""
            if target_bp:
                if joint_name:
                    steps.append(f"Attach the new Niagara emitter component to the '{joint_name}' joint of character '{target_bp}'.")
                else:
                    steps.append(f"Attach the new Niagara emitter component to the root mesh of character '{target_bp}'.")
            else:
                steps.append("Attach the new Niagara emitter component to the selected character or level actor.")

    elif operation == "niagara.add_to_level":
        steps.append(f"Spawn a Niagara system/actor for the emitter/system '{asset_name or 'emitter'}' in the current level.")
        q = raw_text.lower()
        if any(w in q for w in ("attach", "connect", "link", "parent")):
            joint_name = "hand_l" if "left hand" in q or "hand_l" in q else ("hand_r" if "right hand" in q or "hand_r" in q else "")
            target_bp = "BP_LesterPhoenix" if "bp lester" in q or "lester" in q else ""
            if target_bp:
                steps.append(f"Attach the spawned Niagara system component to the '{joint_name or 'root'}' joint of character '{target_bp}'.")
            else:
                steps.append("Attach the spawned Niagara system component to the selected target joint or bone.")

    elif operation == "physics.set_body_property":
        body = params.get("body_name") or "default_body"
        prop = params.get("property_name") or "property"
        val = params.get("value") or "value"
        steps.append(f"Load the physics asset for '{asset_name or 'target asset'}'.")
        steps.append(f"Find the physics body matching '{body}'.")
        steps.append(f"Set the physics property '{prop}' to '{val}' in the editor.")

    elif operation == "blueprint.compile":
        steps.append(f"Locate and load the target Blueprint '{asset_name or 'selected Blueprint'}'.")
        steps.append(f"Trigger the compilation of '{asset_name or 'selected Blueprint'}' in the editor.")
        steps.append("Check for compile warnings or errors and report status.")

    elif operation == "gameplay.prototype_from_template":
        steps.extend(gameplay_steps(raw_text))

    elif operation == "validate.references":
        steps.append("Scan all asset packages in the project directory.")
        steps.append("Find any missing, broken, or unresolved references between assets.")

    else:
        q = raw_text.lower()
        if any(w in q for w in ("ability", "system", "mechanic", "feature", "weapon", "character", "power", "skill", "prototype")):
            steps.extend(gameplay_steps(raw_text))
        else:
            steps.append(f"Identify and prepare the Unreal operation: '{operation}'.")
            for k, v in params.items():
                steps.append(f"Configure parameter '{k}' with value '{v}'.")

    steps.append("Compile and save modified assets to prevent unsaved data loss in the editor.")
    steps.append("Validate references and check the editor log output for warnings or errors.")
    return steps


def explain_unreal_execution_plan(plan: dict[str, Any]) -> str:
    return json.dumps(plan, indent=2, default=str)
