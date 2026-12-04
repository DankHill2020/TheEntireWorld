"""Prompt-to-FX proposals compiled through Tech Connector's native effect tools.

The service deliberately produces ordinary ``tc.effect_system`` properties.  It
does not introduce a second particle format: proposals are validated, costed,
previewable, stale-protected, and applied through :class:`EffectAssetService`.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from typing import Any, Mapping
import uuid

from tech_connector.game_engine.assets.effect_asset_service import (
    EffectAssetService,
    effect_preset_names,
    effect_system_defaults,
    estimate_effect_cost,
    normalize_effect_properties,
    validate_effect_properties,
)


AI_FX_PROPOSAL_SCHEMA = "tech_connector.ai.fx_proposal.v1"

_INTENT_PRESETS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("chain lightning", "chain electric"), "chain_lightning"),
    (("tesla",), "tesla_coil"),
    (("lightning", "electric", "electricity"), "lightning"),
    (("shield impact", "shield hit"), "shield_impact"),
    (("explosion", "blast", "detonation", "grenade"), "explosion"),
    (("muzzle", "gun flash", "weapon flash"), "sparks"),
    (("impact", "hit spark", "ricochet", "spark"), "sparks"),
    (("portal", "teleport"), "portal"),
    (("magic", "spell", "aura", "enchanted"), "magic_ribbons"),
    (("firework",), "fireworks"),
    (("bubble",), "refractive_bubbles"),
    (("heat haze", "heat distortion"), "heat_haze"),
    (("snow", "blizzard"), "snow"),
    (("rain", "downpour"), "rain"),
    (("sandstorm",), "sandstorm"),
    (("dust", "smoke", "ash"), "dust"),
    (("fog", "mist"), "fog"),
    (("cloud",), "clouds"),
    (("hurricane",), "hurricane"),
    (("tornado",), "tornado"),
    (("volcano", "lava"), "volcano"),
    (("disintegrat", "dissolve"), "disintegration"),
    (("plasma",), "plasma_arc"),
    (("aurora",), "aurora"),
    (("ocean", "water", "wave"), "ocean"),
)

_NAMED_COLORS: dict[str, tuple[float, float, float, float]] = {
    "red": (1.0, 0.08, 0.04, 1.0), "orange": (1.0, 0.35, 0.03, 1.0),
    "yellow": (1.0, 0.9, 0.12, 1.0), "green": (0.12, 1.0, 0.22, 1.0),
    "blue": (0.08, 0.35, 1.0, 1.0), "cyan": (0.05, 0.9, 1.0, 1.0),
    "purple": (0.62, 0.15, 1.0, 1.0), "pink": (1.0, 0.15, 0.65, 1.0),
    "white": (1.0, 1.0, 1.0, 1.0), "black": (0.015, 0.015, 0.02, 1.0),
    "gold": (1.0, 0.62, 0.08, 1.0), "teal": (0.04, 0.75, 0.68, 1.0),
}


def effect_fingerprint(properties: Mapping[str, Any]) -> str:
    encoded = json.dumps(normalize_effect_properties(properties), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def propose_fx_from_prompt(
    prompt: str,
    *,
    existing: Mapping[str, Any] | None = None,
    platform: str = "desktop",
    quality: str = "high",
    seed: int = 1,
) -> dict[str, Any]:
    """Compile natural language into a validated native FX asset proposal."""
    request = " ".join(str(prompt or "").split())
    if not request:
        raise ValueError("Describe the effect to create or change.")
    lower = request.casefold()
    source = normalize_effect_properties(existing or {}) if existing is not None else None
    preset = _select_preset(lower, source)
    proposed = effect_system_defaults(preset=preset, quality=_quality_key(quality), seed=seed)
    decisions = [f"Started from the native '{preset}' production graph."]

    if source is not None and _is_edit_request(lower):
        proposed = deepcopy(source)
        decisions[0] = "Preserved the current emitter graph and applied the requested changes."
    else:
        proposed["preset"] = "ai_authored"

    _apply_prompt_modifiers(proposed, lower, decisions)
    proposed["scalability"] = _quality_key(quality)
    proposed["simulation"]["seed"] = int(seed)
    if str(platform).casefold() in {"mobile", "android", "ios"}:
        _make_mobile_safe(proposed, decisions)
    proposed = normalize_effect_properties(proposed)
    repairs = _repair_budget(proposed, quality=_quality_key(quality))
    decisions.extend(repairs)

    # Proposals cross UI/API boundaries and are ultimately JSON assets.  Make
    # the preview byte-shape match the saved readback (notably tuple curves).
    proposed = json.loads(json.dumps(proposed, sort_keys=True))
    diagnostics = [item.to_dict() for item in validate_effect_properties(proposed, platform=platform, quality=_quality_key(quality))]
    cost = estimate_effect_cost(proposed, quality=_quality_key(quality)).to_dict()
    errors = [item for item in diagnostics if item["severity"] == "error"]
    before = source or normalize_effect_properties({})
    return {
        "schema": AI_FX_PROPOSAL_SCHEMA,
        "proposal_id": str(uuid.uuid4()),
        "prompt": request,
        "platform": str(platform),
        "quality": _quality_key(quality),
        "source_fingerprint": effect_fingerprint(before) if source is not None else "",
        "preset_basis": preset,
        "properties": proposed,
        "summary": _proposal_summary(proposed, cost),
        "changes": _effect_diff(before, proposed),
        "decisions": decisions,
        "diagnostics": diagnostics,
        "cost": cost,
        "safe_to_apply": not errors and cost["status"] != "over_budget",
    }


def apply_fx_proposal(service: EffectAssetService, asset_id: str, proposal: Mapping[str, Any]) -> dict[str, Any]:
    """Atomically apply a previewed proposal, rejecting stale or unsafe edits."""
    row = deepcopy(dict(proposal or {}))
    if row.get("schema") != AI_FX_PROPOSAL_SCHEMA:
        raise ValueError("Unsupported AI FX proposal.")
    if not row.get("safe_to_apply"):
        raise ValueError("AI FX proposal did not pass validation and budget checks.")
    before = service.properties(asset_id)
    expected = str(row.get("source_fingerprint") or "")
    if expected and effect_fingerprint(before) != expected:
        raise RuntimeError("The effect changed after this preview. Generate a fresh proposal before applying it.")
    proposed = normalize_effect_properties(dict(row.get("properties") or {}))
    errors = [item for item in validate_effect_properties(proposed, platform=str(row.get("platform") or "desktop"), quality=str(row.get("quality") or "high")) if item.severity == "error"]
    if errors:
        raise ValueError("AI FX proposal is no longer valid: " + " ".join(item.message for item in errors))
    try:
        after = service.update(asset_id, proposed, replace=True)
        post_errors = [item for item in service.validate(asset_id, platform=str(row.get("platform") or "desktop"), quality=str(row.get("quality") or "high")) if item.severity == "error"]
        if post_errors:
            raise ValueError("Applied effect failed validation: " + " ".join(item.message for item in post_errors))
    except Exception:
        service.update(asset_id, before, replace=True)
        raise
    return {
        "schema": "tech_connector.ai.fx_apply_receipt.v1", "asset_id": asset_id,
        "proposal_id": str(row.get("proposal_id") or ""), "before": before,
        "before_fingerprint": effect_fingerprint(before), "after_fingerprint": effect_fingerprint(after),
        "properties": after,
    }


def undo_fx_proposal(service: EffectAssetService, asset_id: str, receipt: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(receipt or {})
    if row.get("schema") != "tech_connector.ai.fx_apply_receipt.v1" or str(row.get("asset_id")) != str(asset_id):
        raise ValueError("This undo receipt does not belong to the selected effect.")
    current = service.properties(asset_id)
    if effect_fingerprint(current) != str(row.get("after_fingerprint") or ""):
        raise RuntimeError("The effect changed after AI apply. Undo was stopped to protect the newer edits.")
    return service.update(asset_id, dict(row.get("before") or {}), replace=True)


def _select_preset(prompt: str, source: Mapping[str, Any] | None) -> str:
    for words, preset in _INTENT_PRESETS:
        if any(word in prompt for word in words):
            return preset
    current = str(dict(source or {}).get("preset") or "")
    return current if current in effect_preset_names() else "sparks"


def _is_edit_request(prompt: str) -> bool:
    return any(word in prompt for word in ("make it", "change", "adjust", "current", "existing", "this effect", "add ", "remove ", "more ", "less "))


def _quality_key(value: str) -> str:
    key = str(value or "high").casefold()
    return key if key in {"low", "medium", "high", "cinematic", "mobile"} else "high"


def _apply_prompt_modifiers(values: dict[str, Any], prompt: str, decisions: list[str]) -> None:
    duration_match = re.search(r"(?:duration|last(?:s|ing)?(?: for)?)\s*(?:of|:|=)?\s*(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?\b", prompt)
    if duration_match:
        values["duration"] = max(0.05, min(300.0, float(duration_match.group(1))))
        decisions.append(f"Set duration to {values['duration']:g} seconds.")
    if any(word in prompt for word in ("looping", "loop forever", "continuous", "ambient")):
        values["loop"] = True
        for emitter in values.get("emitters") or []: emitter["loop"] = True
        decisions.append("Enabled continuous looping.")
    if any(word in prompt for word in ("one shot", "one-shot", "single burst", "non-looping")):
        values["loop"] = False
        for emitter in values.get("emitters") or []: emitter["loop"] = False
        decisions.append("Configured a one-shot effect.")

    color = _prompt_color(prompt)
    if color:
        for emitter in values.get("emitters") or []:
            for module in emitter.get("modules") or []:
                parameters = module.get("parameters") or {}
                if module.get("type") == "initialize" and "color" in parameters:
                    parameters["color"] = list(color)
                if module.get("type") == "color_over_life" and parameters.get("colors"):
                    fade = [color[0], color[1], color[2], 0.0]
                    parameters["colors"] = [[0.0, list(color)], [1.0, fade]]
        decisions.append("Applied the requested HDR color across initialization and lifetime gradients.")

    scale = 1.0
    if any(word in prompt for word in ("huge", "massive", "intense", "dense", "more particles")): scale = 1.75
    elif any(word in prompt for word in ("subtle", "small", "gentle", "sparse", "fewer particles")): scale = 0.55
    if scale != 1.0:
        for emitter in values.get("emitters") or []:
            emitter["capacity"] = max(1, round(int(emitter.get("capacity", 1)) * scale))
            emitter["spawn_rate"] = max(0.0, float(emitter.get("spawn_rate", 0.0)) * scale)
            for burst in emitter.get("bursts") or []: burst["count"] = max(1, round(int(burst.get("count", 1)) * scale))
        decisions.append(f"Scaled particle density to {scale:g}× while retaining the graph behavior.")

    target = "gpu" if "gpu" in prompt else "cpu" if "cpu" in prompt else ""
    if target:
        for emitter in values.get("emitters") or []:
            has_cpu_only = any(module.get("type") in {"event_generator", "event_receiver", "data_channel_write"} for module in emitter.get("modules") or [])
            emitter["simulation_target"] = "cpu" if target == "gpu" and has_cpu_only else target
        decisions.append(f"Selected {target.upper()} simulation where the module stack supports it.")
    if "collision" in prompt or "bounce" in prompt:
        for emitter in values.get("emitters") or []:
            if not any(module.get("type") == "collision" for module in emitter.get("modules") or []):
                emitter.setdefault("modules", []).append({"id": f"{emitter['id']}_ai_collision", "type": "collision", "phase": "particle_update", "enabled": True, "parameters": {"response": "bounce" if "bounce" in prompt else "collide"}, "version": 1, "source_extensions": []})
        decisions.append("Added native particle collision to the emitter stacks.")


def _prompt_color(prompt: str) -> tuple[float, float, float, float] | None:
    match = re.search(r"#([0-9a-f]{6})(?:[0-9a-f]{2})?\b", prompt)
    if match:
        value = match.group(1)
        return tuple(int(value[index:index + 2], 16) / 255.0 for index in (0, 2, 4)) + (1.0,)
    return next((color for name, color in _NAMED_COLORS.items() if re.search(rf"\b{re.escape(name)}\b", prompt)), None)


def _make_mobile_safe(values: dict[str, Any], decisions: list[str]) -> None:
    changed = False
    for emitter in values.get("emitters") or []:
        emitter["capacity"] = max(1, min(int(emitter.get("capacity", 1)), 2048))
        emitter["spawn_rate"] = min(float(emitter.get("spawn_rate", 0.0)), 240.0)
        for renderer in emitter.get("renderers") or []:
            if renderer.get("type") in {"volume", "volume_sprite", "metaball"}:
                renderer["type"] = "sprite"; changed = True
    if changed:
        decisions.append("Replaced unsupported or expensive volumetric renderers with mobile-safe sprites.")
    decisions.append("Applied mobile capacity and spawn-rate ceilings.")


def _repair_budget(values: dict[str, Any], *, quality: str) -> list[str]:
    repairs: list[str] = []
    for _attempt in range(6):
        estimate = estimate_effect_cost(values, quality=quality)
        if estimate.status != "over_budget": break
        ratio = max(0.1, min(0.8, estimate.maximum_particles / max(1, estimate.estimated_live_particles) * 0.78))
        for emitter in values.get("emitters") or []:
            emitter["capacity"] = max(1, round(int(emitter.get("capacity", 1)) * ratio))
            emitter["spawn_rate"] = max(0.0, float(emitter.get("spawn_rate", 0.0)) * ratio)
            for burst in emitter.get("bursts") or []: burst["count"] = max(1, round(int(burst.get("count", 1)) * ratio))
        repairs.append(f"Reduced particle load by {round((1.0 - ratio) * 100)}% to meet the {quality} budget.")
    return repairs


def _effect_diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    keys = ("preset", "duration", "loop", "scalability", "emitters", "event_bindings", "data_channels")
    for key in keys:
        old, new = deepcopy(before.get(key)), deepcopy(after.get(key))
        if old == new: continue
        if key == "emitters":
            changes.append({"path": key, "kind": "replace", "before": len(old or []), "after": len(new or []), "detail": [str(item.get("name") or item.get("id")) for item in new or []]})
        else: changes.append({"path": key, "kind": "replace", "before": old, "after": new})
    return changes


def _proposal_summary(values: Mapping[str, Any], cost: Mapping[str, Any]) -> str:
    return (f"{len(values.get('emitters') or [])} native emitter(s), "
            f"{int(cost.get('estimated_live_particles', 0)):,} estimated live particles, "
            f"{str(cost.get('status') or 'unrated').replace('_', ' ')}.")


__all__ = [
    "AI_FX_PROPOSAL_SCHEMA", "effect_fingerprint", "propose_fx_from_prompt",
    "apply_fx_proposal", "undo_fx_proposal",
]
