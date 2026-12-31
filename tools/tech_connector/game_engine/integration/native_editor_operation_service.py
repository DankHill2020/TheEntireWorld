"""Typed prompt surface for the Tech Connector native Editor Python API."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict, dataclass, is_dataclass
import json
from functools import lru_cache
import inspect
from pathlib import Path
import re
from typing import Any, Mapping

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import AssetOperationsService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_undo_service import (
    NativeEditorUndoJournal,
)


# Legacy asset-undo scope only. A command that does not edit an asset
# can still write reports, launch play or change a session. These names
# grant neither permission to run as an observer nor proof of success.
READ_ONLY_PREFIXES = (
    "read_", "get_", "validate_", "verify_", "preview_", "preflight_", "query_", "plan_", "assess_", "audit_", "evaluate_", "inspect_", "list_", "find_", "resolve_",
    "available_", "capability_", "competitive_",
    "qualify_", "debug_", "content_browser_reference_health", "world_asset_visualization",
    "temporal_debug_", "export_temporal_debug_capture", "clear_temporal_debug_capture",
    "procedural_operation_catalog", "procedural_execution_plan", "procedural_native_document",
    "begin_gameplay_class_debug_session", "end_gameplay_class_debug_session",
    "gameplay_class_debug_command", "begin_native_play_session", "end_native_play_session",
    "inject_native_play_input", "inspect_native_play_character", "native_play_status",
    "validate_native_play_session",
    "gameplay_compile_errors", "gameplay_graph_operation_catalog",
    "describe_gameplay_graph_operation", "probe_gameplay_graph_operation",
    "project_snapshot", "selected_level_actors", "inspect_imported_animation_pipeline",
    "report_animation_pipeline_assets",
    "open_native_", "load_native_level",
    "create_distributed_network_plan", "create_distributed_network_host_receipt",
    "execute_distributed_network_host_plan",
    "execute_gameplay_system_asset",
    "execute_animation_production_asset",
    "execute_rig_asset",
    "execute_world_asset",
    "execute_rendering_asset",
    "execute_simulation_asset",
    "execute_physics_product",
    "execute_canonical_geometry",
    "execute_static_mesh_runtime",
    "execute_video_runtime",
    "execute_font_runtime",
    "execute_pipeline_asset",
    "execute_audio_production_asset",
    "execute_media_production_asset",
    "execute_ui_2d_asset",
    "execute_ui_document",
    "release_update_decision",
)


@dataclass(frozen=True)
class NativeEditorOperation:
    key: str
    method: str
    required: tuple[str, ...]
    optional: tuple[str, ...]
    signature: str
    mutates_project: bool
    description: str

    @property
    def context_read_safe(self) -> bool:
        from tech_connector.services.engine_editor_operation_service import OBSERVERS
        return self.method == "capability_contract" or self.method in OBSERVERS

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "context_read_safe": self.context_read_safe}


@lru_cache(maxsize=1)
def _advertised_methods() -> frozenset[str]:
    """Keep transport discovery aligned with the shared planner's declared API.

    Public Python helpers can return raw bytes or other in-process data.
    Only the declared operations and the contract itself are remote tools.
    """
    return frozenset(
        name for group, methods in TCEditorAPI.capability_contract().items()
        if group.endswith("_operations") for name in methods
    ) | {"capability_contract"}


@lru_cache(maxsize=1)
def native_editor_operation_catalog() -> dict[str, NativeEditorOperation]:
    operations: dict[str, NativeEditorOperation] = {}
    for name, member in inspect.getmembers(TCEditorAPI, predicate=inspect.isfunction):
        if name.startswith("_") or name not in _advertised_methods():
            continue
        operation = _describe_method(name, member)
        operations[operation.key] = operation
    return operations


@lru_cache(maxsize=512)
def native_editor_operation(operation_key: str) -> NativeEditorOperation | None:
    """Resolve one operation without paying the full catalog's first-use cost."""

    key = str(operation_key or "")
    if not key.startswith("native."):
        return None
    method_name = key.removeprefix("native.")
    if method_name.startswith("_") or method_name not in _advertised_methods():
        return None
    member = getattr(TCEditorAPI, method_name, None)
    if not inspect.isfunction(member):
        return None
    return _describe_method(method_name, member)


def _describe_method(method_name, member):
    """Single-operation and catalog discovery must agree with recoverable dispatch."""
    from tech_connector.services.engine_editor_operation_service import OBSERVERS

    signature = inspect.signature(member)
    required: list[str] = []
    optional: list[str] = []
    for parameter in signature.parameters.values():
        if parameter.name == "self" or parameter.kind in {parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD}:
            continue
        (required if parameter.default is inspect.Parameter.empty else optional).append(parameter.name)
    doc = inspect.getdoc(member) or ""
    return NativeEditorOperation(
        key="native." + method_name,
        method=method_name,
        required=tuple(required),
        optional=tuple(optional),
        signature=str(signature),
        # The self-describing API method is deliberately omitted from the planner catalog.
        mutates_project=not method_name.startswith(READ_ONLY_PREFIXES) and method_name not in OBSERVERS,
        description=doc.splitlines()[0] if doc else method_name.replace("_", " ").capitalize(),
    )


_TOKEN_ALIASES = {
    "add": "create", "build": "create", "make": "create", "generate": "create",
    "place": "create", "placing": "create", "spawn": "create", "spawning": "create",
    "creating": "create", "created": "create", "checking": "validate", "check": "validate",
    "validating": "validate", "validation": "validate", "shows": "get", "show": "get",
    "inspect": "get", "inspecting": "get", "read": "get", "fetch": "get",
    "materials": "material", "assets": "asset", "graphs": "graph", "sequences": "sequence",
    "characters": "character", "animations": "animation", "rigs": "rig", "constraints": "constraint",
}
_STOP_WORDS = {
    "a", "an", "and", "can", "for", "from", "in", "into", "me", "my", "of", "on", "our",
    "please", "run", "selected", "that", "the", "this", "to", "tech", "connector", "engine", "with", "under",
}


def _tokens(value: str) -> set[str]:
    result = set()
    for raw in re.findall(r"[a-z][a-z0-9]*", str(value or "").lower().replace("_", " ")):
        token = _TOKEN_ALIASES.get(raw, raw)
        if token not in _STOP_WORDS:
            result.add(token)
    return result


@lru_cache(maxsize=1)
def _explicit_label_index() -> tuple[re.Pattern[str], dict[str, str]]:
    labels = {
        " ".join(re.findall(r"[a-z0-9]+", operation.method.casefold().replace("_", " "))): key
        for key, operation in native_editor_operation_catalog().items()
    }
    alternatives = sorted(labels, key=lambda value: (len(value.split()), len(value)), reverse=True)
    pattern = re.compile(
        r"(?<![a-z0-9])(?:" + "|".join(re.escape(value) for value in alternatives) + r")(?![a-z0-9])"
    )
    return pattern, labels


def native_editor_operation_from_explicit_label(text: str) -> str:
    """Resolve a visible User Tools label without fuzzy or model-based guessing."""
    normalized = " ".join(re.findall(r"[a-z0-9]+", str(text or "").casefold()))
    pattern, labels = _explicit_label_index()
    matches = [
        (len(match.group(0).split()), match.start(), match.end(), labels[match.group(0)])
        for match in pattern.finditer(normalized)
    ]
    if not matches:
        return ""
    longest = max(length for length, _start, _end, _key in matches)
    winners = [row for row in matches if row[0] == longest]
    if len(winners) != 1:
        return ""
    _length, winner_start, winner_end, winner_key = winners[0]
    if any(
        start < winner_start or end > winner_end
        for _length, start, end, key in matches if key != winner_key
    ):
        return ""
    return winner_key


def native_editor_operation_from_text(text: str) -> str:
    """Return a uniquely strong native operation match for natural wording."""
    normalized = " ".join(re.findall(r"[a-z0-9]+", str(text or "").casefold()))
    scientific = re.search(
        r"\b(scientific simulation|physical experiment|thermal (?:contact|equilibrium|conduction)|"
        r"heat (?:transfer|diffusion|exchange)|radiative cooling|orbital mechanics|"
        r"3d (?:gas|fluid|liquid|conduction)|thermal diffusion|buoyant (?:dye|flow)|"
        r"n body|two body|mutual gravity|gravitational (?:orbit|interaction)s?)\b", normalized
    )
    if scientific:
        # Expose the solver and its inputs, never infer masses or write an asset from keywords alone.
        if re.search(r"\b(run|evaluate|simulate|measure|solve|compute)\b", normalized):
            return "native.evaluate_scientific_simulation"
        if re.search(r"\b(inspect|read|open)\b", normalized) and "asset" in normalized:
            return "native.inspect_scientific_simulation"
        return "native.available_scientific_simulations"
    if any(phrase in normalized for phrase in (
        "why did this change", "why did it change", "what changed this", "what changed the",
        "what caused this", "what caused the",
    )):
        return "native.temporal_debug_why"
    if any(phrase in normalized for phrase in (
        "replication inspector", "inspect replication", "network replication history",
        "show network ownership", "show rollback history",
    )):
        return "native.inspect_network_replication"
    if any(phrase in normalized for phrase in (
        "memory allocations", "memory allocation history", "memory debugger", "memory timeline",
    )):
        return "native.temporal_debug_memory"
    if (
        any(phrase in normalized for phrase in ("frame timeline", "frame summary", "inspect frame"))
        and "frame" in normalized
    ):
        return "native.temporal_debug_frame"
    if (
        any(phrase in normalized for phrase in (
            "combat replication", "networked combat damage", "replicated damage",
            "authoritative combat", "combat receipt",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "run",
        ))
    ):
        return "native.qualify_combat_replication_runtime"
    if (
        any(phrase in normalized for phrase in (
            "rewind gameplay", "rewind runtime", "rewind the game", "go back to frame",
        ))
        and "frame" in normalized
    ):
        return "native.temporal_debug_rewind"
    if any(phrase in normalized for phrase in (
        "qualify temporal debug", "test temporal debug", "validate temporal debug",
        "qualify time travel debugger", "test time travel debugger",
    )):
        return "native.qualify_temporal_debug_runtime"
    if any(phrase in normalized for phrase in (
        "qualify crash reporting", "test crash reporting", "validate crash reporting",
    )):
        return "native.qualify_crash_reporting_runtime"
    if any(phrase in normalized for phrase in (
        "capture crash report", "write crash report", "save crash report",
    )):
        return "native.capture_local_crash_report"
    if any(phrase in normalized for phrase in (
        "create symbol manifest", "build symbol manifest", "index debug symbols",
    )):
        return "native.create_symbol_manifest"
    if any(phrase in normalized for phrase in (
        "qualify release channels", "test release channels", "validate staged rollout",
    )):
        return "native.qualify_release_channel_runtime"
    if any(phrase in normalized for phrase in (
        "check for update", "check update eligibility", "release update decision",
        "am i in the rollout", "is this install eligible",
    )):
        return "native.release_update_decision"
    if any(phrase in normalized for phrase in (
        "create release channel", "create update channel", "create staged rollout",
        "build release channel manifest",
    )):
        return "native.create_release_channel_manifest"
    if any(phrase in normalized for phrase in (
        "runtime timeline", "gameplay timeline", "temporal debug", "time travel debug",
        "time travel debugger", "show runtime events",
    )):
        if any(term in normalized for term in ("export", "save", "write")):
            return "native.export_temporal_debug_capture"
        if any(term in normalized for term in ("clear", "reset", "empty")):
            return "native.clear_temporal_debug_capture"
        if any(term in normalized for term in ("query", "filter", "between", "from frame")):
            return "native.temporal_debug_query"
        return "native.temporal_debug_capture"
    if (
        any(phrase in normalized for phrase in (
            "production soak", "golden project", "core vertical slice", "core vertical slices",
            "vertical slice qualification", "vertical slices qualification",
        ))
        and any(term in normalized for term in ("qualify", "qualification", "test", "validate", "run", "soak"))
    ):
        return "native.qualify_production_soak_golden"
    if any(phrase in normalized for phrase in (
        "qualify template runtime contracts", "validate template runtime contracts",
        "test every template contract", "check template runtime completeness",
    )):
        return "native.qualify_template_runtime_contracts"
    if any(phrase in normalized for phrase in (
        "qualify combat templates", "validate combat templates", "test combat templates",
        "check combat template completeness", "combat template performance",
    )):
        return "native.qualify_combat_templates"
    if any(phrase in normalized for phrase in (
        "create combat playtest campaign", "plan combat playtests", "collect combat playtests",
    )):
        return "native.create_combat_playtest_campaign"
    if any(phrase in normalized for phrase in (
        "evaluate combat playtests", "check combat playtests", "combat playtest results",
    )):
        return "native.evaluate_combat_playtests"
    if (
        any(phrase in normalized for phrase in (
            "fighting rollback", "fighter rollback", "rollback netcode", "late input rollback",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "run", "network", "netcode",
        ))
    ):
        return "native.qualify_fighting_rollback_runtime"
    if any(phrase in normalized for phrase in (
        "launch readiness", "run readiness audit", "audit launch", "release readiness audit",
    )) and any(term in normalized for term in ("run", "audit", "check", "validate")):
        return "native.audit_launch_readiness"
    if (
        any(phrase in normalized for phrase in (
            "competitive readiness", "production ready", "ready to ship", "ship this project",
            "missing before this game", "missing before shipping", "what do i still need",
            "external dcc tools", "standalone replacement",
        ))
        and any(term in normalized for term in (
            "can", "check", "show", "report", "assess", "what", "which", "ready", "missing", "need", "ship",
        ))
    ):
        return "native.competitive_readiness_report"
    if "game" in normalized or "template" in normalized or "platformer" in normalized:
        from tech_connector.game_engine.authoring.game_template_catalog import template_request
        method, _ = template_request(text)
        if method:
            return "native." + method
    if any(phrase in normalized for phrase in (
        "damage profile", "hit zone profile", "body zone damage", "character damage setup",
        "dismemberment profile", "gore profile",
    )) and any(term in normalized for term in ("create", "make", "build", "setup", "author", "generate")):
        return "native.create_combat_damage_profile"
    if any(phrase in normalized for phrase in (
        "generate hit volumes", "create hit volumes", "build hit volumes", "auto hit volumes",
        "generate hitboxes", "create hitboxes",
    )):
        return "native.generate_combat_hit_volumes"
    if any(phrase in normalized for phrase in (
        "show hit volumes", "preview hit volumes", "visualize hit volumes",
        "show hitboxes", "show combat hitboxes", "show the combat hitboxes",
        "preview hitboxes", "visualize hitboxes",
    )):
        return "native.preview_combat_hit_volumes"
    if any(phrase in normalized for phrase in (
        "hit reaction", "damage reaction", "directional reaction", "headshot reaction",
        "knockdown reaction",
    )) and any(term in normalized for term in ("add", "assign", "configure", "edit", "set", "change", "use")):
        return "native.configure_combat_hit_reaction"
    if any(phrase in normalized for phrase in (
        "body zone", "hit zone", "head zone", "arm zone", "leg zone", "severable zone",
        "make the head severable", "make head severable",
    )) and any(term in normalized for term in ("add", "configure", "edit", "change", "set", "make", "severable")):
        return "native.configure_combat_body_zone"
    if any(phrase in normalized for phrase in (
        "gore mode", "turn gore", "disable gore", "enable gore", "reduced gore", "full gore",
    )):
        return "native.set_combat_gore_mode"
    if any(phrase in normalized for phrase in (
        "preview hit", "preview damage", "preview a headshot", "preview headshot",
        "test headshot", "test body shot", "simulate hit",
        "check hit reaction", "check damage reaction",
    )):
        return "native.preview_combat_hit"
    if (
        any(term in normalized for term in ("action motion", "action animation", "facial animation", "face animation", "facial motion"))
        and any(term in normalized for term in ("qualify", "qualification", "benchmark", "test", "parity", "unreal", "quality", "confirm"))
    ):
        return "native.qualify_action_motion_facial"
    if (
        any(term in normalized for term in ("static mesh", "obj mesh", "mesh triangle", "mesh raycast"))
        and any(term in normalized for term in ("execute", "run", "preview", "inspect", "decode", "raycast", "trace", "test"))
    ):
        return "native.execute_static_mesh_runtime"
    if (
        any(term in normalized for term in ("ui document", "ui menu", "ui widget", "game ui"))
        and any(term in normalized for term in ("execute", "run", "activate", "click", "interact", "bind", "runtime"))
    ):
        return "native.execute_ui_document"
    if (
        any(term in normalized for term in ("video", "animated gif", "animated image", "apng"))
        and any(term in normalized for term in ("execute", "run", "play", "sample", "preview", "decode", "inspect"))
    ):
        return "native.execute_video_runtime"
    if (
        any(term in normalized for term in ("font", "typeface", "glyph", "text raster"))
        and any(term in normalized for term in ("execute", "run", "render", "raster", "preview", "inspect", "measure"))
    ):
        return "native.execute_font_runtime"
    if (
        any(term in normalized for term in (
            "ui component", "ui style", "ui theme", "ui animation", "font family", "font atlas",
            "localization table", "localization target", "sprite atlas", "tile map", "tile set",
            "sprite animation", "vector image", "input glyph", "accessibility profile",
        ))
        and any(term in normalized for term in ("execute", "run", "evaluate", "preview", "resolve", "test"))
    ):
        return "native.execute_ui_2d_asset"
    if (
        any(term in normalized for term in (
            "media source", "media playlist", "media proxy", "subtitle track", "caption track",
            "image sequence", "capture profile", "compositing graph", "camera profile",
            "lens distortion", "color transform",
        ))
        and any(term in normalized for term in ("execute", "run", "evaluate", "preview", "play", "process", "test", "resolve"))
    ):
        return "native.execute_media_production_asset"
    if (
        any(term in normalized for term in (
            "audio graph", "audio submix", "dsp effect", "audio modulation", "audio parameter",
            "audio concurrency", "dialogue wave", "voice profile", "music sequence",
            "impulse response", "audio bus", "audio capture",
        ))
        and any(term in normalized for term in ("execute", "run", "evaluate", "preview", "play", "process", "test", "resolve"))
    ):
        return "native.execute_audio_production_asset"
    if (
        any(term in normalized for term in (
            "platform profile", "device profile", "quality profile", "asset bundle", "asset label",
            "cook manifest", "packaging manifest", "patch definition", "localization build",
            "automated test", "performance budget", "import preset", "export preset",
            "validation rule", "plugin manifest",
        ))
        and any(term in normalized for term in ("execute", "run", "resolve", "preview", "evaluate", "check", "plan", "test"))
    ):
        return "native.execute_pipeline_asset"
    if (
        any(term in normalized for term in (
            "editable mesh", "nurbs surface", "morph target", "vertex attribute", "uv layout",
            "mesh lod", "instancer", "deformer stack", "mesh collection", "subdivision surface",
            "point cloud", "volume geometry", "heightfield", "cad model", "photogrammetry",
            "sculpt layer", "procedural modeling", "geometry curve",
        ))
        and any(term in normalized for term in ("execute", "run", "evaluate", "preview", "sample", "inspect", "debug", "trace"))
    ):
        return "native.execute_canonical_geometry"
    if (
        any(term in normalized for term in (
            "collision profile", "collision channel", "physical material mask", "joint profile",
            "destructible", "fracture collection", "physics field", "vehicle tire",
            "vehicle drive", "buoyancy",
        ))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate", "preview", "sample", "test"))
    ):
        return "native.execute_physics_product"
    if (
        any(term in normalized for term in (
            "particle system", "fx module", "fx parameter", "simulation cache", "cloth cache",
            "groom cache", "rigid body simulation", "soft body simulation", "rope", "cable",
            "fluid simulation", "pyro", "ocean simulation", "fracture", "crowd simulation",
            "force field", "vector field", "flipbook", "vertex animation texture", "simulation graph",
        ))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate", "preview", "sample", "play"))
    ):
        return "native.execute_simulation_asset"
    if (
        any(term in normalized for term in (
            "material function", "shader function", "parameter collection", "texture array",
            "volume texture", "virtual texture", "render target", "texture atlas", "channel pack",
            "color lut", "hdri", "light profile", "decal material", "post process material",
            "light function", "render pipeline", "color management", "shader library", "bake set",
        ))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate", "preview", "sample", "plan"))
    ):
        return "native.execute_rendering_asset"
    if (
        any(term in normalized for term in (
            "level instance", "world template", "spline asset", "landscape layer", "water body",
            "sky atmosphere", "navigation filter", "navigation link", "spawn set", "streaming source",
            "world data registry", "procedural content rule",
        ))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate", "preview", "sample"))
    ):
        return "native.execute_world_asset"
    if (
        any(term in normalized for term in (
            "constraint graph", "deformer graph", "corrective shape", "blend shape rig",
            "pose space deformer", "facial rig", "body rig", "pose library", "rig calibration",
            "control shape library",
        ))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate", "preview", "sample"))
    ):
        return "native.execute_rig_asset"
    if (
        any(term in normalized for term in ("animation montage", "animation notify", "animation event", "motion matching", "root motion", "motion trajectory", "pose asset", "animation curve"))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate", "sample", "search"))
    ):
        return "native.execute_animation_production_asset"
    if (
        "animation" in normalized and "gameplay" in normalized and "ai" in normalized
        and any(term in normalized for term in ("qualify", "qualification", "benchmark", "test", "parity"))
    ):
        return "native.qualify_animation_gameplay_ai"
    if (
        any(term in normalized for term in ("behavior tree", "state tree", "environment query", "eqs", "perception", "gameplay ability", "gameplay effect"))
        and any(term in normalized for term in ("execute", "run", "simulate", "debug", "trace", "evaluate"))
    ):
        return "native.execute_gameplay_system_asset"
    if (
        "unreal" in normalized
        and any(term in normalized for term in ("parity", "comparison", "match", "equivalent"))
        and any(term in normalized for term in (
            "assess", "audit", "check", "status", "score", "remaining", "left", "next",
        ))
    ):
        return "native.assess_unreal_parity"
    if "cloud" in normalized and any(term in normalized for term in ("model", "prompt", "payload")):
        if any(term in normalized for term in ("preview", "review", "inspect payload", "show payload")):
            return "native.preview_cloud_model_parity"
        if any(term in normalized for term in ("qualify", "qualification", "benchmark", "test")):
            return "native.qualify_cloud_model_parity"
    if (
        any(phrase in normalized for phrase in (
            "host migration", "session continuity", "lobby continuity", "migrate host",
            "ownership across travel", "session reconnect safety",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "run", "migration", "continuity",
        ))
    ):
        return "native.qualify_multiplayer_session_continuity"
    if (
        any(phrase in normalized for phrase in (
            "server travel", "session travel", "multiplayer travel", "network travel",
            "travel between levels", "change map during multiplayer",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "travel",
        ))
    ):
        return "native.qualify_packaged_session_travel"
    if (
        any(phrase in normalized for phrase in (
            "packaged network", "packaged multiplayer", "real udp", "udp transport",
        ))
        and any(term in normalized for term in (
            "loss", "latency", "jitter", "duplicate", "reorder", "impairment", "adverse",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "soak",
        ))
    ):
        return "native.qualify_packaged_impaired_transport"
    if (
        any(phrase in normalized for phrase in (
            "client reconnect", "client restart", "reconnect multiplayer",
            "multiplayer reconnect", "disconnect and reconnect", "connection recovery",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "soak", "reconnect", "restart",
        ))
    ):
        return "native.qualify_packaged_client_reconnect"
    if (
        any(phrase in normalized for phrase in (
            "network scale", "multiplayer scale", "eight client", "8 client",
            "authenticated multiplayer soak", "multi client soak",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "soak",
        ))
    ):
        return "native.qualify_packaged_network_scale"
    if (
        any(phrase in normalized for phrase in (
            "multi client", "multiple client", "simultaneous packaged client",
            "packaged multiplayer", "connection scoped ownership",
        ))
        and any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "transport",
        ))
        and not any(term in normalized for term in ("cross machine", "remote machine", "remote client", "distributed"))
    ):
        return "native.qualify_packaged_multi_client_transport"
    if (
        "platform" in normalized
        and any(term in normalized for term in ("matrix", "readiness", "support", "targets"))
        and any(term in normalized for term in ("assess", "audit", "check", "show", "report"))
    ):
        return "native.assess_runtime_platform_matrix"
    if (
        any(term in normalized for term in ("vr", "xr", "openxr", "headset"))
        and any(term in normalized for term in ("ar", "augmented reality", "phone"))
        and any(term in normalized for term in ("qualify", "qualification", "validate", "test"))
    ):
        return "native.qualify_device_template_matrix"
    if any(term in normalized for term in ("shipping", "package", "build update")):
        if any(term in normalized for term in ("sign", "signature", "authenticode", "certificate", "timestamp")):
            return "native.sign_windows_shipping_package"
        if any(term in normalized for term in ("rollback", "roll back", "restore previous", "revert update")):
            return "native.rollback_shipping_update"
        if "stage" in normalized and "update" in normalized:
            return "native.stage_shipping_package_update"
        if any(term in normalized for term in ("apply update", "activate update", "install update")):
            return "native.apply_staged_shipping_update"
        if "manifest" in normalized and any(term in normalized for term in ("create", "generate", "build")):
            return "native.create_shipping_package_manifest"
        if any(term in normalized for term in ("verify", "validate", "check", "before release")):
            return "native.verify_shipping_package"
    if any(phrase in normalized for phrase in (
        "cross machine", "remote machine", "remote client", "distributed multiplayer",
        "distributed network", "host receipt", "machine receipt",
    )):
        if (
            any(phrase in normalized for phrase in (
                "execute this", "execute the", "launch this", "launch the",
                "run this host", "run this machine", "run the host", "run the machine",
                "start this host", "start this machine", "start the host", "start the machine",
            ))
            and any(phrase in normalized for phrase in (
                "host plan", "machine plan", "this machine", "this host", "plan entry",
            ))
        ):
            return "native.execute_distributed_network_host_plan"
        if (
            any(term in normalized for term in ("capture", "create", "make", "record", "sign", "write"))
            and any(phrase in normalized for phrase in (
                "host receipt", "machine receipt", "this machine", "this host", "host log",
            ))
        ):
            return "native.create_distributed_network_host_receipt"
        if any(term in normalized for term in ("result", "receipt", "evidence", "verify logs", "validate logs")):
            return "native.qualify_distributed_network_receipts"
        if any(term in normalized for term in (
            "qualify", "qualification", "test", "validate", "check", "plan", "prepare",
        )):
            return "native.create_distributed_network_plan"
    contextual_preview_intents = (
        (("audio", "sound"), ("mix", "mixer", "snapshot", "levels", "limiter"), "native.preview_audio_mix"),
        (("audio", "sound"), ("spatial", "attenuation", "falloff", "pan", "occlusion", "reverb"), "native.preview_spatial_audio"),
        (("ui", "button", "menu"), ("focus order", "focus", "keyboard navigation", "gamepad navigation"), "native.ui_focus_order"),
        (("ui", "menu", "widget", "layout"), ("responsive", "safe area", "viewport", "layout preview"), "native.preview_ui_document"),
        (("crowd", "agents", "npcs"), ("steering", "avoidance", "movement", "collisions"), "native.preview_crowd_steering"),
    )
    for subjects, phrases, operation_key in contextual_preview_intents:
        if any(re.search(rf"\b{re.escape(subject)}\b", normalized) for subject in subjects) and any(
            re.search(rf"\b{re.escape(phrase)}\b", normalized) for phrase in phrases
        ):
            return operation_key
    actor_intents = (
        (("create", "place", "spawn", "add"), "native.create_level_actor"),
        (("transform", "move", "offset", "rotate", "scale"), "native.transform_level_actors"),
        (("select",), "native.set_selected_level_actors"),
        (("duplicate", "copy"), "native.duplicate_level_actors"),
        (("delete", "remove"), "native.delete_level_actors"),
        (("isolate",), "native.isolate_level_actors"),
        (("show all", "unhide all"), "native.show_all_level_actors"),
        (("hide", "show"), "native.set_level_actor_visibility"),
        (("lock", "unlock"), "native.set_level_actor_lock"),
        (("parent", "unparent"), "native.parent_level_actors"),
    )
    if "actor" in normalized:
        for phrases, operation_key in actor_intents:
            if any(re.search(rf"\b{re.escape(phrase)}\b", normalized) for phrase in phrases):
                return operation_key
    semantic_text = re.sub(
        r"\b(?:named|called|as)\s+(?:['\"][^'\"]+['\"]|[A-Za-z_][A-Za-z0-9_]*)",
        " ",
        str(text or ""),
        flags=re.IGNORECASE,
    )
    query = _tokens(semantic_text)
    action_terms = {
        "create", "validate", "get", "set", "update", "delete", "duplicate", "compile", "cook",
        "apply", "assign", "import", "export", "preview", "query", "plan", "paint", "sculpt",
        "evaluate", "convert", "repair", "save", "remove", "revert", "execute", "step", "reset",
        "qualify", "audit", "undo", "redo", "move", "rotate", "scale", "select",
        "hide", "show", "isolate", "lock", "unlock", "parent", "unparent",
        "submit", "join", "leave", "acquire", "release", "checkpoint",
    }
    actions = query & action_terms
    if not actions or len(query) < 2:
        return ""
    ranked: list[tuple[float, str]] = []
    for key, operation in native_editor_operation_catalog().items():
        method_tokens = _tokens(operation.method)
        signature = _tokens(f"{operation.method} {operation.description}")
        if not (actions & method_tokens):
            continue
        shared = query & signature
        method_shared = query & method_tokens
        score = (
            0.8 * (len(shared) / len(query))
            # Documentation can establish relevance. Its verbosity cannot
            # make a specialist operation outrank the exact method intent.
            + 0.2 * (len(method_shared) / len(method_tokens))
            + 0.1 * (len(method_shared) / len(query))
        )
        ranked.append((score, key))
    ranked.sort(reverse=True)
    if not ranked:
        return ""
    best_score, best_key = ranked[0]
    second_score = ranked[1][0] if len(ranked) > 1 else 0.0
    return best_key if best_score >= 0.64 and best_score - second_score >= 0.05 else ""


class NativeRollbackIncomplete(RuntimeError):
    """Preserve the enclosing undo record until an uncertain change is inspected."""


def execute_native_editor_operation(
    project_root: str,
    database: AssetDatabase,
    operation_key: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    record_undo: bool = True,
) -> dict[str, Any]:
    catalog = native_editor_operation_catalog()
    operation = catalog.get(str(operation_key))
    if operation is None:
        raise KeyError(f"Unknown native editor operation: {operation_key}")
    params = dict(arguments or {})
    if not operation.mutates_project:
        # Match the planner's isolation for calculators that edit a supplied
        # object in memory, such as adding a key to a detached section.
        from tech_connector.services.engine_editor_operation_service import _DETACHED_CALCULATIONS
        if operation.method in _DETACHED_CALCULATIONS:
            from copy import deepcopy
            params = deepcopy(params)
    missing = [name for name in operation.required if params.get(name) in (None, "")]
    if missing:
        raise ValueError("Missing required arguments: " + ", ".join(missing))
    api = TCEditorAPI(project_root, database=database)
    method = getattr(api, operation.method)
    journal = NativeEditorUndoJournal(project_root, database)
    checkpoint_token = ""
    is_recovery = operation.method in {
        "undo_last_editor_operation",
        "redo_last_editor_operation",
    }
    from ..assets.collection_readback import ASSIGNMENTS, SAVED_PROPERTY_EDITS
    from ..assets import collection_state, saved_edit_readback
    from . import manifest_readback
    contract = SAVED_PROPERTY_EDITS.get(operation.method)
    owner_key = contract[1] if contract else "asset_id"
    if operation.method in saved_edit_readback.SAVED_EDITS:
        owner_key = saved_edit_readback.owner_key(operation.method)
    if operation.method in ASSIGNMENTS:
        owner_key = ASSIGNMENTS[operation.method][0]
    primary_asset_id = str(params.get(owner_key) or params.get("level_asset_id") or "")
    before_record = database.asset(primary_asset_id) if primary_asset_id else None
    before_revision = before_record.revision if before_record else None
    before_payload = before_identity = None
    from ..assets import effect_edit_service, effect_media_publication, mesh_lod_publication

    edit_service = next((module for module in (effect_edit_service, effect_media_publication, mesh_lod_publication)
                         if operation.method in module.METHODS), None)
    reimport = None
    if operation.method == "reimport_asset":
        # This API instance is scoped to one dispatch. Keep the same reviewed
        # source and registry revision across checkpointing and the actual swap.
        reimport = api.assets.review_reimport(primary_asset_id)
        if reimport.before.record != before_record:
            raise ValueError("Reimport target changed before the checkpoint.")
        api.assets._reviewed_reimport = reimport
    elif edit_service is not None:
        reimport = edit_service.review(project_root, params, operation.method)
        if reimport.before.record != before_record:
            raise ValueError("The selected asset changed before checkpointing.")
    elif operation.mutates_project and before_record and before_record.source_path.is_file():
        before_identity = _source_identity(before_record.source_path)
        before_payload = before_record.source_path.read_bytes()
    before_edges = database.dependency_edges(before_record.asset_id) if before_record else ()
    before_ids = set(database.asset_ids()) if operation.mutates_project else set()
    from ..assets import asset_batch_readback
    creation = (asset_batch_readback.current_review(operation.method, project_root, params, database)
                if operation.method in asset_batch_readback.OPERATIONS else None)
    relative_reader = None
    reservation = creation
    if operation.method == "transform_level_actors":
        from ..assets.level_readback import expected_transform_state
        relative_reader = api.inspect_level_change
        query = {"field": "transforms", "level_asset_id": primary_asset_id, "actor_ids": params["actor_ids"]}
        expected = expected_transform_state(relative_reader(**query), params)
    elif operation.method in saved_edit_readback.SAVED_EDITS:
        relative_reader = api.inspect_saved_edit
        query = {"asset_id": primary_asset_id, "operation": operation.method}
        expected, reservation = saved_edit_readback.prepare_saved_edit(
            relative_reader(**query), params, project_root=project_root)
    new_record = None
    collection_expected = manifest_expected = None
    from .editor_navigation_request_service import NAVIGATION_METHODS, review_handoff
    handoff = operation.method in NAVIGATION_METHODS
    dispatch_guard = reservation.guard() if reservation is not None else nullcontext()
    actor_check = None
    if operation.method == "apply_playable_world_part":
        # Prompt actions already reserve their identities and measure through
        # the submission journal. Direct native commands need the same proof.
        from ..authoring.level_actor_authoring_service import _has_actor_review
        if not _has_actor_review():
            from tech_connector.services.state_inspection import StateReader, _ActorInventoryCheck

            reader = StateReader("garden.actors.v1", lambda p: p["level_asset_id"],
                                 lambda: api.inspect_level_change(primary_asset_id, "actor_inventory"))
            actor_check = _ActorInventoryCheck(reader, {"write_args": {
                "operation": "editor." + operation.method, "params": params}})
            actor_check.capture()
            dispatch_guard = actor_check.guard()
    if edit_service is not None:
        dispatch_guard = reimport.guard()
    if handoff:
        bound = inspect.signature(method).bind(**params)
        bound.apply_defaults()
        dispatch_guard = review_handoff(project_root, operation.method, bound.arguments)
    package = None
    if operation.method in {"export_assets", "execute_bulk_asset_operation"}:
        from ..assets.package_readback import current_export
        package = current_export()
    if package is not None:
        package.require_match(operation.method, params)
    elif operation.method in manifest_readback.COLLECTION_PLANS:
        new_record = manifest_readback.collection_plan(project_root, operation.method, params)
        dispatch_guard = new_record.guard()
    elif operation.method in manifest_readback.OPERATIONS:
        original = manifest_readback.read(project_root, params, operation.method)
        dispatch_guard = manifest_readback.guard(project_root, params, operation.method, original)
        manifest_expected = manifest_readback.expected(original, params, operation.method)
    elif operation.method in collection_state.OPERATIONS:
        if "asset_ids" in params and not isinstance(params["asset_ids"], (str, bytes)):
            params["asset_ids"] = list(params["asset_ids"])
        original = collection_state.read(project_root, params, database=database)
        dispatch_guard = collection_state.guard(project_root, original["sha256"])
        collection_expected = collection_state.expected(original, params, operation.method)
    elif operation.mutates_project and not is_recovery and record_undo:
        checkpoint_token = journal.begin(operation.key, params)
    created = set()
    expected_states = {}
    registrations = {}

    def checkpoint_sources():
        sources = (creation.created_sources() if creation is not None
                   else getattr(registrations, "created_sources", {}))
        return {"created_sources": sources} if sources else {}

    try:
        # Direct editor callers can author a draft body by body. A native
        # transaction must persist a valid asset before it can be committed.
        joints = api._skeleton_joints(params["skeleton_id"]) if operation.method == "create_physics_asset" else None
        with dispatch_guard, database.track_registrations() as registrations:
            result = method(**params)
            if joints:
                api.auto_setup_physics_asset(result.asset_id, joints, include_leaf_joints=True)
        if reservation is not None and not reservation.owns(registrations):
            raise NativeRollbackIncomplete("The registered assets differ from the reviewed publication.")
        if relative_reader:
            from tech_connector.services.task_graph import same_value
            if not same_value(relative_reader(**query), expected):
                if operation.method == "transform_level_actors":
                    raise ValueError("Saved actor transforms or protected level data differ from the requested edit.")
                raise ValueError("Saved properties or protected document data differ from the requested edit.")
        serialized = _serialize_result(result)
        result_id_field = "asset_id"
        if isinstance(serialized, dict) and not serialized.get("asset_id") and serialized.get("level_asset_id"):
            result_id_field = "level_asset_id"
        result_asset_id = serialized.get(result_id_field) if isinstance(serialized, dict) else None
        affected_asset_id = str(result_asset_id or primary_asset_id)
        after_record = database.asset(affected_asset_id) if affected_asset_id else None
        if operation.mutates_project and not is_recovery:
            expected_states, created = _confirmed_assets(journal, registrations, before_ids)
            if (operation.method.startswith("create_") and result_asset_id
                    and affected_asset_id != primary_asset_id and affected_asset_id not in created):
                raise NativeRollbackIncomplete(
                    "Creation returned an asset without matching registration evidence. Inspect before retrying."
                )
        if new_record is not None:
            if not isinstance(serialized, dict):
                raise ValueError("Missing collection record after publication.")
            new_record.confirm(serialized)
            # The operation has saved an empty session. Its ongoing participant
            # status belongs to the document, not to the transport envelope.
            if "session_id" in serialized:
                serialized["session_status"] = serialized.pop("status")
        if operation.mutates_project and serialized is False:
            raise ValueError("The editor reported a failed operation.")
        if isinstance(serialized, dict):
            from tech_connector.services.execution_contracts import has_receipt_fields, receipt_problem
            issue = (receipt_problem(serialized, require_signal=False)
                     if operation.mutates_project or has_receipt_fields(serialized) else "")
            if issue:
                raise ValueError(str(serialized.get("error") or issue))
        # Non-asset commands can change runtime state or external files. They
        # require evidence too, even though they do not participate in asset undo.
        verified = operation.context_read_safe or handoff
        observation = ({"reader": "garden.navigation_queue.v1", "passed": True,
                        "scope": "queued_request", "live_editor_verified": False} if handoff else {})
        if operation.mutates_project and not affected_asset_id:
            # A self-reported success without an independently captured
            # change is not a verified project edit.
            verified = (is_recovery or bool(expected_states)) and isinstance(serialized, dict) and serialized.get("verified") is True
        if operation.mutates_project and affected_asset_id:
            if not after_record or not after_record.source_path.is_file():
                raise ValueError("Native change has no persisted asset for verification.")
            validation = AssetOperationsService(project_root, database).validate_asset(after_record.asset_id)
            errors = [item for item in validation.issues if item.severity == "error"]
            if errors:
                raise ValueError("Native operation failed post-edit validation: "
                                 + "; ".join(item.message for item in errors))
            verified = affected_asset_id in expected_states
        if operation.mutates_project and not is_recovery:
            if reimport is not None:
                outputs = set(getattr(reimport, "created_ids", ()))
                if created != outputs or set(expected_states) != outputs | {primary_asset_id}:
                    raise NativeRollbackIncomplete("Reimport did not register exactly the reviewed assets.")
                if edit_service is effect_media_publication and not reimport.matches_result(serialized):
                    raise NativeRollbackIncomplete("The media result differs from its approved output.")
                reimport.confirm(database, affected_asset_id)
                observation = {"reader": "garden.reimport.v1", "passed": True}
            elif creation is not None:
                creation.confirm()
                if not creation.matches_result(serialized):
                    raise NativeRollbackIncomplete("The published identities differ from the returned asset references.")
                observation = {"reader": "garden.creation.v1", "passed": True}
            elif operation.method in asset_batch_readback.OPERATIONS:
                observation = {"reader": "garden.creation.v1", "passed": False,
                               "reason": "No independent comparison for this asset configuration."}
            elif package is not None:
                package.confirm()
                observation = {"reader": "garden.package.v1", "passed": True}
            elif new_record is not None:
                observation = {"reader": "garden.document.v1", "passed": True}
            elif manifest_expected is not None:
                observed = manifest_readback.read(project_root, params, operation.method)
                if {k:v for k,v in observed.items() if k != "sha256"} != manifest_expected:
                    raise ValueError("Saved manifest or its source data differ from the reviewed inputs.")
                observation = {"reader": "garden.manifest.v1", "passed": True}
            elif collection_expected is not None:
                observed = collection_state.read(project_root, params, database=database)
                if observed != collection_expected:
                    raise ValueError("Saved collection or protected document data differ from the requested edit.")
                observation = {"reader": "garden.collection.v1", "passed": True}
            elif actor_check is not None:
                if affected_asset_id != primary_asset_id or set(expected_states) != {primary_asset_id}:
                    raise ValueError("The editor did not modify exactly the reviewed level.")
                actor_check.require("observed")
                observation = {"reader": actor_check.reader.version, "passed": True}
            elif relative_reader:
                if affected_asset_id != primary_asset_id:
                    raise ValueError("Editor returned a different asset from the verified target.")
                observation = {"reader": "editor." + relative_reader.__name__, "passed": True}
            else:
                observation = _read_registered_effect(project_root, database, operation.method, params,
                                                      affected_asset_id, expected_states, result_id_field)
            if not observation and (len(expected_states) > 1 or checkpoint_sources()):
                # A valid primary asset cannot prove an entire generated project.
                # Keep the checkpoint available for the files we actually own.
                observation = {
                    "passed": False, "scope": "tracked_assets_and_sources_only",
                    "reason": "No independent comparison covers the complete output set.",
                }
            if observation:
                verified = observation["passed"]
        undo = (journal.commit(checkpoint_token, created=created, expected_states=expected_states, **checkpoint_sources())
                if checkpoint_token and expected_states else None)
        if checkpoint_token and not expected_states:
            journal.discard(checkpoint_token)
    except Exception as exc:
        if not operation.mutates_project or is_recovery or isinstance(exc, NativeRollbackIncomplete):
            raise
        try:
            if registrations:
                if reservation is not None and not reservation.owns(registrations):
                    raise NativeRollbackIncomplete("Conflicting asset registration. Inspect before rollback.")
                if not checkpoint_token:
                    raise NativeRollbackIncomplete("Unconfirmed change in a grouped edit.")
                if not expected_states:
                    expected_states, created = _confirmed_assets(journal, registrations, before_ids)
                journal.commit(checkpoint_token, created=created, expected_states=expected_states, **checkpoint_sources())
                journal.undo(checkpoint_token, rollback=True)
            elif reimport is not None:
                # The paired file exchange handles rollback and crash reconciliation.
                # Never apply an unrelated in-memory payload after a conflict.
                if database.pending_imports(before_record.source_path):
                    raise NativeRollbackIncomplete("An interrupted import requires reconciliation.")
            elif before_record is not None:
                _restore_asset_checkpoint(database, before_record, before_payload, before_edges, before_identity)
            elif set(database.asset_ids()) != before_ids:
                raise NativeRollbackIncomplete("Unattributed inventory change. Inspect before resuming.")
        except Exception as recovery:
            raise NativeRollbackIncomplete(f"Native rollback incomplete ({checkpoint_token}): {recovery}") from exc
        if checkpoint_token:
            journal.discard(checkpoint_token)
        raise
    return {
        "schema": "tech_connector.native_editor_operation.v1",
        "operation": operation.key,
        "method": operation.method,
        "arguments": params,
        "mutates_project": operation.mutates_project,
        "affected_asset_id": affected_asset_id,
        "created_asset_ids": sorted(created),
        **checkpoint_sources(),
        "expected_states": expected_states,
        "effect_inspection": observation,
        "before_revision": before_revision,
        "after_revision": after_record.revision if after_record else None,
        "verified": verified,
        "requires_reconciliation": not verified,
        "post_edit_validation": ("unverified" if not verified else "passed" if operation.mutates_project else "not_required"),
        "undo_token": str((undo or {}).get("token") or ""),
        "undo_available": bool(undo and undo.get("recoverable")),
        **({"undo_scope": "tracked_assets_and_sources_only"}
           if observation.get("scope") == "tracked_assets_and_sources_only" else {}),
        "result": serialized,
    }


def _read_registered_effect(root, database, method, params, asset_id, expected_states, result_id_field):
    """Use the same independent postconditions for direct and planned operations.

    A result ID can locate a captured resource but can never supply its fields.
    Unsupported argument forms remain unverified and are never inferred from
    an acknowledgement, a file's existence or an asset validator.
    """
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry

    key = "editor." + method
    writer = editor_operation_registry(only=key).get(key)
    if not writer or not writer.inspection:
        return {}
    from tech_connector.services.action_execution_engine import ActionExecutionEngine, SupervisedActionResult
    from tech_connector.services.execution_progress import _registry_checks_match
    from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations

    contract = writer.inspection
    reader = contract["operation"]
    observer = editor_operation_registry(only=reader).get(reader)
    unsupported = {"reader": reader, "passed": False, "reason": "No complete independent check for these inputs."}
    if not observer or observer.mutates_project or not observer.context_read_safe:
        return unsupported
    action = {"type": "execute_dcc", "id": "write", "args": {
        "host": "tech_connector", "operation": key, "params": _serialize_result(params)}}
    plan = _direct_observations([action], "")
    if len(plan) != 2:
        return unsupported
    query = plan[1]
    if (query.get("type") != "query_dcc" or query["args"]["operation"] != reader
            or not query.get("expected_outcomes") or not _registry_checks_match(query, action)):
        return unsupported
    arguments = dict(query["args"]["params"])
    for argument, field in contract.get("result_params", {}).items():
        # Resolve only the exact identity that the journal just validated.
        if field != result_id_field or asset_id not in expected_states:
            return unsupported
        arguments[argument] = asset_id
    with AssetDatabase.read_only_snapshot(database.database_path, cache_root=database.cache_root) as snapshot:
        api = TCEditorAPI(root, database=snapshot)
        actual = _serialize_result(getattr(api, reader.removeprefix("editor."))(**arguments))
    result = SupervisedActionResult(action_id=query["id"], action_type="query_dcc",
                                    expected_outcomes=query["expected_outcomes"])
    checks = ActionExecutionEngine._validate_expected_outcomes(query, {"result": actual}, result)
    if not checks:
        return unsupported
    failures = [check.get("name", "unknown") for check in checks if not check.get("passed")]
    if failures:
        raise ValueError(f"Saved outcome differs from {key} after {reader}: " + ", ".join(failures))
    return {"reader": reader, "passed": True, "checks": len(checks)}


def _confirmed_assets(journal, registrations, before_ids):
    """A returned ID alone does not confer ownership of a new or pre-existing asset."""
    states, created = {}, set()
    for key, recorded in registrations.items():
        observed = journal.expected_state(key)
        if (not observed or any(observed.get(k) != v for k, v in recorded.items() if k != "created")
                or hasattr(registrations, "matches_files") and not registrations.matches_files(key)):
            raise NativeRollbackIncomplete(f"Registered asset changed during execution: {key}")
        if recorded["created"]:
            if key in before_ids:
                raise NativeRollbackIncomplete(f"Existing asset was recreated during execution: {key}")
            created.add(key)
        elif key not in before_ids:
            raise NativeRollbackIncomplete(f"Another writer registered {key} during execution.")
        states[key] = observed
    return states, created


def _source_identity(path):
    from ..assets.asset_database_service import _file_hash

    stat = path.stat()
    sidecar = path.with_name(path.name + ".tcmeta")
    if path.is_symlink() or sidecar.is_symlink():
        raise NativeRollbackIncomplete("Redirected asset requires manual reconciliation.")
    return stat.st_dev, stat.st_ino, _file_hash(sidecar) if sidecar.exists() else None


def _restore_asset_checkpoint(
    database: AssetDatabase,
    record: Any,
    payload: bytes | None,
    edges: Any,
    before_identity: tuple,
) -> None:
    """Handle pre-registration failures without clobbering a new saved asset."""
    if record is None:
        return
    from tech_connector.services.project_edit.publication import write_reviewed_file

    if payload is None or not record.source_path.is_file():
        raise NativeRollbackIncomplete("Missing asset source or original snapshot.")
    with database.recovery_batch() as batch:
        if batch.asset(record.asset_id) != record or tuple(batch.dependency_edges(record.asset_id)) != tuple(edges):
            raise NativeRollbackIncomplete("The registered asset changed during execution.")
        if before_identity != _source_identity(record.source_path):
            raise NativeRollbackIncomplete("The asset file was replaced or its sidecar changed during execution.")
        current = record.source_path.read_bytes()
        if current == payload:
            return
        # Preserve readable versions and all binary edits until ownership is known.
        # An incomplete, unregistered document is saved for manual recovery before
        # putting the last valid authored version back in its place.
        try:
            original = json.loads(payload)
            broken = json.loads(current)
        except (ValueError, UnicodeError):
            raise NativeRollbackIncomplete("Unregistered asset edits require reconciliation.")
        if (not isinstance(original, dict) or not isinstance(original.get("properties"), dict)
                or not isinstance(broken, dict) or "properties" in broken):
            raise NativeRollbackIncomplete("Asset changed during the operation. Inspect before restoring.")
        import uuid

        recovery = database.database_path.parent / "native_undo" / "unregistered"
        recovered = recovery / (uuid.uuid4().hex + ".bin")
        write_reviewed_file(recovered, None, current)
        write_reviewed_file(record.source_path, current, payload)
        if record.source_path.read_bytes() != payload:
            raise NativeRollbackIncomplete(f"Restoration changed again. Captured version at {recovered}.")


def _serialize_result(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _serialize_result(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_serialize_result(item) for item in value]
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _serialize_result(value.to_dict())
    if is_dataclass(value):
        return _serialize_result(asdict(value))
    return {"type": type(value).__name__, "repr": repr(value)}


__all__ = [
    "NativeEditorOperation",
    "execute_native_editor_operation",
    "native_editor_operation",
    "native_editor_operation_catalog",
    "native_editor_operation_from_explicit_label",
    "native_editor_operation_from_text",
]
