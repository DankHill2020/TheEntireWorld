"""Typed prompt surface for the Tech Connector native Editor Python API."""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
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


READ_ONLY_PREFIXES = (
    "get_", "validate_", "verify_", "preview_", "preflight_", "query_", "plan_", "assess_", "audit_", "evaluate_", "inspect_", "list_", "find_", "resolve_",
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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@lru_cache(maxsize=1)
def native_editor_operation_catalog() -> dict[str, NativeEditorOperation]:
    operations: dict[str, NativeEditorOperation] = {}
    for name, member in inspect.getmembers(TCEditorAPI, predicate=inspect.isfunction):
        if name.startswith("_"):
            continue
        signature = inspect.signature(member)
        required = []
        optional = []
        for parameter in signature.parameters.values():
            if parameter.name == "self" or parameter.kind in {parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD}:
                continue
            (required if parameter.default is inspect.Parameter.empty else optional).append(parameter.name)
        doc = inspect.getdoc(member) or ""
        operations[f"native.{name}"] = NativeEditorOperation(
            key=f"native.{name}",
            method=name,
            required=tuple(required),
            optional=tuple(optional),
            signature=str(signature),
            mutates_project=not name.startswith(READ_ONLY_PREFIXES),
            description=doc.splitlines()[0] if doc else name.replace("_", " ").capitalize(),
        )
    return operations


@lru_cache(maxsize=512)
def native_editor_operation(operation_key: str) -> NativeEditorOperation | None:
    """Resolve one operation without paying the full catalog's first-use cost."""

    key = str(operation_key or "")
    if not key.startswith("native."):
        return None
    method_name = key.removeprefix("native.")
    member = getattr(TCEditorAPI, method_name, None)
    if not inspect.isfunction(member):
        return None
    signature = inspect.signature(member)
    required: list[str] = []
    optional: list[str] = []
    for parameter in signature.parameters.values():
        if parameter.name == "self" or parameter.kind in {parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD}:
            continue
        (required if parameter.default is inspect.Parameter.empty else optional).append(parameter.name)
    doc = inspect.getdoc(member) or ""
    return NativeEditorOperation(
        key=key,
        method=method_name,
        required=tuple(required),
        optional=tuple(optional),
        signature=str(signature),
        mutates_project=not method_name.startswith(READ_ONLY_PREFIXES),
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
    if "game template" in normalized or any(phrase in normalized for phrase in (
        "fighting game", "third person game", "first person game", "side scroller game",
        "top down game", "vehicle game", "8 bit platformer",
    )):
        if any(term in normalized for term in ("create", "make", "start", "new", "generate")):
            return "native.create_game_project_from_template"
        if any(term in normalized for term in ("list", "show", "available", "which", "what")):
            return "native.available_game_templates"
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
            + 0.2 * (len(shared) / max(1, len(signature)))
            + 0.1 * (len(method_shared) / len(query))
        )
        ranked.append((score, key))
    ranked.sort(reverse=True)
    if not ranked:
        return ""
    best_score, best_key = ranked[0]
    second_score = ranked[1][0] if len(ranked) > 1 else 0.0
    return best_key if best_score >= 0.64 and best_score - second_score >= 0.05 else ""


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
    primary_asset_id = str(
        params.get("asset_id") or params.get("level_asset_id") or ""
    )
    before_record = database.asset(primary_asset_id) if primary_asset_id else None
    before_revision = before_record.revision if before_record else None
    before_payload = before_record.source_path.read_bytes() if before_record and before_record.source_path.is_file() else None
    before_edges = database.dependency_edges(before_record.asset_id) if before_record else ()
    if operation.mutates_project and not is_recovery and record_undo:
        checkpoint_token = journal.begin(operation.key, params)
    try:
        result = method(**params)
    except Exception:
        if checkpoint_token:
            journal.discard(checkpoint_token)
        _restore_asset_checkpoint(database, before_record, before_payload, before_edges)
        raise
    serialized = _serialize_result(result)
    result_asset_id = (
        serialized.get("asset_id") or serialized.get("level_asset_id")
        if isinstance(serialized, dict) else None
    )
    affected_asset_id = str(
        result_asset_id if result_asset_id not in (None, "") else primary_asset_id
    )
    after_record = database.asset(affected_asset_id) if affected_asset_id else None
    verified = True
    if operation.mutates_project and affected_asset_id:
        verified = bool(after_record and after_record.source_path.is_file())
        if verified and after_record is not None:
            validation = AssetOperationsService(project_root, database).validate_asset(after_record.asset_id)
            errors = [item for item in validation.issues if item.severity == "error"]
            if errors:
                if before_record is not None:
                    _restore_asset_checkpoint(database, before_record, before_payload, before_edges)
                else:
                    try:
                        AssetOperationsService(project_root, database).delete_asset(after_record.asset_id)
                    except Exception:
                        pass
                if checkpoint_token:
                    journal.discard(checkpoint_token)
                raise ValueError(
                    "Native operation failed post-edit validation: "
                    + "; ".join(item.message for item in errors)
                )
    undo = journal.commit(checkpoint_token) if checkpoint_token else None
    return {
        "schema": "tech_connector.native_editor_operation.v1",
        "operation": operation.key,
        "method": operation.method,
        "arguments": params,
        "mutates_project": operation.mutates_project,
        "affected_asset_id": affected_asset_id,
        "before_revision": before_revision,
        "after_revision": after_record.revision if after_record else None,
        "verified": verified,
        "post_edit_validation": "passed" if operation.mutates_project and affected_asset_id else "not_required",
        "undo_token": str((undo or {}).get("token") or ""),
        "undo_available": bool(undo and undo.get("recoverable")),
        "result": serialized,
    }


def _restore_asset_checkpoint(
    database: AssetDatabase,
    record: Any,
    payload: bytes | None,
    edges: Any,
) -> None:
    if record is None or payload is None:
        return
    record.source_path.parent.mkdir(parents=True, exist_ok=True)
    record.source_path.write_bytes(payload)
    database.register_asset(
        record.source_path,
        record.asset_type,
        asset_id=record.asset_id,
        metadata=record.metadata,
        dependencies=edges,
    )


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
