"""Lower event and actor effects to the same portable native instruction stream."""

from __future__ import annotations

import hashlib
from graphlib import CycleError, TopologicalSorter
import json
import math
from pathlib import Path

from ..assets.effect_asset_service import EFFECT_RUNTIME_SCHEMA, compile_effect_payload, emission_schedule
from .player_graph_arguments import _graph_arguments
from .player_record_values import _encode, stable_runtime_asset_id


def _record(kind, *values):
    def field(value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"Non-finite {kind} attribute")
        return _encode(str(value))
    return "\t".join(field(value) for value in (kind, *values))


def _limits(value):
    if isinstance(value, (int, float)):
        return float(value), float(value)
    low, high = map(float, value)
    if high < low:
        raise ValueError("Effect range is reversed")
    return low, high


def _pack_emitters(pack, names):
    modes = {"dust_burst": "sprite", "exposure_pulse": "flash",
             "screen_vignette": "vignette", "light_flicker": "light"}
    for item in pack["effects"]:
        if item["event"] not in names:
            continue
        mode = modes[item["kind"]]
        dust = mode == "sprite"
        yield {"count": 18 if dust else 1, "lifetime": item["duration"],
               "velocity": [0.15, 1.2] if dust else 0, "size": [0.04, 0.14] if dust else 1.5,
               "shape": "hemisphere", "color": [*item.get("color", [1,1,1]), item.get("intensity", 0.65)],
               "renderers": [{"type": mode, "blend": "additive" if mode in ("light", "flash") else "alpha"}]}


def _emitter_records(row, default_renderers, notes, system_duration=1.0, system_loop=False):
    shape = row.get("spawn_shape") or {"type": row.get("shape", "point")}
    rate, bursts = emission_schedule(row)
    if row.get("event_only"):
        # Ignore even the rate and bursts contributed by emitter modules.
        rate, bursts = 0, []
    elif row.get("count"):
        bursts.append({"time": 0, "count": int(row["count"])})
    base = {}
    velocity = [0, 0, 0]
    forces = []
    rotation = (0, 0)
    speed = _limits(row.get("velocity", 0))
    colors, sizes = [], []
    for stack in (row.get("module_stacks") or {}).values():
        for module in stack:
            if not module.get("enabled", True):
                continue
            kind = module["type"]
            params = module.get("parameters", {})
            if kind == "initialize":
                base.update(params)
            elif kind == "add_velocity":
                velocity = [a + b for a, b in zip(velocity, params.get("velocity", [0, 0, 0]), strict=True)]
                speed = tuple(a+b for a,b in zip(speed, _limits(params.get("random_speed", 0))))
            elif kind == "rotation":
                rotation = _limits(params.get("rate", (-1, 1)))
            elif kind in {"gravity", "drag", "point_attractor", "vortex", "curl_noise", "orbit"}:
                strength = {"drag": params.get("amount", 1), "orbit": params.get("speed", 1),
                            "curl_noise": params.get("strength", 2)}.get(kind, params.get("strength", 5))
                forces.append(_record("FX_FORCE", kind, strength, params.get("frequency", 2),
                                      *params.get("vector", params.get("center", [0, -9.81, 0] if kind == "gravity" else [0,0,0])),
                                      *params.get("axis", [0,1,0])))
            elif kind == "color_over_life":
                colors = params["colors"]
            elif kind == "size_over_life":
                sizes = params["curve"]
            elif kind not in ("spawn_rate", "spawn_burst"):
                raise ValueError(f"Native FX module {kind!r} requires a bake or another execution backend")

    life = _limits(base.get("lifetime", row.get("lifetime", 1)))
    diameter = 2 * float(base.get("radius", 0.025 if base else 0.5))
    width = [n * diameter for n in _limits(base.get("size", row.get("size", 1)))]
    mode = shape["type"]
    if mode == "torus":
        mode = "ring"
    radius = shape.get("radius", 1 if "spawn_shape" in row and mode in ("sphere", "box", "ring") else 0)
    if mode == "sphere" and shape.get("surface"):
        mode = "shell"
    if mode not in {"point", "sphere", "shell", "cone", "box", "disc", "hemisphere", "ring", "beam", "line"}:
        raise ValueError(f"Unsupported native FX shape {mode!r}")
    yield _record("FX_EMITTER", mode, int(row.get("capacity", 32768)), rate, int(bool(row.get("local_space"))),
                  *life, *speed, *width, *shape.get("center", [0, 0, 0]),
                  *shape.get("extent", [radius] * 3), *velocity,
                  *shape.get("axis", [0,1,0]), shape.get("angle", 25),
                  shape.get("speed", 1 if mode == "cone" and "spawn_shape" in row else 0),
                  row.get("duration", system_duration), int(bool(row.get("loop", system_loop)) and not row.get("event_only")),
                  *rotation, shape.get("thickness", 0.05))
    if mode in {"beam", "line"}:
        yield _record("FX_LINE", *shape.get("start", [-1,0,0]), *shape.get("end", [1,0,0]), shape.get("jitter", 0))
    yield from forces
    for burst in bursts:
        yield _record("FX_BURST", burst["time"], burst["count"])
    if not colors:
        color = list(base.get("color", row.get("color", [1,1,1,1])))
        colors = [[0, color], [1, [*color[:3], 0]]]
    for t, color in colors:
        yield _record("FX_COLOR", t, *color[:3], color[3] if len(color) == 4 else 1)
    for t, size in sizes:
        yield _record("FX_SIZE", t, size)
    for draw in row.get("renderers", default_renderers):
        if not draw.get("enabled", True):
            continue
        kind = draw["type"]
        if kind == "ribbon":
            notes.add("Native ribbon playback uses velocity-aligned streaks without persistent history")
            kind = "streak"
        if draw.get("material_mode") == "refractive":
            notes.add("Native refractive particles use alpha blending without scene refraction")
        if kind == "volume_sprite":
            notes.add("Volume sprites use depth-faded particle billboards without lighting a 3D volume")
            kind = "sprite"
        if kind not in {"sprite", "light", "streak", "flash", "vignette", "beam"}:
            raise ValueError(f"Native FX renderer {kind!r} requires a bake or another execution backend")
        blend = draw.get("blend_mode", draw.get("blend", "alpha"))
        if blend not in ("alpha", "additive"):
            raise ValueError(f"Unsupported native FX blend {blend!r}")
        yield _record("FX_DRAW", kind, int(blend == "additive"), int(bool(draw.get("soft_particles", True))),
                      float(draw.get("size_scale", 1)))
        if draw.get("light") and kind != "light":
            notes.add("Particle lights use a glow pass without lighting nearby geometry")
            yield _record("FX_DRAW", "light", 1, 1, 3)


def _effect_records(data, key, digest, names, notes):
    schema = data.get("schema")
    if schema == "tech_connector.template_effect_pack.v1":
        emitters = list(_pack_emitters(data, names))
    elif schema in (EFFECT_RUNTIME_SCHEMA, "tech_connector.effect_system.v1"):
        emitters = [row for row in data["emitters"] if row.get("enabled", True)]
    else:
        raise ValueError(f"Unsupported gameplay effect format {schema!r}")
    if not emitters:
        raise ValueError(f"No active emitters for gameplay effect {key}")
    for feature in ("data_channel_bindings", "warmup"):
        value = data.get(feature)
        if (value.get("seconds") if feature == "warmup" and isinstance(value, dict) else value):
            raise ValueError(f"Native FX {feature} requires a bake")
    yield _record("FX_SYSTEM", key, digest, data.get("duration", 1),
                  int(bool(data.get("loop"))), data.get("simulation", {}).get("seed", 1))
    identifiers = {row.get("id", i): i for i, row in enumerate(emitters)}
    if len(identifiers) != len(emitters):
        raise ValueError("Duplicate native FX emitter identity")
    links = {}
    for binding in data.get("event_bindings", ()):
        if not binding.get("enabled", True):
            continue
        if binding.get("event_type") != "death":
            raise ValueError(f"Native FX event {binding.get('event_type')!r} requires a bake")
        start = identifiers.get(binding.get("source_emitter"))
        end = identifiers.get(binding.get("target_emitter"))
        if start is None or end is None:
            raise ValueError("Invalid FX link to a missing or disabled emitter")
        links.setdefault(start, set()).add(end)
    try:
        TopologicalSorter(links).prepare()
    except CycleError as exc:
        raise ValueError("Native FX death events cannot recursively spawn their own emitter") from exc
    reachable = {i for i, e in enumerate(emitters) if not e.get("event_only")}
    pending = list(reachable)
    while pending:
        for child in links.get(pending.pop(), ()):
            if child not in reachable:
                pending.append(child)
                reachable.add(child)
    if len(reachable) != len(emitters):
        raise ValueError("Native FX event-only emitter is unreachable")
    for row in emitters:
        yield from _emitter_records(row, data.get("renderers", ()), notes,
                                    data.get("duration", 1.0), data.get("loop", False))
    for binding in data.get("event_bindings", ()):
        if binding.get("enabled", True):
            yield _record("FX_DEATH", identifiers[binding["source_emitter"]],
                          identifiers[binding["target_emitter"]], binding.get("spawn_count", 1),
                          binding.get("inherit_velocity", 0))


def _effect_path(scene: Path, ref: str, declared: str) -> Path:
    """Use the same resolution rules when cooking and rechecking a PIE snapshot."""
    path = Path(declared)
    if path.is_absolute():
        if path.is_file():
            return path
    else:
        for parent in scene.parents:
            if (parent / path).is_file():
                return parent / path
        from ..assets.asset_database_service import AssetDatabase

        for parent in scene.parents:
            indexed = False
            for name in ("assets.sqlite3", "assets.sqlite"):
                registry = parent / ".tech_connector" / name
                if not registry.is_file():
                    continue
                indexed = True
                with AssetDatabase.read_only_snapshot(registry) as db:
                    asset = db.asset(ref)
                if asset and asset.asset_type == "tc.effect_system" and asset.source_path.is_file():
                    return asset.source_path
            if indexed:
                break
    raise ValueError(f"Missing gameplay effect asset {ref}")


def effect_sources_match(scene: Path, sources: object) -> bool:
    """Recheck raw bytes, including in-place edits and changed registry bindings."""
    if not isinstance(sources, dict):
        return False
    for ref, signature in sources.items():
        if not isinstance(signature, dict) or not isinstance(signature.get("source"), str):
            return False
        try:
            path = _effect_path(scene, ref, signature["source"])
            if str(path) != signature.get("path") or hashlib.sha256(path.read_bytes()).hexdigest() != signature.get("sha256"):
                return False
        except (OSError, ValueError):
            return False
    return True


def formation_fields(parameters, entities):
    """Resolve one editable component's target. Progress uses normalized particle age."""
    formation = parameters.get("formation")
    if "formation" not in parameters:
        return ()
    if not isinstance(formation, dict) or set(formation) - {"target", "start", "finish"}:
        raise ValueError("A formation needs target, start and finish.")
    target = formation.get("target")
    start, finish = formation.get("start", 0.), formation.get("finish", .65)
    if (not isinstance(target, str) or not target.strip() or
            any(type(x) not in (int, float) for x in (start, finish)) or not 0 <= start < finish <= 1):
        raise ValueError("Use an actor name with 0 ≤ formation start < finish ≤ 1.")
    matches = [row for row in entities if row.get("name") == target]
    if len(matches) != 1 or not str((matches[0].get("render") or {}).get("mesh", "")).lower().endswith(".obj"):
        raise ValueError(f"Formation requires a unique static or skinned OBJ actor named {target!r}.")
    return target, start, finish


def prepare_effects(source: Path, runtime, entities, graphs, *, sources=None):
    """Resolve source identities once per cook, including unsaved editor actor bindings."""
    records, notes, files, programs = [], set(), {}, set()
    declarations = {str(a["id"]): str(a["source"]) for a in runtime.get("assets", ()) if a.get("id") and a.get("source")}

    def resolve(ref, prefix=""):
        if not ref or ref.startswith("@graph:"):
            raise ValueError("Native gameplay effects require a concrete effect asset")
        if ref not in files:
            declared = declarations.get(ref, ref)
            path = _effect_path(source, ref, declared)
            payload = path.read_bytes()
            if sources is not None:
                sources[ref] = {"source": declared, "path": str(path), "sha256": hashlib.sha256(payload).hexdigest()}
            data = json.loads(payload)
            properties = data.get("properties") if path.suffix.lower() == ".tcfx" else None
            if data.get("schema") == "tech_connector.effect_system.v1" and any(
                    "emitter_id" in e or "modules" in e for e in data.get("emitters", ())):
                # Raw Python systems and compact template bursts share the v1 name.
                # Reuse the asset cooker for the full representation.
                properties = dict(data, simulation={"seed": data.get("deterministic_seed", 1)})
            if properties is not None:
                payload = compile_effect_payload(properties, platform="desktop", quality="realtime")
                data = json.loads(payload)
            files[ref] = data, hashlib.sha256(payload).hexdigest()
        data, digest = files[ref]
        names = sorted({row["event"] for row in runtime.get("presentation_event_bindings", ())
                        if row["asset_type"] == "effect" and row["runtime_event_prefix"] == prefix}
                       ) if data.get("schema") == "tech_connector.template_effect_pack.v1" else []
        key = stable_runtime_asset_id("effect", digest + json.dumps(names))
        if key not in programs:
            records.extend(_effect_records(data, key, digest, names, notes))
            programs.add(key)
        return key

    for i, (phase, instruction) in enumerate(graphs):
        if instruction.get("operation") == "event.impact":
            impact = _graph_arguments("event.impact", instruction)
            if len(impact) != 12 or not str(impact[0]).strip():
                raise ValueError("Supply a named impact with the hit point, surface normal and impulse")
            numbers = impact[5:]
            if not any(str(x).startswith("@graph:") for x in numbers):
                x, y, z, nx, ny, nz, impulse = map(float, numbers)
                if (not all(math.isfinite(v) for v in (x, y, z, nx, ny, nz, impulse))
                        or nx*nx + ny*ny + nz*nz <= 1e-12 or impulse < 0):
                    raise ValueError("Invalid impact point, normal or impulse")
        if instruction.get("operation") != "presentation.event_fx":
            continue
        values = list(_graph_arguments("presentation.event_fx", instruction, resolve_assets=False))
        if len(values) < 9 or not values[0]:
            raise ValueError("Gameplay effect requires an event prefix, assets, target, tint, duration and size")
        values[2] = resolve(str(values[2]), str(values[0]))
        graphs[i] = phase, dict(instruction, arguments=values)
    for actor in entities:
        for component in actor.get("components") or ():
            if component.get("type") != "effect" or not component.get("enabled", True):
                continue
            ref = str(component["effect_asset_id"])
            key = resolve(ref)
            params = component.get("parameters") or {}
            extra = set(params) - {"intensity", "tint", "size_scale", "formation"}
            if extra:
                raise ValueError(f"Unsupported native effect overrides {sorted(extra)}")
            tint = [float(x)*float(params.get("intensity", 1)) for x in params.get("tint", [1,1,1])]
            records.append(_record("FX_BIND", key, actor["name"], component.get("socket_name") or "",
                                   *tint, float(params.get("size_scale", 1)), *formation_fields(params, entities)))
    # A feedback declaration observes the completed phase. Preserve the relative
    # order of all producers, including events after a declaration in the graph.
    if programs:
        graphs.sort(key=lambda item: item[1].get("operation") == "presentation.event_fx")
    return records, sorted(notes)
