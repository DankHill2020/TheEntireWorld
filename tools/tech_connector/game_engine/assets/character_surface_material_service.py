"""Production character surface profiles for skin, eyes, mouth, and hair."""

from __future__ import annotations

from copy import deepcopy
import json
import math
import re
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.authoring.facial_performance_service import evaluate_wrinkle_drivers


CHARACTER_SURFACE_SCHEMA = "tech_connector.character_surface_material_set.v1"
CHARACTER_SURFACE_BINDING_SCHEMA = "tech_connector.character_surface_bindings.v1"


CHARACTER_SURFACE_QUALITY_PROFILES: dict[str, dict[str, Any]] = {
    "cinematic": {
        "texture_limit": 8192, "subsurface": "screen_space", "eye_refraction": True,
        "wrinkle_displacement": True, "micro_normal": True, "strand_hair": True,
        "transparent_wet_surfaces": True, "maximum_distance_m": 3.0,
    },
    "high": {
        "texture_limit": 4096, "subsurface": "screen_space", "eye_refraction": True,
        "wrinkle_displacement": False, "micro_normal": True, "strand_hair": True,
        "transparent_wet_surfaces": True, "maximum_distance_m": 8.0,
    },
    "medium": {
        "texture_limit": 2048, "subsurface": "single_lobe", "eye_refraction": False,
        "wrinkle_displacement": False, "micro_normal": True, "strand_hair": False,
        "transparent_wet_surfaces": False, "maximum_distance_m": 20.0,
    },
    "low": {
        "texture_limit": 1024, "subsurface": "baked_scatter", "eye_refraction": False,
        "wrinkle_displacement": False, "micro_normal": False, "strand_hair": False,
        "transparent_wet_surfaces": False, "maximum_distance_m": 50.0,
    },
    "mobile": {
        "texture_limit": 1024, "subsurface": "single_lobe", "eye_refraction": False,
        "wrinkle_displacement": False, "micro_normal": False, "strand_hair": False,
        "transparent_wet_surfaces": False, "maximum_distance_m": 30.0,
    },
}


_CHARACTER_SURFACE_QUALITY_ALIASES = {
    "balanced": "high", "performance": "medium", "low_spec": "low",
    "retro": "low", "android": "mobile", "ios": "mobile", "web": "mobile",
}


def _character_surface_quality(value: Any) -> str:
    quality = str(value or "high").strip().casefold().replace(" ", "_")
    return _CHARACTER_SURFACE_QUALITY_ALIASES.get(quality, quality)


def resolve_character_surface_runtime_profile(
    value: Mapping[str, Any], *, distance_m: float = 0.0,
    requested_quality: str | None = None, platform: str = "desktop",
) -> dict[str, Any]:
    """Resolve an explicit, inspectable character material LOD without mutating authoring data."""

    quality = _character_surface_quality(requested_quality or value.get("quality") or "high")
    if quality not in CHARACTER_SURFACE_QUALITY_PROFILES:
        raise ValueError(f"Unknown character surface quality profile: {quality}")
    distance = float(distance_m)
    if not math.isfinite(distance) or distance < 0.0:
        raise ValueError("Character surface distance must be a finite non-negative number.")
    platform_key = str(platform).casefold()
    if platform_key in {"mobile", "android", "ios", "web"}:
        quality = "mobile"
    elif distance > 20.0:
        quality = "low"
    elif distance > 8.0 and quality in {"cinematic", "high"}:
        quality = "medium"
    elif distance > 3.0 and quality == "cinematic":
        quality = "high"
    profile = deepcopy(CHARACTER_SURFACE_QUALITY_PROFILES[quality])
    profile.update({
        "quality": quality, "platform": platform_key, "distance_m": distance,
        "fallback_active": {
            "cinematic": "full_profile", "high": "full_profile",
            "medium": "single_lobe_subsurface", "mobile": "single_lobe_subsurface",
            "low": "pbr_baked_scatter",
        }[quality],
    })
    return profile


_SURFACE_NAME_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("eye_caruncle", ("caruncle", "lacrimal", "tear_duct", "tearduct")),
    ("eye_occlusion", ("eye_occlusion", "eyeocclusion", "eye_shadow", "eyeshadow", "eye_cavity")),
    ("tearline", ("tearline", "tear_line", "wetline", "wet_line", "meniscus")),
    ("eye_cornea", ("cornea", "eye_wet", "eyewet", "eye_glass", "eyeglass", "eye")),
    ("eye_iris", ("iris", "pupil", "eye")),
    ("eye_sclera", ("sclera", "eye_white", "eyewhite", "eye")),
    ("eyelashes", ("eyelash", "eye_lash", "lashes", "lash")),
    ("eyebrows", ("eyebrow", "eye_brow", "brows", "brow")),
    ("saliva", ("saliva", "spit", "mouth_wet", "mouthwet")),
    ("gums", ("gingiva", "gums", "gum")),
    ("tongue", ("tongue",)),
    ("teeth", ("teeth", "tooth", "enamel")),
    ("hair", ("groom", "scalp_hair", "hair", "scalp")),
    ("skin", ("facial_skin", "body_skin", "skin", "face", "head", "body", "torso")),
)


def _surface_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().casefold()).strip("_")


def infer_character_surface_bindings(
    mesh_slots: Sequence[str | Mapping[str, Any]], *,
    material_set: Mapping[str, Any] | None = None,
    overrides: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Infer character material roles without silently resolving ambiguous eye or mouth slots."""

    profile = deepcopy(dict(material_set or default_character_surface_material_set()))
    profile_issues = validate_character_surface_material_set(profile)
    if any(issue["severity"] == "error" for issue in profile_issues):
        raise ValueError("Cannot bind an invalid character surface material set.")
    override_rows = {_surface_name(key): str(value) for key, value in dict(overrides or {}).items()}
    known_surfaces = {
        key for key, value in profile.items()
        if isinstance(value, Mapping) and str(value.get("shading_model") or "")
    }
    bindings: list[dict[str, Any]] = []
    for index, raw in enumerate(mesh_slots):
        row = {"slot_name": str(raw)} if isinstance(raw, str) else dict(raw)
        mesh_id = str(row.get("mesh_id") or row.get("mesh") or row.get("object") or "")
        slot_name = str(row.get("slot_name") or row.get("slot") or row.get("name") or "")
        material_name = str(row.get("material_name") or row.get("material") or "")
        binding_id = str(row.get("binding_id") or f"{mesh_id or 'mesh'}::{slot_name or material_name or index}")
        normalized = _surface_name(" ".join((mesh_id, slot_name, material_name)))
        override = next((
            override_rows[key] for key in (
                _surface_name(binding_id), _surface_name(f"{mesh_id}::{slot_name}"),
                _surface_name(slot_name), _surface_name(material_name), _surface_name(mesh_id),
            ) if key and key in override_rows
        ), "")
        candidates: list[dict[str, Any]] = []
        if override:
            if override not in known_surfaces:
                raise ValueError(f"Character surface override for {binding_id} uses unknown surface '{override}'.")
            candidates = [{"surface": override, "score": 100, "matched": ["explicit_override"]}]
        else:
            for surface, patterns in _SURFACE_NAME_PATTERNS:
                matched = [pattern for pattern in patterns if pattern in normalized]
                if matched:
                    best = max(len(pattern) for pattern in matched)
                    candidates.append({"surface": surface, "score": best, "matched": sorted(matched)})
            candidates.sort(key=lambda value: (-int(value["score"]), str(value["surface"])))
        top_score = int(candidates[0]["score"]) if candidates else -1
        winners = [value for value in candidates if int(value["score"]) == top_score]
        if override or len(winners) == 1:
            surface = str(winners[0]["surface"]); status = "mapped"
            confidence = 1.0 if override else min(0.99, 0.72 + top_score / 50.0)
            reason = "explicit override" if override else "unique semantic name match"
        elif winners:
            surface = ""; status = "needs_review"; confidence = 0.0
            reason = "multiple surface roles have equal name evidence"
        else:
            surface = ""; status = "unmapped"; confidence = 0.0
            reason = "no recognized character surface tokens"
        bindings.append({
            "binding_id": binding_id, "mesh_id": mesh_id, "slot_name": slot_name,
            "material_name": material_name, "surface": surface, "status": status,
            "confidence": confidence, "reason": reason,
            "candidates": [dict(value) for value in candidates[:5]],
        })
    mapped_surfaces = {str(row["surface"]) for row in bindings if row["status"] == "mapped"}
    required_for_full_character = {
        "skin", "eye_sclera", "eye_iris", "eye_cornea", "teeth", "tongue", "gums",
        "hair", "eyelashes", "eyebrows",
    }
    plan = {
        "schema": CHARACTER_SURFACE_BINDING_SCHEMA,
        "material_schema": str(profile.get("schema") or ""),
        "bindings": bindings,
        "mapped_surfaces": sorted(mapped_surfaces),
        "missing_recommended_surfaces": sorted(required_for_full_character - mapped_surfaces),
        "surface_material_profile": profile,
        "apply_policy": "block_ambiguous_or_invalid_then_apply_transactionally",
        "rollback_policy": "restore_previous_material_assignments",
    }
    plan["issues"] = validate_character_surface_bindings(plan)
    return plan


def validate_character_surface_bindings(plan: Mapping[str, Any]) -> list[dict[str, str]]:
    """Validate imported mesh/material assignments before a DCC or runtime mutation."""

    payload = dict(plan); issues: list[dict[str, str]] = []
    if payload.get("schema") != CHARACTER_SURFACE_BINDING_SCHEMA:
        issues.append({"severity": "error", "code": "schema", "subject": "schema"})
    profile = dict(payload.get("surface_material_profile") or {})
    known_surfaces = {
        key for key, value in profile.items()
        if isinstance(value, Mapping) and str(value.get("shading_model") or "")
    }
    identifiers: set[str] = set()
    for index, raw in enumerate(payload.get("bindings") or ()):
        if not isinstance(raw, Mapping):
            issues.append({"severity": "error", "code": "binding_type", "subject": f"bindings[{index}]"}); continue
        row = dict(raw); identifier = str(row.get("binding_id") or "")
        if not identifier or identifier in identifiers:
            issues.append({"severity": "error", "code": "duplicate_binding", "subject": f"bindings[{index}].binding_id"})
        identifiers.add(identifier)
        status = str(row.get("status") or "")
        surface = str(row.get("surface") or "")
        if status == "needs_review":
            issues.append({"severity": "error", "code": "ambiguous_surface", "subject": identifier})
        elif status == "unmapped":
            issues.append({"severity": "warning", "code": "unmapped_surface", "subject": identifier})
        elif status != "mapped":
            issues.append({"severity": "error", "code": "binding_status", "subject": identifier})
        elif surface not in known_surfaces:
            issues.append({"severity": "error", "code": "unknown_surface", "subject": identifier})
    for surface in payload.get("missing_recommended_surfaces") or ():
        issues.append({"severity": "warning", "code": "missing_recommended_surface", "subject": str(surface)})
    return issues


def compile_character_surface_bindings(plan: Mapping[str, Any]) -> bytes:
    """Compile a reviewed binding plan; ambiguous assignments are never auto-applied."""

    issues = validate_character_surface_bindings(plan)
    errors = [issue for issue in issues if issue["severity"] == "error"]
    if errors:
        raise ValueError("Invalid character surface bindings: " + ", ".join(issue["subject"] for issue in errors))
    return json.dumps(dict(plan), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


SURFACE_PRESETS = {
    "skin": "production_skin", "eye_sclera": "eye_sclera",
    "eye_iris": "eye_iris", "eye_cornea": "eye_cornea",
    "tearline": "tearline", "eye_occlusion": "eye_occlusion", "eye_caruncle": "eye_caruncle",
    "teeth": "teeth", "tongue": "tongue", "gums": "gums", "saliva": "saliva",
    "hair": "hair", "eyelashes": "eyelashes", "eyebrows": "eyebrows",
}


def default_character_surface_material_set(*, quality: str = "cinematic") -> dict[str, Any]:
    """Return editable physical profiles for the complete visible character surface."""

    quality_key = _character_surface_quality(quality)
    if quality_key not in CHARACTER_SURFACE_QUALITY_PROFILES:
        raise ValueError(f"Unknown character surface quality profile: {quality}")

    return {
        "schema": CHARACTER_SURFACE_SCHEMA,
        "quality": quality_key,
        "skin": {
            "shading_model": "subsurface_profile",
            "scatter_radius_mm": [1.2, 0.62, 0.32],
            "subsurface_color": [1.0, 0.42, 0.32],
            "subsurface_weight": 0.58,
            "melanin": 0.32, "hemoglobin": 0.46,
            "roughness": 0.46, "oil_roughness": 0.24,
            "primary_specular": 0.32, "secondary_specular": 0.14,
            "micro_normal_strength": 0.42, "detail_normal_strength": 0.68,
            "thickness_scale": 1.0, "backscatter": 0.24,
            "texture_slots": [
                "base_color", "normal", "micro_normal", "roughness", "cavity",
                "thickness", "scatter", "blood_flow", "wrinkle_normal",
                "wrinkle_roughness", "wrinkle_displacement",
            ],
        },
        "eye_sclera": {
            "shading_model": "subsurface_profile", "roughness": 0.31,
            "subsurface_weight": 0.22, "vascularity": 0.18,
            "texture_slots": ["sclera_color", "sclera_normal", "sclera_veins", "sclera_mask"],
        },
        "eye_iris": {
            "shading_model": "eye", "iris_depth_mm": 0.42,
            "pupil_radius": 0.34, "pupil_min": 0.16, "pupil_max": 0.58,
            "limbus_strength": 0.72, "iris_parallax": 0.38, "caustic_strength": 0.44,
            "texture_slots": ["iris_color", "iris_normal", "iris_height", "iris_mask"],
        },
        "eye_cornea": {
            "shading_model": "eye_cornea", "blend_mode": "translucent",
            "ior": 1.376, "roughness": 0.025, "transmission": 1.0,
            "clear_coat": 1.0, "clear_coat_roughness": 0.018,
            "cornea_bulge": 0.18, "refraction_depth_mm": 3.2,
        },
        "tearline": {
            "shading_model": "thin_translucent", "blend_mode": "translucent",
            "ior": 1.336, "roughness": 0.015, "transmission": 1.0,
            "opacity": 0.78, "meniscus_depth_mm": 0.24,
        },
        "eye_occlusion": {
            "shading_model": "pbr", "roughness": 0.82,
            "occlusion_strength": 0.68, "shadow_softness": 0.42,
            "texture_slots": ["occlusion_mask", "contact_shadow_mask"],
        },
        "eye_caruncle": {
            "shading_model": "subsurface_profile", "roughness": 0.22,
            "subsurface_weight": 0.34, "wetness": 0.72,
            "clear_coat": 0.48, "clear_coat_roughness": 0.06,
            "texture_slots": ["caruncle_color", "caruncle_normal", "caruncle_roughness"],
        },
        "teeth": {
            "shading_model": "subsurface_profile", "roughness": 0.28,
            "subsurface_weight": 0.18, "enamel_ior": 1.63,
            "clear_coat": 0.28, "clear_coat_roughness": 0.10,
            "dentin_color": [0.92, 0.78, 0.54], "texture_slots": ["teeth_color", "teeth_normal", "teeth_roughness"],
        },
        "tongue": {
            "shading_model": "subsurface_profile", "roughness": 0.38,
            "subsurface_weight": 0.42, "wetness": 0.62,
            "clear_coat": 0.55, "clear_coat_roughness": 0.08,
            "texture_slots": ["tongue_color", "tongue_normal", "tongue_roughness", "tongue_cavity"],
        },
        "gums": {
            "shading_model": "subsurface_profile", "roughness": 0.34,
            "subsurface_weight": 0.38, "wetness": 0.58,
            "clear_coat": 0.42, "clear_coat_roughness": 0.09,
            "texture_slots": ["gums_color", "gums_normal", "gums_roughness", "gums_cavity"],
        },
        "saliva": {
            "shading_model": "thin_translucent", "blend_mode": "translucent",
            "ior": 1.336, "roughness": 0.012, "transmission": 1.0,
            "opacity": 0.62, "film_thickness_mm": 0.12,
        },
        "hair": {
            "shading_model": "hair", "roughness": 0.36, "melanin": 0.44,
            "dual_scattering": 0.62, "longitudinal_roughness": 0.28,
            "azimuthal_roughness": 0.42, "anisotropy": 0.72,
            "sheen": 0.38, "transmission": 0.16,
        },
        "eyelashes": {
            "shading_model": "hair", "blend_mode": "masked", "roughness": 0.40,
            "melanin": 0.72, "anisotropy": 0.68, "transmission": 0.12,
            "opacity_clip": 0.32, "two_sided": True,
        },
        "eyebrows": {
            "shading_model": "hair", "blend_mode": "masked", "roughness": 0.44,
            "melanin": 0.62, "anisotropy": 0.64, "transmission": 0.10,
            "opacity_clip": 0.28, "two_sided": True,
        },
        "runtime": {
            "wrinkle_blend": "region_max_with_crossfade",
            "eye_refraction": True, "dual_lobe_skin_specular": True,
            "screen_space_subsurface": True, "transmission": True,
            "fallback_order": ["full_profile", "single_lobe_subsurface", "pbr_baked_scatter"],
            "quality_profile": deepcopy(CHARACTER_SURFACE_QUALITY_PROFILES[quality_key]),
        },
    }


def validate_character_surface_material_set(value: Mapping[str, Any]) -> list[dict[str, str]]:
    payload = dict(value)
    issues: list[dict[str, str]] = []
    required = {
        "skin", "eye_sclera", "eye_iris", "eye_cornea", "tearline", "eye_occlusion", "eye_caruncle",
        "teeth", "tongue", "gums", "saliva", "hair", "eyelashes", "eyebrows",
    }
    for missing in sorted(required - set(payload)):
        issues.append({"severity": "error", "code": "missing_surface", "subject": missing})
    unit_parameters = {
        "roughness", "subsurface_weight", "transmission", "clear_coat", "clear_coat_roughness",
        "opacity", "melanin", "hemoglobin", "wetness", "anisotropy", "primary_specular",
        "secondary_specular", "micro_normal_strength", "detail_normal_strength", "backscatter",
        "vascularity", "limbus_strength", "iris_parallax", "caustic_strength", "dual_scattering",
        "longitudinal_roughness", "azimuthal_roughness", "sheen",
    }
    for surface in sorted(required & set(payload)):
        row = dict(payload.get(surface) or {})
        if not str(row.get("shading_model") or ""):
            issues.append({"severity": "error", "code": "missing_shading_model", "subject": surface})
        for key, raw in row.items():
            if key in unit_parameters:
                try:
                    number = float(raw)
                except (TypeError, ValueError):
                    number = float("nan")
                if not math.isfinite(number) or not 0.0 <= number <= 1.0:
                    issues.append({"severity": "error", "code": "invalid_unit_parameter", "subject": f"{surface}.{key}"})
        if "ior" in row or "enamel_ior" in row:
            key = "ior" if "ior" in row else "enamel_ior"
            try: ior = float(row[key])
            except (TypeError, ValueError): ior = float("nan")
            if not math.isfinite(ior) or not 1.0 <= ior <= 2.5:
                issues.append({"severity": "error", "code": "invalid_index_of_refraction", "subject": f"{surface}.{key}"})
        if "texture_slots" in row and not isinstance(row.get("texture_slots"), (list, tuple)):
            issues.append({"severity": "error", "code": "invalid_texture_slots", "subject": f"{surface}.texture_slots"})
    iris = dict(payload.get("eye_iris") or {})
    try:
        pupil_min = float(iris.get("pupil_min", 0.0)); pupil = float(iris.get("pupil_radius", 0.0)); pupil_max = float(iris.get("pupil_max", 0.0))
    except (TypeError, ValueError):
        pupil_min = pupil = pupil_max = float("nan")
    if not 0.0 < pupil_min <= pupil <= pupil_max <= 1.0:
        issues.append({"severity": "error", "code": "invalid_pupil_range", "subject": "eye_iris"})
    try:
        scatter = tuple(float(component) for component in dict(payload.get("skin") or {}).get("scatter_radius_mm") or ())
    except (TypeError, ValueError):
        scatter = ()
    if len(scatter) != 3 or not all(math.isfinite(component) and component > 0.0 for component in scatter):
        issues.append({"severity": "error", "code": "invalid_scatter_radius", "subject": "skin.scatter_radius_mm"})
    for surface in ("eye_cornea", "tearline", "saliva"):
        row = dict(payload.get(surface) or {})
        try: transmission = float(row.get("transmission", 0.0) or 0.0)
        except (TypeError, ValueError): transmission = float("nan")
        if row.get("blend_mode") != "translucent" or not math.isfinite(transmission) or transmission <= 0.0:
            issues.append({"severity": "error", "code": "invalid_translucent_optics", "subject": surface})
    fallback_order = dict(payload.get("runtime") or {}).get("fallback_order")
    if not isinstance(fallback_order, (list, tuple)) or not fallback_order:
        issues.append({"severity": "error", "code": "missing_runtime_fallback", "subject": "runtime.fallback_order"})
    quality = _character_surface_quality(payload.get("quality") or "")
    if quality not in CHARACTER_SURFACE_QUALITY_PROFILES:
        issues.append({"severity": "error", "code": "invalid_quality_profile", "subject": "quality"})
    quality_profile = dict(dict(payload.get("runtime") or {}).get("quality_profile") or {})
    if quality in CHARACTER_SURFACE_QUALITY_PROFILES and not quality_profile:
        issues.append({"severity": "warning", "code": "missing_quality_profile", "subject": "runtime.quality_profile"})
    return issues


def evaluate_eye_pupil_adaptation(
    iris_profile: Mapping[str, Any], *, scene_luminance_lux: float,
    focus_distance_m: float | None = None, previous_pupil_radius: float | None = None,
    delta_seconds: float = 1.0 / 60.0,
) -> dict[str, Any]:
    """Evaluate bounded light and near-focus pupil adaptation with temporal response."""

    luminance = float(scene_luminance_lux); delta = float(delta_seconds)
    if not math.isfinite(luminance) or luminance < 0.0:
        raise ValueError("Scene luminance must be a finite non-negative lux value.")
    if not math.isfinite(delta) or delta < 0.0 or delta > 10.0:
        raise ValueError("Pupil adaptation delta must be finite and between zero and ten seconds.")
    minimum = float(iris_profile["pupil_min"]); maximum = float(iris_profile["pupil_max"])
    log_luminance = math.log10(max(0.01, luminance))
    darkness = 1.0 - max(0.0, min(1.0, (log_luminance + 2.0) / 6.0))
    target = minimum + (maximum - minimum) * darkness
    near_focus = False
    if focus_distance_m is not None:
        distance = float(focus_distance_m)
        if not math.isfinite(distance) or distance <= 0.0:
            raise ValueError("Eye focus distance must be finite and greater than zero.")
        near_focus = distance < 0.75
        accommodation = max(0.0, min(1.0, (0.75 - distance) / 0.65))
        target = max(minimum, target - (maximum - minimum) * 0.12 * accommodation)
    previous = float(previous_pupil_radius) if previous_pupil_radius is not None else target
    if not math.isfinite(previous):
        raise ValueError("Previous pupil radius must be finite.")
    previous = max(minimum, min(maximum, previous))
    response_rate = 1.8 if target < previous else 0.62
    alpha = 1.0 - math.exp(-response_rate * delta)
    radius = previous + (target - previous) * alpha
    return {
        "schema": CHARACTER_SURFACE_SCHEMA + ".pupil_adaptation",
        "pupil_radius": max(minimum, min(maximum, radius)),
        "target_pupil_radius": target, "previous_pupil_radius": previous,
        "scene_luminance_lux": luminance, "focus_distance_m": focus_distance_m,
        "near_focus": near_focus, "response_rate": response_rate,
        "converged": abs(radius - target) < 1.0e-4,
    }


def evaluate_character_surface_materials(
    material_set: Mapping[str, Any], controls: Mapping[str, float], *,
    pupil_response: float = 0.5, skin_flush: float = 0.0, eye_wetness: float = 1.0,
    skin_moisture: float = 0.0, scene_luminance_lux: float | None = None,
    focus_distance_m: float | None = None, previous_pupil_radius: float | None = None,
    delta_seconds: float = 1.0 / 60.0,
) -> dict[str, Any]:
    """Resolve facial animation into wrinkle, blood-flow, pupil, and wet-surface parameters."""

    if any(issue["severity"] == "error" for issue in validate_character_surface_material_set(material_set)):
        raise ValueError("Character surface material set is invalid.")
    wrinkles = evaluate_wrinkle_drivers(controls)
    def unit_value(raw: Any, label: str) -> float:
        number = float(raw)
        if not math.isfinite(number):
            raise ValueError(f"{label} must be finite.")
        return max(0.0, min(1.0, number))

    pupil_response = unit_value(pupil_response, "Pupil response")
    skin_flush = unit_value(skin_flush, "Skin flush")
    eye_wetness = unit_value(eye_wetness, "Eye wetness")
    skin_moisture = unit_value(skin_moisture, "Skin moisture")
    iris = dict(material_set["eye_iris"])
    adaptation = None
    if scene_luminance_lux is not None:
        adaptation = evaluate_eye_pupil_adaptation(
            iris, scene_luminance_lux=scene_luminance_lux,
            focus_distance_m=focus_distance_m, previous_pupil_radius=previous_pupil_radius,
            delta_seconds=delta_seconds,
        )
        pupil = float(adaptation["pupil_radius"])
    else:
        pupil = float(iris["pupil_min"]) + (float(iris["pupil_max"]) - float(iris["pupil_min"])) * pupil_response
    blink = max(
        unit_value(controls.get("blink_L", 0.0), "Left blink"),
        unit_value(controls.get("blink_R", 0.0), "Right blink"),
    )
    effective_eye_wetness = min(1.0, eye_wetness + blink * 0.08)
    mouth_opening = max(
        unit_value(controls.get("jaw_open", 0.0), "Jaw opening"),
        unit_value(controls.get("lips_part", 0.0), "Lip separation"),
    )
    tongue_extension = unit_value(controls.get("tongue_out", 0.0), "Tongue extension")
    mouth_exposure = max(mouth_opening, tongue_extension)
    skin = dict(material_set["skin"])
    return {
        "schema": CHARACTER_SURFACE_SCHEMA + ".evaluation",
        "skin": {
            "wrinkle_regions": wrinkles,
            "blood_flow": skin_flush,
            "subsurface_weight": max(0.0, min(1.0, float(skin["subsurface_weight"]) + skin_flush * 0.08)),
            "oil_roughness": max(0.04, float(skin["oil_roughness"]) * (1.0 - skin_moisture * 0.55)),
            "primary_specular": min(1.0, float(skin["primary_specular"]) + skin_moisture * 0.12),
            "secondary_specular": min(1.0, float(skin["secondary_specular"]) + skin_moisture * 0.08),
            "moisture": skin_moisture,
        },
        "eyes": {
            "pupil_radius": pupil,
            "pupil_adaptation": adaptation,
            "cornea_roughness": min(0.15, float(material_set["eye_cornea"]["roughness"]) + (1.0 - effective_eye_wetness) * 0.08),
            "tearline_opacity": float(material_set["tearline"]["opacity"]) * effective_eye_wetness * (1.0 - blink * 0.35),
            "wetness": effective_eye_wetness,
            "tear_film_replenishment": blink * 0.08,
            "occlusion_strength": float(material_set["eye_occlusion"]["occlusion_strength"]),
            "caruncle_wetness": float(material_set["eye_caruncle"]["wetness"]) * effective_eye_wetness,
        },
        "mouth": {
            "tongue_wetness": max(0.0, min(1.0,
                float(material_set["tongue"]["wetness"]) * (1.0 - tongue_extension * 0.18)
                + mouth_opening * 0.04)),
            "teeth_roughness": min(1.0, float(material_set["teeth"]["roughness"]) + mouth_exposure * 0.035),
            "gum_wetness": max(0.0, min(1.0,
                float(material_set["gums"]["wetness"]) * (1.0 - mouth_exposure * 0.06))),
            "saliva_opacity": min(1.0, float(material_set["saliva"]["opacity"]) * (1.0 + mouth_exposure * 0.10)),
            "saliva_stretch": max(mouth_opening * 0.75, tongue_extension),
            "exposure": mouth_exposure,
        },
    }


def compile_character_surface_material_set(
    value: Mapping[str, Any], *, platform: str = "desktop", quality: str = "high",
) -> bytes:
    issues = validate_character_surface_material_set(value)
    errors = [issue for issue in issues if issue["severity"] == "error"]
    if errors:
        raise ValueError("Invalid character surface material set: " + ", ".join(issue["subject"] for issue in errors))
    payload = deepcopy(dict(value))
    runtime_profile = resolve_character_surface_runtime_profile(
        payload, requested_quality=quality, platform=platform,
    )
    payload["compiled_platform"] = str(platform); payload["compiled_quality"] = runtime_profile["quality"]
    payload["runtime"] = dict(payload.get("runtime") or {})
    payload["runtime"].update(runtime_profile)
    payload["runtime"]["screen_space_subsurface"] = runtime_profile["subsurface"] == "screen_space"
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


__all__ = [
    "CHARACTER_SURFACE_BINDING_SCHEMA", "CHARACTER_SURFACE_QUALITY_PROFILES", "CHARACTER_SURFACE_SCHEMA",
    "compile_character_surface_bindings", "compile_character_surface_material_set",
    "evaluate_eye_pupil_adaptation",
    "default_character_surface_material_set", "evaluate_character_surface_materials",
    "infer_character_surface_bindings", "validate_character_surface_bindings",
    "resolve_character_surface_runtime_profile", "validate_character_surface_material_set",
]
