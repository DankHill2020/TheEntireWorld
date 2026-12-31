"""Production material, instance, shader, and texture integration services."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
from typing import Any, Iterable, Mapping

from ..rendering.material_animation import normalize_animation
from ..rendering.material_layers import LAYER_KEYS, compiled_layers
from ..rendering.surface_authoring import ELEMENT_CONTROLS, ELEMENT_FAMILIES
from ..rendering.surface_authoring import SURFACE_PRESETS, linear_rgb, normalized_detail, surface_record_type
from .asset_metadata_service import _write_asset_json
from .asset_database_service import AssetDatabase, AssetRecord, DerivedArtifact
from .asset_operations_service import AssetOperationsService


MATERIAL_SCHEMA = "tech_connector.asset.material.v2"
MATERIAL_RUNTIME_SCHEMA = "tech_connector.runtime.material.v1"
MATERIAL_DOMAINS = ("surface", "decal", "post_process", "ui", "volume")
MATERIAL_BLEND_MODES = ("opaque", "masked", "translucent", "additive", "modulate")
MATERIAL_SHADING_MODELS = (
    "pbr", "unlit", "subsurface", "subsurface_profile", "eye", "eye_cornea",
    "clear_coat", "cloth", "hair", "thin_translucent",
)
COLOR_TEXTURE_SLOTS = frozenset({"base_color", "emissive", "subsurface_color"})
DATA_TEXTURE_SLOTS = frozenset({"normal", "roughness", "metalness", "ambient_occlusion", "opacity", "height", "mask"})
TEXTURE_BINDING_TYPES = frozenset({
    "tc.texture", "tc.image_project", "tc.video", "tc.texture_2d", "tc.texture_cube",
    "tc.texture_array", "tc.volume_texture", "tc.virtual_texture", "tc.render_target",
    "tc.texture_atlas", "tc.channel_pack", "tc.color_lut", "tc.environment_hdri",
})

NODE_COSTS: dict[str, tuple[int, int]] = {
    "constant": (0, 0), "parameter": (0, 0), "uv": (0, 0), "vertex_color": (0, 0),
    "sample_texture": (4, 1), "sample_normal": (5, 1), "virtual_texture": (6, 1),
    "add": (1, 0), "subtract": (1, 0), "multiply": (1, 0), "divide": (4, 0),
    "lerp": (2, 0), "clamp": (1, 0), "saturate": (1, 0), "one_minus": (1, 0),
    "dot": (2, 0), "cross": (3, 0), "normalize": (4, 0), "fresnel": (5, 0),
    "power": (6, 0), "sine": (5, 0), "noise": (18, 0), "parallax": (24, 2),
    "static_switch": (0, 0), "material_function": (4, 0), "surface_output": (0, 0),
    "shader_output": (0, 0), "attribute": (0, 0), "math": (2, 0), "vector_math": (3, 0),
}

PLATFORM_PREVIEW_FALLBACKS: dict[str, frozenset[str]] = {
    "mobile": frozenset({"virtual_texture"}),
    "android": frozenset({"virtual_texture"}),
    "ios": frozenset({"virtual_texture"}),
    "web": frozenset({"virtual_texture", "parallax"}),
}


def shader_backend_capabilities() -> dict[str, Any]:
    """Report native shader tools honestly; portable IR remains available everywhere."""
    tools = {
        "directx_dxc": shutil.which("dxc") or "",
        "vulkan_glslang": shutil.which("glslangValidator") or "",
        "spirv_cross": shutil.which("spirv-cross") or "",
        "metal_xcrun": shutil.which("xcrun") or "",
    }
    return {
        "portable_ir": True,
        "native_compilers": tools,
        "native_compilation_available": any(tools.values()),
        "fallback": "portable_runtime_ir",
    }


@dataclass(frozen=True)
class MaterialIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MaterialResolution:
    asset_id: str
    source_type: str
    root_material_id: str
    inheritance_chain: tuple[str, ...]
    properties: dict[str, Any]
    overrides: dict[str, Any]
    dependencies: tuple[str, ...]
    permutation_key: str
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id, "source_type": self.source_type,
            "root_material_id": self.root_material_id,
            "inheritance_chain": list(self.inheritance_chain),
            "properties": deepcopy(self.properties), "overrides": deepcopy(self.overrides),
            "dependencies": list(self.dependencies), "permutation_key": self.permutation_key,
            "fingerprint": self.fingerprint,
        }


class MaterialService:
    """Shared source of truth for material UI, automation, validation, and cooking."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create_material(
        self, name: str, *, domain: str = "", shading_model: str = "",
        blend_mode: str = "", preset: str = "default_lit",
        folder: str | Path = "Assets/Materials",
    ):
        properties = material_preset(preset)
        receipt = self.operations.create_asset("tc.material", name, folder=folder)
        if domain: properties["domain"] = str(domain)
        if shading_model: properties["shading_model"] = str(shading_model)
        if blend_mode: properties["blend_mode"] = str(blend_mode)
        self._save(receipt.asset_id, properties)
        return receipt

    def create_instance(
        self, name: str, parent_material_id: str, *, overrides: Mapping[str, Any] | None = None,
        static_switch_overrides: Mapping[str, bool] | None = None,
        folder: str | Path = "Assets/Materials/Instances",
    ):
        self.resolve(parent_material_id)
        receipt = self.operations.create_asset("tc.material_instance", name, folder=folder)
        self._save(receipt.asset_id, {
            "material_version": 2, "parent_material_id": str(parent_material_id),
            "overrides": deepcopy(dict(overrides or {})),
            "static_switch_overrides": {str(key): bool(value) for key, value in dict(static_switch_overrides or {}).items()},
            "parameter_groups": {}, "platform_overrides": {},
        })
        return receipt

    def update_properties(
        self, asset_id: str, values: Mapping[str, Any], *, replace: bool = False,
    ) -> dict[str, Any]:
        record, authored = self._load(asset_id)
        properties = {} if replace else authored
        changes = deepcopy(dict(values or {}))
        if not replace and isinstance(changes.get("surface_detail"), Mapping):
            previous = dict(properties.get("surface_detail") or {})
            if changes["surface_detail"].get("family", previous.get("family")) not in ELEMENT_FAMILIES:
                for key in ELEMENT_CONTROLS:
                    previous.pop(key, None)
            changes["surface_detail"] = {**previous, **changes["surface_detail"]}
        properties.update(changes)
        self._save(asset_id, properties, original=record)
        _record, saved = self._load(asset_id)
        return saved

    def apply_preset(self, asset_id: str, preset: str) -> MaterialResolution:
        record, authored = self._load(asset_id)
        if record.asset_type != "tc.material":
            raise ValueError(f"Asset is not a Material: {asset_id}")
        # A preset owns the finish, never the artist's graph, painted inputs or custom metadata.
        properties = material_preset(preset)
        for key, value in authored.items():
            if (key.startswith("preview_") or key in {"parameters", "parameter_groups", "texture_bindings",
                    "graph", "static_switches", "platform_overrides"} or
                    (key not in properties and key != "surface_detail")):
                properties[key] = value
        self._save(asset_id, properties, original=record)
        return self.resolve(asset_id)

    def resolve(self, asset_id: str) -> MaterialResolution:
        return self._resolve(str(asset_id), ())

    def set_instance_overrides(
        self, asset_id: str, overrides: Mapping[str, Any], *, replace: bool = False,
        static_switches: Mapping[str, bool] | None = None,
    ) -> MaterialResolution:
        record, properties = self._load(asset_id)
        if record.asset_type != "tc.material_instance":
            raise ValueError(f"Asset is not a Material Instance: {asset_id}")
        values = {} if replace else dict(properties.get("overrides") or {})
        values.update(deepcopy(dict(overrides or {})))
        properties["overrides"] = values
        if static_switches is not None:
            switches = {} if replace else dict(properties.get("static_switch_overrides") or {})
            switches.update({str(key): bool(value) for key, value in static_switches.items()})
            properties["static_switch_overrides"] = switches
        self._save(asset_id, properties, original=record)
        return self.resolve(asset_id)

    def revert_instance_overrides(self, asset_id: str, names: Iterable[str] = ()) -> MaterialResolution:
        record, properties = self._load(asset_id)
        selected = {str(value) for value in names}
        properties["overrides"] = {
            key: value for key, value in dict(properties.get("overrides") or {}).items()
            if selected and key not in selected
        }
        properties["static_switch_overrides"] = {
            key: value for key, value in dict(properties.get("static_switch_overrides") or {}).items()
            if selected and key not in selected
        }
        self._save(asset_id, properties, original=record)
        return self.resolve(asset_id)

    def assign_texture(
        self, material_asset_id: str, slot: str, texture_asset_id: str, *,
        channel: str = "rgba", color_space: str = "auto", sampler: str = "linear_wrap", uv_set: int = 0,
    ) -> MaterialResolution:
        texture = self.database.asset(texture_asset_id)
        if texture is None or texture.asset_type not in TEXTURE_BINDING_TYPES:
            raise ValueError(f"Texture binding requires a supported texture-like asset: {texture_asset_id}")
        record, properties = self._load(material_asset_id)
        key = "overrides" if record.asset_type == "tc.material_instance" else "texture_bindings"
        bindings = dict(properties.get(key) or {})
        binding = {
            "asset_id": str(texture_asset_id), "channel": str(channel),
            "color_space": _expected_color_space(slot) if color_space == "auto" else str(color_space),
            "sampler": str(sampler), "uv_set": max(0, int(uv_set)),
        }
        if key == "overrides":
            bindings[f"texture_bindings.{slot}"] = binding
        else:
            bindings[str(slot)] = binding
        properties[key] = bindings
        self._save(material_asset_id, properties, original=record)
        return self.resolve(material_asset_id)

    def validate(self, asset_id: str, *, platform: str = "desktop") -> tuple[MaterialIssue, ...]:
        try:
            resolution = self.resolve(asset_id)
        except (KeyError, ValueError) as exc:
            return (MaterialIssue("error", "invalid_material", str(exc), fix="Repair the parent chain or recreate the asset."),)
        properties = resolution.properties
        issues: list[MaterialIssue] = []
        domain = str(properties.get("domain") or "surface")
        shading = str(properties.get("shading_model") or "pbr")
        blend = str(properties.get("blend_mode") or "opaque")
        if "surface_detail" in properties:
            try:
                normalized_detail(properties["surface_detail"])
                if domain != "surface":
                    raise ValueError("Surface details require the surface domain.")
            except ValueError as exc:
                issues.append(MaterialIssue("error", "invalid_surface_detail", str(exc), "surface_detail"))
        if "material_layers" in properties:
            try:
                _check_layer_programs(properties)
            except ValueError as exc:
                issues.append(MaterialIssue("error", "invalid_material_layers", str(exc), "material_layers"))
        if "material_animation" in properties:
            try:
                normalize_animation(properties["material_animation"], properties)
            except ValueError as exc:
                issues.append(MaterialIssue("error", "invalid_material_animation", str(exc), "material_animation"))
        if domain not in MATERIAL_DOMAINS:
            issues.append(MaterialIssue("error", "invalid_domain", f"Unsupported material domain: {domain}", "domain", f"Choose one of: {', '.join(MATERIAL_DOMAINS)}."))
        if shading not in MATERIAL_SHADING_MODELS:
            issues.append(MaterialIssue("error", "invalid_shading_model", f"Unsupported shading model: {shading}", "shading_model", f"Choose one of: {', '.join(MATERIAL_SHADING_MODELS)}."))
        if blend not in MATERIAL_BLEND_MODES:
            issues.append(MaterialIssue("error", "invalid_blend_mode", f"Unsupported blend mode: {blend}", "blend_mode", f"Choose one of: {', '.join(MATERIAL_BLEND_MODES)}."))
        if domain == "post_process" and shading != "unlit":
            issues.append(MaterialIssue("error", "post_process_lit", "Post-process materials must use the Unlit shading model.", "shading_model", "Set Shading Model to unlit."))
        if blend == "masked" and not 0.0 <= float(properties.get("opacity_mask_clip", 0.333)) <= 1.0:
            issues.append(MaterialIssue("error", "invalid_mask_clip", "Opacity Mask Clip must be between 0 and 1.", "opacity_mask_clip", "Clamp the value to the 0–1 range."))
        for field_name in (
            "roughness", "metalness", "clear_coat", "clear_coat_roughness",
            "subsurface_weight", "sheen", "transmission", "micro_normal_strength",
            "detail_normal_strength", "melanin", "hemoglobin", "vascularity",
            "pupil_radius", "limbus_strength", "iris_parallax", "caustic_strength",
            "dual_scattering", "longitudinal_roughness", "azimuthal_roughness", "wetness",
        ):
            try:
                surface_value = float(properties.get(field_name, 0.0))
            except (TypeError, ValueError):
                surface_value = float("nan")
            if not math.isfinite(surface_value) or not 0.0 <= surface_value <= 1.0:
                issues.append(MaterialIssue(
                    "error", "invalid_surface_parameter",
                    f"{field_name.replace('_', ' ').title()} must be a finite value between 0 and 1.",
                    field_name, "Clamp the value to the 0–1 range.",
                ))
        try:
            ior = float(properties.get("ior", 1.5))
        except (TypeError, ValueError):
            ior = float("nan")
        if not 1.0 <= ior <= 2.5:
            issues.append(MaterialIssue(
                "error", "invalid_ior", "Index of refraction must be between 1 and 2.5.",
                "ior", "Choose an index in the runtime range.",
            ))
        try:
            anisotropy = float(properties.get("anisotropy", 0.0))
        except (TypeError, ValueError):
            anisotropy = float("nan")
        if not math.isfinite(anisotropy) or not -1.0 <= anisotropy <= 1.0:
            issues.append(MaterialIssue(
                "error", "invalid_anisotropy", "Anisotropy must be a finite value between -1 and 1.",
                "anisotropy", "Clamp the value to the -1–1 range.",
            ))
        for slot, binding in dict(properties.get("texture_bindings") or {}).items():
            if not isinstance(binding, Mapping):
                issues.append(MaterialIssue("error", "invalid_texture_binding", f"Texture binding {slot} must be an object.", str(slot)))
                continue
            texture_id = str(binding.get("asset_id") or "")
            texture = self.database.asset(texture_id)
            if texture is None:
                issues.append(MaterialIssue("error", "missing_texture", f"Texture is unavailable: {texture_id}", str(slot), "Choose a registered texture asset."))
            expected = _expected_color_space(str(slot))
            actual = str(binding.get("color_space") or expected)
            if actual != expected:
                issues.append(MaterialIssue("warning", "texture_color_space", f"{slot} expects {expected}, not {actual}.", str(slot), f"Set Color Space to {expected}."))
        graph = dict(properties.get("graph") or {})
        graph_issues, stats = analyze_material_graph(graph, platform=platform)
        issues.extend(graph_issues)
        if stats["estimated_alu"] > (96 if platform in {"mobile", "android", "ios"} else 256):
            issues.append(MaterialIssue("warning", "shader_cost", f"Estimated shader ALU cost is {stats['estimated_alu']} instructions.", "graph", "Use static switches, bake procedural branches, or simplify expensive nodes."))
        if stats["texture_samples"] > (8 if platform in {"mobile", "android", "ios"} else 16):
            issues.append(MaterialIssue("warning", "texture_sample_cost", f"Shader uses {stats['texture_samples']} texture samples.", "graph", "Pack compatible data maps or reuse texture samples."))
        return tuple(issues)

    def compile(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        resolution = self.resolve(asset_id)
        errors = [item.message for item in self.validate(asset_id, platform=platform) if item.severity == "error"]
        if errors:
            raise ValueError("; ".join(errors))
        payload = compile_material_payload(resolution, platform=platform, quality=quality)
        return self.database.store_derived(
            asset_id, f"material_runtime:{platform}:{quality}", payload,
            metadata={"platform": platform, "quality": quality, "permutation_key": resolution.permutation_key,
                      "fingerprint": resolution.fingerprint}, extension=".tcmaterialbin",
        )

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record, properties = self._load(asset_id)
        self._save(asset_id, properties, original=record)
        return self.database.dependency_edges(asset_id)

    def _resolve(self, asset_id: str, stack: tuple[str, ...]) -> MaterialResolution:
        if asset_id in stack:
            raise ValueError(f"Material inheritance cycle detected: {' -> '.join((*stack, asset_id))}")
        record, authored = self._load(asset_id)
        if record.asset_type == "tc.material":
            properties = _normalize_material(authored)
            chain, root, overrides = (asset_id,), asset_id, {}
        elif record.asset_type == "tc.material_instance":
            parent_id = str(authored.get("parent_material_id") or authored.get("parent") or "")
            if not parent_id:
                raise ValueError(f"Material Instance has no parent: {asset_id}")
            parent = self._resolve(parent_id, (*stack, asset_id))
            properties = deepcopy(parent.properties)
            overrides = deepcopy(dict(authored.get("overrides") or {}))
            for path, value in overrides.items():
                _set_dotted(properties, str(path), deepcopy(value))
            switches = dict(properties.get("static_switches") or {})
            switches.update({str(key): bool(value) for key, value in dict(authored.get("static_switch_overrides") or {}).items()})
            properties["static_switches"] = switches
            platform_values = dict(properties.get("platform_overrides") or {})
            platform_values.update(deepcopy(dict(authored.get("platform_overrides") or {})))
            properties["platform_overrides"] = platform_values
            chain, root = (*parent.inheritance_chain, asset_id), parent.root_material_id
        else:
            raise ValueError(f"Asset is not a Material or Material Instance: {asset_id}")
        dependencies = tuple(sorted(set(self.database.dependencies(asset_id)) | set(chain[:-1]) | _material_references(properties)))
        permutation = {"static_switches": properties.get("static_switches", {}),
                       "platform_overrides": properties.get("platform_overrides", {})}
        if "surface_detail" in properties:
            permutation["surface_detail"] = True
            if isinstance(properties["surface_detail"], Mapping):
                if surface_record_type(properties["surface_detail"].get("family")) == "SURFACE_V2":
                    permutation["surface_version"] = 2
        permutation_key = _fingerprint(permutation)[:20]
        fingerprint = _fingerprint({"properties": properties, "chain": chain, "permutation_key": permutation_key})
        return MaterialResolution(asset_id, record.asset_type, root, chain, properties, overrides, dependencies, permutation_key, fingerprint)

    def _load(self, asset_id: str):
        record = self.database.asset(asset_id)
        if record is None:
            raise KeyError(f"Unknown material asset: {asset_id}")
        if record.asset_type not in {"tc.material", "tc.material_instance"}:
            raise ValueError(f"Asset is not a Material or Material Instance: {asset_id}")
        try:
            source = record.source_path.read_bytes()
            if hashlib.sha256(source).hexdigest() != record.content_hash:
                raise ValueError("The material changed on disk. Refresh the asset before continuing.")
            payload = json.loads(source)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Material source is unreadable: {record.source_path}") from exc
        return record, deepcopy(dict(payload.get("properties") or {}))

    def _save(
        self, asset_id: str, properties: Mapping[str, Any], *, original: AssetRecord | None = None,
    ) -> None:
        record = original or self.database.asset(asset_id)
        if record is None or record.asset_id != asset_id:
            raise KeyError(f"Unknown material asset: {asset_id}")
        clean = _normalize_material(properties) if record.asset_type == "tc.material" else deepcopy(dict(properties))
        if "surface_detail" in clean:
            normalized_detail(clean["surface_detail"])
        if "material_animation" in clean:
            clean["material_animation"] = normalize_animation(clean["material_animation"], clean)
        if "material_layers" in clean:
            _check_layer_programs(clean)
        if record.asset_type == "tc.material_instance" and clean.get("overrides"):
            parent = self.resolve(clean["parent_material_id"]).properties
            if any(k in parent for k in (*LAYER_KEYS, "material_animation")) or any(
                k.split(".", 1)[0] in (*LAYER_KEYS, "material_animation") for k in clean["overrides"]
            ):
                merged = deepcopy(parent)
                for name, override in clean["overrides"].items():
                    _set_dotted(merged, name, override)
                material_finish(merged)
                _check_layer_programs(merged)
        clean["material_version"] = 2
        # First creation sets the schema. Editing a parameter must not migrate
        # the document or overwrite changes made since the original read.
        self.database.write_properties(record, clean, schema=MATERIAL_SCHEMA if original is None else None)
        refs = _material_references(clean)
        parent = str(clean.get("parent_material_id") or clean.get("parent") or "")
        edges = [(value, "parent_material" if value == parent else "material_resource") for value in sorted(refs | ({parent} if parent else set())) if self.database.asset(value) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id,
                                     metadata=record.metadata, dependencies=edges)


# Shared by the material editor, headless API, and template authoring. Values
# are artistic starting points in sRGB, not measured reflectance spectra.
HARD_SURFACE_PRESETS = {
    "car_paint": {
        "shading_model": "clear_coat", "base_color": "#235b95",
        "roughness": 0.34, "metalness": 0.38, "clear_coat": 1.0,
        "clear_coat_roughness": 0.16,
    },
    "tinted_glass": {
        "shading_model": "thin_translucent", "blend_mode": "translucent",
        "base_color": "#23303c", "roughness": 0.115, "metalness": 0.0,
        "transmission": 0.65, "opacity": 0.2, "ior": 1.52,
    },
    "brushed_aluminum": {
        "base_color": "#f5f6f7", "roughness": 0.35, "metalness": 1.0, "anisotropy": 0.68,
    },
    "tire_rubber": {
        "base_color": "#23242a", "roughness": 0.81, "metalness": 0.0, "ior": 1.48,
    },
}
MATERIAL_EDITOR_PRESETS = (
    "default_lit", "unlit", "glass", "clear_coat", "skin", "cloth", "decal", "post_process",
    *HARD_SURFACE_PRESETS, *SURFACE_PRESETS,
    "production_skin", "eye_sclera", "eye_iris", "eye_cornea", "teeth", "hair",
)
FINISH_CONTROLS = {
    "clear_coat": ("Clear coat", 0.0, 1.0, 0.0, "Strength of the transparent top layer."),
    "clear_coat_roughness": ("Coat roughness", 0.0, 1.0, 0.1, "Lower values sharpen the outer reflection."),
    "anisotropy": ("Brushing", -1.0, 1.0, 0.0, "Positive stretches UV highlights along U, negative along V."),
    "transmission": ("Transmission", 0.0, 1.0, 0.0, "Fraction of light passing through the clear part of the glass."),
    "ior": ("Index of refraction", 1.0, 2.5, 1.5, "Controls nonmetal reflection at the base surface."),
}


def material_preset(name: str) -> dict[str, Any]:
    key = str(name or "default_lit").strip().casefold()
    presets = {
        **HARD_SURFACE_PRESETS, **SURFACE_PRESETS,
        "default_lit": {},
        "unlit": {"shading_model": "unlit", "base_color": "#ffffff"},
        "glass": {"shading_model": "thin_translucent", "blend_mode": "translucent", "roughness": 0.08, "opacity": 0.18, "transmission": 1.0, "two_sided": True},
        "clear_coat": {"shading_model": "clear_coat", "clear_coat": 1.0, "clear_coat_roughness": 0.08},
        "skin": {"shading_model": "subsurface", "roughness": 0.42, "subsurface_color": "#ff9b88", "subsurface_weight": 0.32},
        "production_skin": {
            "shading_model": "subsurface_profile", "roughness": 0.46,
            "subsurface_color": "#ff7666", "subsurface_weight": 0.58,
            "scatter_radius_mm": [1.2, 0.62, 0.32], "melanin": 0.32,
            "hemoglobin": 0.46, "micro_normal_strength": 0.42,
            "detail_normal_strength": 0.68, "dual_lobe_specular": True,
        },
        "eye_sclera": {
            "shading_model": "subsurface_profile", "roughness": 0.31,
            "subsurface_weight": 0.22, "vascularity": 0.18,
        },
        "eye_iris": {
            "shading_model": "eye", "roughness": 0.24, "pupil_radius": 0.34,
            "limbus_strength": 0.72, "iris_parallax": 0.38, "caustic_strength": 0.44,
        },
        "eye_cornea": {
            "shading_model": "eye_cornea", "blend_mode": "translucent",
            "roughness": 0.025, "transmission": 1.0, "ior": 1.376,
            "clear_coat": 1.0, "clear_coat_roughness": 0.018,
        },
        "tearline": {
            "shading_model": "thin_translucent", "blend_mode": "translucent",
            "roughness": 0.015, "transmission": 1.0, "ior": 1.336, "opacity": 0.78,
        },
        "eye_occlusion": {
            "shading_model": "pbr", "roughness": 0.82,
            "occlusion_strength": 0.68, "shadow_softness": 0.42,
        },
        "eye_caruncle": {
            "shading_model": "subsurface_profile", "roughness": 0.22,
            "subsurface_weight": 0.34, "wetness": 0.72,
            "clear_coat": 0.48, "clear_coat_roughness": 0.06,
        },
        "teeth": {
            "shading_model": "subsurface_profile", "roughness": 0.28,
            "subsurface_weight": 0.18, "ior": 1.63,
        },
        "tongue": {
            "shading_model": "subsurface_profile", "roughness": 0.38,
            "subsurface_weight": 0.42, "wetness": 0.62,
        },
        "gums": {
            "shading_model": "subsurface_profile", "roughness": 0.34,
            "subsurface_weight": 0.38, "wetness": 0.58,
            "clear_coat": 0.42, "clear_coat_roughness": 0.09,
        },
        "saliva": {
            "shading_model": "thin_translucent", "blend_mode": "translucent",
            "roughness": 0.012, "transmission": 1.0, "ior": 1.336, "opacity": 0.62,
        },
        "eyelashes": {
            "shading_model": "hair", "blend_mode": "masked", "roughness": 0.40,
            "anisotropy": 0.68, "transmission": 0.12, "opacity_clip": 0.32, "two_sided": True,
        },
        "eyebrows": {
            "shading_model": "hair", "blend_mode": "masked", "roughness": 0.44,
            "anisotropy": 0.64, "transmission": 0.10, "opacity_clip": 0.28, "two_sided": True,
        },
        "cloth": {"shading_model": "cloth", "roughness": 0.72, "sheen": 0.35, "two_sided": True},
        "hair": {"shading_model": "hair", "roughness": 0.36, "sheen": 0.45, "anisotropy": 0.65, "two_sided": True},
        "decal": {"domain": "decal", "blend_mode": "translucent", "shading_model": "unlit"},
        "post_process": {"domain": "post_process", "shading_model": "unlit"},
    }
    if key not in presets:
        from ..rendering.material_layer_examples import layer_example, layer_examples
        if key not in layer_examples():
            raise KeyError(f"Unknown material preset: {name}")
        presets[key] = layer_example(key)
    result = _normalize_material({})
    result.update(deepcopy(presets[key]))
    result["preset"] = key
    return result


def _unit_value(properties, name, default=0.):
    value = properties.get(name, default)
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1.")
    return float(value)


def material_finish(properties: Mapping[str, Any], *, preserve_maps: bool = False) -> dict[str, Any]:
    """Resolve authored surface values to inline runtime fields without changing the source."""
    if (properties.get("graph") or {}).get("nodes"):
        properties = resolve_surface_graph(properties)
    shading = properties.get("shading_model", "pbr")
    glass = shading == "thin_translucent"
    blend = "translucent" if glass or shading == "eye_cornea" else "opaque"
    if (shading not in MATERIAL_SHADING_MODELS or properties.get("domain", "surface") != "surface"
            or properties.get("blend_mode", blend) != blend):
        raise ValueError(f"{shading} needs a supported {blend} surface material.")
    if shading == "hair" and "anisotropy" not in properties:
        raise ValueError("Hair requires an explicit strand anisotropy.")
    result = {"shading_model": shading}
    for key, (_, low, high, default, _) in FINISH_CONTROLS.items():
        value = properties.get(key, default)
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
        if key == "transmission":
            if glass:
                value *= 1 - _unit_value(properties, "opacity")
            elif shading not in {"eye_cornea", "hair"}:
                continue
        result[key] = float(value)
    if shading in ("subsurface", "subsurface_profile"):
        result["subsurface_color"] = linear_rgb(properties.get("subsurface_color", "#ff9b88"))
        for key in ("subsurface_weight", "micro_normal_strength", "detail_normal_strength"):
            result[key] = _unit_value(properties, key)
        if properties.get("dual_lobe_specular"):
            result.update(skin_primary_specular=.22, skin_secondary_specular=.085, skin_secondary_roughness=.24)
    if shading in ("eye", "eye_cornea"):
        for key in ("pupil_radius", "limbus_strength", "iris_parallax", "caustic_strength"):
            result[key] = _unit_value(properties, key, .34 if key == "pupil_radius" else 0.)
    if shading in ("cloth", "hair"):
        result["sheen"] = _unit_value(properties, "sheen")
    if "surface_detail" in properties:
        result["surface_detail"] = normalized_detail(properties["surface_detail"])
    if properties.get("material_animation"):
        result["material_animation"] = normalize_animation(properties["material_animation"], properties)
    if properties.get("material_layers"):
        result["material_layers"] = compiled_layers(properties)
    strength = properties.get("emissive_intensity", 0.)
    if type(strength) not in (int, float) or not 0 <= strength <= 10000:
        raise ValueError("Set emissive intensity between 0 and 10000.")
    if strength:
        result["emissive_radiance"] = [v*strength for v in linear_rgb(properties.get("emissive_color", "#000000"))]
    if not preserve_maps:
        result["base_color"] = linear_rgb(properties.get("base_color", "#ffffff"))
        result["metallic"] = _unit_value(properties, "metalness")
        result["roughness"] = _unit_value(properties, "roughness", .5)
    return result


def analyze_material_graph(graph: Mapping[str, Any], *, platform: str = "desktop") -> tuple[list[MaterialIssue], dict[str, Any]]:
    nodes = [dict(item) for item in graph.get("nodes") or () if isinstance(item, Mapping)]
    connections = [dict(item) for item in graph.get("connections") or () if isinstance(item, Mapping)]
    issues: list[MaterialIssue] = []
    ids = [str(item.get("id") or "") for item in nodes]
    if len(ids) != len(set(ids)) or any(not value for value in ids):
        issues.append(MaterialIssue("error", "node_identity", "Every material node requires a unique stable ID.", "graph", "Regenerate duplicate or blank node IDs."))
    known = set(ids)
    for edge in connections:
        if str(edge.get("source") or "") not in known or str(edge.get("target") or "") not in known:
            issues.append(MaterialIssue("error", "dangling_connection", "A graph connection targets a missing node.", "graph", "Reconnect or remove the dangling edge."))
    if _graph_cycle(known, connections):
        issues.append(MaterialIssue("error", "dependency_cycle", "Material graph contains a dependency cycle.", "graph", "Break the feedback connection or move temporal behavior to a supported runtime node."))
    outputs = [item for item in nodes if _material_node_opcode(item) in {"surface", "surface_output", "shader_output"}]
    if nodes and len(outputs) != 1:
        issues.append(MaterialIssue("error", "output_count", "Material graphs require exactly one output node.", "graph", "Add one Surface Output and remove extras."))
    alu = texture_samples = branches = 0
    expensive: list[str] = []
    for node in nodes:
        opcode = _material_node_opcode(node)
        cost = NODE_COSTS.get(opcode, (2, 0))
        alu += cost[0]
        texture_samples += cost[1]
        if opcode == "static_switch": branches += 1
        if cost[0] >= 12: expensive.append(str(node.get("title") or opcode))
        node_id = str(node.get("id") or "")
        if opcode not in NODE_COSTS:
            issues.append(MaterialIssue(
                "warning", "unsupported_node", f"'{node.get('title') or opcode}' has no native cost model and is retained as portable data only.",
                node_id, "Replace it with a supported node or provide a backend implementation.",
            ))
        if opcode == "material_function" and not str(dict(node.get("parameters") or {}).get("function_asset_id") or ""):
            issues.append(MaterialIssue(
                "warning", "missing_function", "Material Function has no referenced Shader Graph.", node_id,
                "Choose a reusable Shader Graph asset for this node.",
            ))
        if opcode in PLATFORM_PREVIEW_FALLBACKS.get(str(platform).casefold(), frozenset()):
            issues.append(MaterialIssue(
                "warning", "platform_preview_fallback",
                f"'{node.get('title') or opcode}' uses portable fallback preview on {platform}.", node_id,
                "Preview the target and replace this node if native parity is required.",
            ))
    permutations = min(4096, 2 ** branches)
    stats = {
        "node_count": len(nodes), "connection_count": len(connections),
        "estimated_alu": alu, "texture_samples": texture_samples,
        "static_switches": branches, "permutations": permutations,
        "expensive_nodes": expensive, "platform": str(platform),
    }
    if permutations > 64:
        issues.append(MaterialIssue("warning", "permutation_count", f"Static switches can produce {permutations} shader permutations.", "graph", "Prefer runtime parameters for non-structural choices."))
    return issues, stats


def _material_node_opcode(node: Mapping[str, Any]) -> str:
    """Accept both current opcode-authored nodes and legacy title-authored graphs."""
    explicit = str(node.get("opcode") or "").strip()
    if explicit:
        return explicit
    return "_".join(
        part for part in "".join(
            character if character.isalnum() else " " for character in str(node.get("title") or "")
        ).casefold().split() if part
    )


def resolve_surface_graph(properties: Mapping[str, Any]) -> dict[str, Any]:
    """Fold reachable uniform graph outputs into the same inputs used by instances and draws."""
    graph = properties.get("graph") or {}
    if not graph.get("nodes"):
        return dict(properties)
    issues, _ = analyze_material_graph(graph)
    errors = [issue.message for issue in issues if issue.severity == "error"]
    if errors:
        raise ValueError(" ".join(errors))
    nodes = _ordered_nodes(graph)
    output = next(n for n in nodes if _material_node_opcode(n) in ("surface_output", "shader_output", "surface"))
    inputs = {}
    for edge in graph.get("connections", ()):
        target, source = str(edge["target"]), str(edge["source"])
        socket = str(edge.get("target_input") or edge.get("target_pin") or "").lower()
        if socket == "value":
            socket = "input"
        links = inputs.setdefault(target, {})
        if not socket or socket in links:
            raise ValueError(f"Node {target}: connect exactly one input to each named socket ({socket!r}).")
        links[socket] = (source, str(edge.get("source_output") or edge.get("source_pin") or "").lower())
    root = str(output["id"])
    if not inputs.get(root):
        raise ValueError(f"Node {root}: connect a material property before applying the graph.")
    needed = {root}
    for node in reversed(nodes):
        key = str(node["id"])
        if key in needed:
            needed.update(x[0] for x in inputs.get(key, {}).values())

    def literal(value):
        if isinstance(value, str) and value.startswith("#"):
            return tuple(linear_rgb(value))
        values = value if isinstance(value, (list, tuple)) else [value]
        if not 1 <= len(values) <= 4 or any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
            raise ValueError("expected a number, RGB color or finite vector.")
        return tuple(map(float, values))

    values = {}
    def incoming(link):
        source, slot = link
        vec = values[source]
        if slot in ("", "out", "result", "value", "output", "rgba"):
            return vec
        if slot == "rgb" and len(vec) >= 3:
            return vec[:3]
        if slot in tuple("rgba") and "rgba".index(slot) < len(vec):
            return (vec["rgba".index(slot)],)
        raise ValueError(f"no output {slot!r} on {source}.")

    operators = {
        "add": (("a", "b"), lambda a, b: a + b),
        "subtract": (("a", "b"), lambda a, b: a - b),
        "divide": (("a", "b"), lambda a, b: a / b),
        "multiply": (("a", "b"), lambda a, b: a * b),
        "lerp": (("a", "b", "alpha"), lambda a, b, t: a + (b-a)*t),
        "one_minus": (("input",), lambda a: 1-a),
        "saturate": (("input",), lambda a: min(1., max(0., a))),
        "clamp": (("input", "min", "max"), lambda a, low, high: min(high, max(low, a))),
        "sine": (("input",), math.sin),
        "power": (("base", "exponent"), math.pow),
    }
    result = deepcopy(dict(properties))
    for node in nodes:
        key = str(node["id"])
        if key not in needed:
            continue
        op = _material_node_opcode(node)
        links = inputs.get(key, {})
        params = dict(node.get("parameters") or {})
        try:
            if key == root:
                assigned = set()
                for name, link in links.items():
                    slot = {"metallic": "metalness", "basecolor": "base_color"}.get(name, name)
                    if slot in assigned:
                        raise ValueError(f"duplicate material output {slot!r}.")
                    assigned.add(slot)
                    v = incoming(link)
                    if slot in {"base_color", "subsurface_color"} and len(v) in (3, 4):
                        result[slot] = linear_rgb(v)
                    elif slot in (*FINISH_CONTROLS, "roughness", "metalness", "sheen", "subsurface_weight",
                                  "micro_normal_strength", "detail_normal_strength") and len(v) == 1:
                        result[slot] = v[0]
                    elif slot.startswith("surface_detail.") and len(v) == 1:
                        _set_dotted(result, slot, v[0])
                    else:
                        raise ValueError(f"unsupported output or vector width for {slot!r}.")
            elif op in ("parameter", "constant") and not links:
                default = params.get("value", params.get("default_value", params.get("default")))
                name = params.get("name") or params.get("parameter_name") or key
                value = properties.get("parameters", {}).get(name, default) if op == "parameter" else default
                values[key] = literal(value)
            elif op in operators:
                sockets, operation = operators[op]
                if set(links).difference(sockets):
                    raise ValueError(f"{op} accepts {', '.join(sockets)}.")
                args = [incoming(links[s]) if s in links else literal(params.get(s)) for s in sockets]
                size = max(map(len, args))
                if any(len(v) not in (1, size) for v in args):
                    raise ValueError("incompatible vector widths.")
                values[key] = literal([operation(*(v[i % len(v)] for v in args)) for i in range(size)])
            else:
                raise ValueError(f"{op!r} cannot be folded to a uniform surface. Bake a texture or change the node.")
        except (ArithmeticError, TypeError, ValueError) as exc:
            raise ValueError(f"Node {key}: {exc}") from exc
    result["graph"] = {}
    return result


def compile_material_payload(
    resolution: MaterialResolution, *, platform: str = "desktop", quality: str = "high",
) -> bytes:
    properties = deepcopy(resolution.properties)
    graph = dict(properties.get("graph") or {})
    _issues, stats = analyze_material_graph(graph, platform=platform)
    operations = []
    for index, node in enumerate(_ordered_nodes(graph)):
        operations.append({
            "index": index, "id": str(node.get("id") or f"node_{index}"),
            "opcode": _material_node_opcode(node),
            "parameters": deepcopy(dict(node.get("parameters") or {})),
        })
    try:
        properties = resolve_surface_graph(properties)
        shader_source = _generated_shader_source(properties, operations, platform)
        diagnostic = ""
    except ValueError as exc:
        # Retain non-uniform graphs as portable IR without fabricating a successful shader.
        diagnostic, shader_source = str(exc), ""
    payload = {
        "schema": MATERIAL_RUNTIME_SCHEMA, "asset_id": resolution.asset_id,
        "root_material_id": resolution.root_material_id,
        "inheritance_chain": list(resolution.inheritance_chain),
        "platform": str(platform), "quality": str(quality),
        "domain": properties.get("domain"), "shading_model": properties.get("shading_model"),
        "blend_mode": properties.get("blend_mode"), "two_sided": bool(properties.get("two_sided")),
        "parameters": {key: deepcopy(properties.get(key)) for key in (
            "base_color", "roughness", "metalness", "specular", "normal_strength", "emissive_color",
            "emissive_intensity", "opacity", "opacity_mask_clip", "clear_coat", "clear_coat_roughness",
            "subsurface_color", "subsurface_weight", "transmission", "ior", "sheen", "anisotropy",
            "scatter_radius_mm", "melanin", "hemoglobin", "vascularity",
            "micro_normal_strength", "detail_normal_strength", "dual_lobe_specular",
            "pupil_radius", "limbus_strength", "iris_parallax", "caustic_strength",
            "dual_scattering", "longitudinal_roughness", "azimuthal_roughness", "wetness",
        )},
        "texture_bindings": deepcopy(dict(properties.get("texture_bindings") or {})),
        "static_switches": deepcopy(dict(properties.get("static_switches") or {})),
        "permutation_key": resolution.permutation_key, "graph_operations": operations,
        "authored_parameters": deepcopy(resolution.properties.get("parameters") or {}),
        "connections": deepcopy(list(graph.get("connections") or ())),
        "statistics": stats, "generated_source": shader_source,
        "source_scope": "portable_ir_only" if diagnostic else "uniform_parameters",
        "shader_diagnostic": diagnostic,
        "dependencies": list(resolution.dependencies), "fingerprint": resolution.fingerprint,
    }
    if "surface_detail" in properties:
        payload["parameters"]["surface_detail"] = normalized_detail(properties["surface_detail"])
    if properties.get("material_layers"):
        payload["material_layers"] = compiled_layers(properties)
        payload["source_layers"] = {k:properties[k] for k in LAYER_KEYS if k in properties}
        payload["source_scope"] = "uniform_base_and_layer_programs"
    if properties.get("material_animation"):
        payload["material_animation"] = normalize_animation(properties["material_animation"], properties)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _check_layer_programs(properties):
    for layer in compiled_layers(properties):
        if "shader" in layer:
            from ..rendering.material_shader import compile_layer
            try:
                compile_layer(layer["shader"])
            except ValueError as exc:
                raise ValueError(f'{layer["name"]} — {exc}') from exc


def _normalize_material(values: Mapping[str, Any]) -> dict[str, Any]:
    defaults = {
        "material_version": 2, "preset": "default_lit", "domain": "surface",
        "shading_model": "pbr", "blend_mode": "opaque", "two_sided": False,
        "base_color": "#ffffff", "roughness": 0.5, "metalness": 0.0, "specular": 0.5,
        "normal_strength": 1.0, "emissive_color": "#000000", "emissive_intensity": 0.0,
        "opacity": 1.0, "opacity_mask_clip": 0.333, "clear_coat": 0.0,
        "clear_coat_roughness": 0.1, "subsurface_color": "#ffffff", "subsurface_weight": 0.0,
        "transmission": 0.0, "ior": 1.5, "sheen": 0.0, "anisotropy": 0.0,
        "scatter_radius_mm": [0.0, 0.0, 0.0], "melanin": 0.0, "hemoglobin": 0.0,
        "vascularity": 0.0, "micro_normal_strength": 0.0, "detail_normal_strength": 0.0,
        "dual_lobe_specular": False, "pupil_radius": 0.34, "limbus_strength": 0.0,
        "iris_parallax": 0.0, "caustic_strength": 0.0, "dual_scattering": 0.0,
        "longitudinal_roughness": 0.0, "azimuthal_roughness": 0.0, "wetness": 0.0,
        "parameters": {}, "parameter_groups": {},
        "texture_bindings": {}, "static_switches": {}, "graph": {"nodes": [], "connections": []},
        "platform_overrides": {}, "preview_mesh": "Sphere", "preview_environment": "Studio",
        "preview_exposure": 0.0,
    }
    defaults.update(deepcopy(dict(values or {})))
    return defaults


def _graph_cycle(node_ids: set[str], connections: Iterable[Mapping[str, Any]]) -> bool:
    outgoing = {node_id: [] for node_id in node_ids}
    for edge in connections:
        source, target = str(edge.get("source") or ""), str(edge.get("target") or "")
        if source in outgoing and target in node_ids:
            outgoing[source].append(target)
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node_id: str) -> bool:
        if node_id in visiting: return True
        if node_id in visited: return False
        visiting.add(node_id)
        if any(visit(target) for target in outgoing[node_id]): return True
        visiting.remove(node_id); visited.add(node_id)
        return False

    return any(visit(node_id) for node_id in sorted(node_ids))


def _ordered_nodes(graph: Mapping[str, Any]) -> list[dict[str, Any]]:
    nodes = [dict(item) for item in graph.get("nodes") or () if isinstance(item, Mapping)]
    by_id = {str(item.get("id") or ""): item for item in nodes}
    incoming = {node_id: 0 for node_id in by_id}
    outgoing = {node_id: [] for node_id in by_id}
    for edge in graph.get("connections") or ():
        source, target = str(edge.get("source") or ""), str(edge.get("target") or "")
        if source in by_id and target in by_id:
            outgoing[source].append(target); incoming[target] += 1
    ready = sorted(node_id for node_id, count in incoming.items() if count == 0)
    ordered: list[str] = []
    while ready:
        current = ready.pop(0); ordered.append(current)
        for target in sorted(outgoing[current]):
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target); ready.sort()
    ordered.extend(sorted(set(by_id) - set(ordered)))
    return [by_id[node_id] for node_id in ordered]


def _expected_color_space(slot: str) -> str:
    return "srgb" if str(slot) in COLOR_TEXTURE_SLOTS else "linear"


def _material_references(value: Any, key: str = "") -> set[str]:
    found: set[str] = set()
    if isinstance(value, Mapping):
        for child_key, child in value.items():
            name = str(child_key)
            if (name.endswith("_id") or name == "asset_id") and isinstance(child, str) and child.startswith("tc.asset."):
                found.add(child)
            else:
                found.update(_material_references(child, name))
    elif isinstance(value, (list, tuple)):
        for child in value: found.update(_material_references(child, key))
    return found


def _set_dotted(target: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in str(path).split(".") if part]
    if not parts: raise ValueError("Material override path cannot be blank.")
    current = target
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def _generated_shader_source(properties: Mapping[str, Any], operations: list[dict[str, Any]], platform: str) -> str:
    color = linear_rgb(properties.get("base_color", "#ffffff"))
    rgb = ", ".join(f"{value:.9f}" for value in color)
    lines = [
        "// Uniform parameters only. The player evaluates lighting and detail.",
        f"// target={ascii(platform)} domain={ascii(properties.get('domain'))} shading={ascii(properties.get('shading_model'))}",
        "struct TC_Surface { float3 baseColor; float roughness; float metalness; float opacity; };",
        "TC_Surface EvaluateMaterial(float2 uv0) {",
        f"  TC_Surface s = {{float3({rgb}), {float(properties.get('roughness', 0.5)):.6f}, {float(properties.get('metalness', 0.0)):.6f}, {float(properties.get('opacity', 1.0)):.6f}}};",
    ]
    for operation in operations:
        lines.append(f"  // [{operation['index']}] {ascii(operation['opcode'])} ({ascii(operation['id'])})")
    lines.extend(["  return s;", "}"])
    return "\n".join(lines) + "\n"


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()


def _atomic_json_write(path: Path, payload: Mapping[str, Any]) -> None:
    _write_asset_json(path, payload)
