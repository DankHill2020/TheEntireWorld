"""PhysicsAsset helpers for AI Studio Unreal operations."""

from __future__ import annotations

import json
import math
import re


def _decode(value):
    """Normalize reflected bridge JSON without hiding malformed receipts."""

    if isinstance(value, dict):
        return value
    if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[1], dict):
        return value[1]
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    raise TypeError("Physics bridge returned a non-object receipt: " + repr(value))


def _result(**payload):
    return json.dumps(payload, indent=2, default=str)


def _asset(unreal, asset_path):
    asset = unreal.EditorAssetLibrary.load_asset(asset_path)
    if not asset:
        raise ValueError(f"Physics asset not found: {asset_path}")
    return asset


def _bridge(unreal):
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    if not bridge:
        raise RuntimeError("AIStudioBridgeLibrary is unavailable; install/enable AIStudioBridge and restart Unreal.")
    return bridge


def list_bodies(asset_path):
    import unreal

    inspected = _decode(_bridge(unreal).inspect_physics_asset(asset_path))
    return _result(
        ok=bool(inspected.get("ok")),
        status=inspected.get("status"),
        asset_path=asset_path,
        bodies=list(inspected.get("bodies") or []),
        count=int(inspected.get("body_count") or 0),
    )


def list_constraints(asset_path):
    import unreal

    inspected = _decode(_bridge(unreal).inspect_physics_asset(asset_path))
    return _result(
        ok=bool(inspected.get("ok")),
        status=inspected.get("status"),
        asset_path=asset_path,
        constraints=list(inspected.get("constraints") or []),
        count=int(inspected.get("constraint_count") or 0),
    )


def _require_persisted_edit(save):
    if save is not True:
        raise ValueError("This Unreal physics bridge always saves property edits. Transient edits are unsupported.")


def set_body_property(asset_path, body_name, property_name, value, save=True, value_type="auto"):
    _require_persisted_edit(save)
    import unreal

    return _bridge(unreal).set_physics_body_property(
        asset_path,
        unreal.Name(str(body_name)),
        unreal.Name(str(property_name)),
        json.dumps(value),
    )


def set_constraint_property(asset_path, constraint_name, property_name, value, save=True, value_type="auto"):
    _require_persisted_edit(save)
    import unreal

    return _bridge(unreal).set_physics_constraint_property(
        asset_path,
        unreal.Name(str(constraint_name)),
        unreal.Name(str(property_name)),
        json.dumps(value),
    )


def set_profile_property(
    asset_path: str,
    profile_name: str,
    property_name: str,
    value,
    save: bool = True,
    value_type: str = "auto",
) -> str:
    _require_persisted_edit(save)
    import unreal

    return _bridge(unreal).set_physics_profile_property(
        asset_path,
        unreal.Name(str(profile_name)),
        unreal.Name(str(property_name)),
        json.dumps(value),
    )


def list_profiles(asset_path: str) -> str:
    import unreal

    return _bridge(unreal).list_physics_profiles(asset_path)


def add_profile(
    asset_path: str,
    profile_name: str,
    profile_type: str = "constraint",
    assign_all: bool = True,
) -> str:
    import unreal

    return _bridge(unreal).add_physics_profile(
        asset_path,
        unreal.Name(str(profile_name)),
        str(profile_type),
        bool(assign_all),
    )


def remove_profile(asset_path: str, profile_name: str, profile_type: str = "constraint") -> str:
    import unreal

    return _bridge(unreal).remove_physics_profile(
        asset_path,
        unreal.Name(str(profile_name)),
        str(profile_type),
    )


def create_physics_asset(skeletal_mesh_path: str, save_path: str = "", assign_to_mesh: bool = True) -> str:
    import unreal

    if not save_path:
        package_path = skeletal_mesh_path.rsplit(".", 1)[0]
        directory, _, asset_name = package_path.rpartition("/")
        save_path = f"{directory}/PHYS_{asset_name}"
    return _bridge(unreal).create_physics_asset(skeletal_mesh_path, save_path, bool(assign_to_mesh))


def add_body(physics_asset_path: str, bone_name: str, shape_type: str = "capsule") -> str:
    import unreal

    return _bridge(unreal).add_physics_body(physics_asset_path, unreal.Name(str(bone_name)), str(shape_type))


def add_constraint(physics_asset_path: str, bone_name_a: str, bone_name_b: str) -> str:
    import unreal

    return _bridge(unreal).add_physics_constraint(
        physics_asset_path,
        unreal.Name(str(bone_name_a)),
        unreal.Name(str(bone_name_b)),
    )


def set_collision_profile(actor_query: str, profile_name: str, component_name: str = "") -> str:
    import unreal

    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    query = str(actor_query or "").strip().lower()
    actors = subsystem.get_selected_level_actors() if query in {"", "selected", "selection"} else subsystem.get_all_level_actors()
    matches = []
    for actor in actors:
        labels = {actor.get_name().lower(), actor.get_actor_label().lower(), actor.get_path_name().lower()}
        if query not in {"", "selected", "selection"} and not any(query in label for label in labels):
            continue
        components = actor.get_components_by_class(unreal.PrimitiveComponent)
        for component in components:
            if component_name and component.get_name().lower() != str(component_name).lower():
                continue
            component.set_collision_profile_name(unreal.Name(str(profile_name)))
            matches.append(
                {
                    "actor": actor.get_path_name(),
                    "component": component.get_path_name(),
                    "profile": str(component.get_collision_profile_name()),
                }
            )
    if not matches:
        return _result(ok=False, status="actor_or_component_not_found", actor_query=actor_query, component_name=component_name)
    return _result(ok=True, status="collision_profile_set", profile_name=profile_name, changed=matches, count=len(matches))


def _exact_editor_actor(unreal, query):
    from unreal_tools.level import _all_level_actors
    text = str(query or 'selected').casefold()
    if text in {'selected','selection','current','same','that','it'}:
        matches = list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors())
    else:
        matches = [actor for actor in _all_level_actors(unreal) if text in {
            actor.get_name().casefold(),actor.get_actor_label().casefold(),actor.get_path_name().casefold()}]
    if len(matches) != 1:
        raise ValueError('Choose one exact actor label/path or a single selected actor; found {} matches'.format(len(matches)))
    return matches[0]


def _enum_members(enum):
    return {name:getattr(enum,name) for name in dir(enum) if not name.startswith('_')
        and isinstance(getattr(enum,name),enum) and not name.endswith(('_MAX','_DEPRECATED'))}


def _enum_member(enum, value, prefix=''):
    def normalized(text):
        return re.sub(r'[^a-z0-9]', '', str(text).casefold())
    target = normalized(value)
    members = _enum_members(enum)
    matches = [(name,item) for name,item in members.items() if target in {
        normalized(name),normalized(name.removeprefix(prefix))}]
    if len(matches) != 1:
        raise ValueError('Choose an exposed {} member: {}'.format(enum.__name__, ', '.join(members)))
    return matches[0]


def set_collision_responses(actor_query, responses, component_name=''):
    """Edit requested channels only, audit others, and retain normal editor undo."""
    import unreal
    if not isinstance(responses,dict) or not 1 <= len(responses) <= 32:
        raise ValueError('responses must map 1 to 32 exposed collision channels to responses')
    requested = {}
    for channel, response in responses.items():
        channel_name, channel_value = _enum_member(unreal.CollisionChannel,channel,'ECC_')
        response_name, response_value = _enum_member(unreal.CollisionResponseType,response,'ECR_')
        if channel_name in requested:
            raise ValueError('The same collision channel was supplied more than once')
        requested[channel_name] = (channel_value,response_name,response_value)
    actor = _exact_editor_actor(unreal,actor_query)
    components = list(actor.get_components_by_class(unreal.PrimitiveComponent))
    if component_name and component_name != '*':
        components = [component for component in components if str(component_name).casefold() in {
            component.get_name().casefold(),component.get_path_name().casefold()}]
    if not components or len(components)>64 or (not component_name and len(components)!=1):
        raise ValueError('Choose one PrimitiveComponent by name/path, or explicitly use * for all (at most 64)')
    channels = _enum_members(unreal.CollisionChannel)
    before = [(component, str(component.get_collision_profile_name()),
        {name:component.get_collision_response_to_channel(channel) for name,channel in channels.items()}) for component in components]
    changed = []
    transaction = unreal.ScopedEditorTransaction('Tech Connector: collision channel responses')
    transaction.__enter__()
    try:
        for component, profile, baseline in before:
            component.modify()
            for channel_value, response_name, response_value in requested.values():
                component.set_collision_response_to_channel(channel_value,response_value)
            actual = {name:component.get_collision_response_to_channel(channel) for name,channel in channels.items()}
            expected = {name:requested[name][2] if name in requested else value for name,value in baseline.items()}
            if actual != expected:
                raise RuntimeError('Collision response readback changed an unrequested channel or missed the requested value')
            changed.append({'component':component.get_path_name(), 'profile':str(component.get_collision_profile_name()),
                'responses':{name:str(actual[name].name) for name in requested}})
    except Exception as exc:
        failures=[]
        for component, profile, baseline in before:
            try:
                if profile.casefold()!='custom':
                    component.set_collision_profile_name(unreal.Name(profile))
                for name, value in baseline.items():
                    if component.get_collision_response_to_channel(channels[name]) != value:
                        component.set_collision_response_to_channel(channels[name],value)
                if (str(component.get_collision_profile_name()) != profile or any(
                    component.get_collision_response_to_channel(channels[name]) != value for name,value in baseline.items())):
                    raise RuntimeError('Restored collision state does not match its snapshot')
            except Exception as recovery_error:
                failures.append(str(recovery_error))
        transaction.cancel()
        return _result(ok=False,status='collision_response_failed',error=str(exc),
            recovery={'restored':not failures,'errors':failures})
    finally:
        transaction.__exit__(None,None,None)
    return _result(ok=True,status='collision_responses_set',actor=actor.get_path_name(),changed=changed,
        verified_requested_channels=True,verified_unrequested_public_channels=True,
        scope='Only the requested exposed channels were edited; native profile naming may become Custom. No asset or map was saved.')


def probe_collision_trace(actor_query, start=None, end=None, trace_channel='ECC_VISIBILITY', expect_hit=None):
    """Read the actual editor-world physics trace, with optional hit expectation."""
    import unreal
    if expect_hit is not None and type(expect_hit) is not bool:
        raise ValueError('expect_hit must be Boolean or null')
    actor = _exact_editor_actor(unreal,actor_query)
    channel_name, channel = _enum_member(unreal.TraceTypeQuery,trace_channel,'ECC_')
    if (start is None) != (end is None):
        raise ValueError('Supply both world-space start and end, or neither')
    if start is None:
        origin,extent=actor.get_actor_bounds(False)
        margin=max(100.,float(extent.z)*2.)
        start=[origin.x,origin.y,origin.z+margin];end=[origin.x,origin.y,origin.z-margin]
    for point in (start,end):
        if (not isinstance(point,(list,tuple)) or len(point)!=3 or any(type(v) not in (int,float)
                or not math.isfinite(v) for v in point)):
            raise ValueError('Trace endpoints must be finite 3-element world-space arrays')
    if start==end:
        raise ValueError('Trace endpoints must differ')
    hit = unreal.SystemLibrary.line_trace_single(actor,unreal.Vector(*start),unreal.Vector(*end),channel,
        False,[],unreal.DrawDebugTrace.NONE,False)
    data = hit.to_dict() if hit is not None else {}
    hit_actor=data.get('hit_actor');hit_component=data.get('hit_component')
    expected_actor_hit=bool(data.get('blocking_hit') and hit_actor==actor)
    world=unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    return _result(ok=expect_hit is None or expected_actor_hit==expect_hit,read_only=True,
        expected_actor_hit=expected_actor_hit,blocking_hit=bool(data.get('blocking_hit')),
        hit_actor=hit_actor.get_path_name() if hit_actor else None,
        hit_component=hit_component.get_path_name() if hit_component else None,
        distance=data.get('distance'),trace_channel=channel_name,start=list(start),end=list(end),
        world=world.get_path_name() if world else None,
        scope='Actual editor-world collision query. Default ray crosses the actor bounds vertically; supply endpoints for other geometry. No PIE, rendering, selection changes or debug drawing.')
