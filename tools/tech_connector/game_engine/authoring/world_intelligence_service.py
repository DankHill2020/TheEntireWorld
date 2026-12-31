from __future__ import annotations

"""Serializable world-intelligence assets shared by authoring and runtime."""

import math
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence


WORLD_INTELLIGENCE_SCHEMA = "tech_connector.world_intelligence.v1"


@dataclass(frozen=True)
class PerceptionSensor:
    sensor_id: str
    modality: str
    range: float = 25.0
    field_of_view: float = 360.0
    sensitivity: float = 1.0
    accepted_tags: tuple[str, ...] = ()
    blocked_tags: tuple[str, ...] = ()
    memory_duration: float = 10.0


@dataclass(frozen=True)
class NavNode:
    node_id: str
    position: tuple[float, float, float]
    tags: tuple[str, ...] = ()
    capacity: int = 1


@dataclass(frozen=True)
class NavEdge:
    source: str
    target: str
    cost: float = 1.0
    bidirectional: bool = True
    required_tags: tuple[str, ...] = ()
    blocked: bool = False


@dataclass
class NavigationGraph:
    graph_id: str
    nodes: dict[str, NavNode] = field(default_factory=dict)
    edges: list[NavEdge] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SmartObjectSlot:
    slot_id: str
    actions: tuple[str, ...]
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    capacity: int = 1
    tags: tuple[str, ...] = ()
    required_character_tags: tuple[str, ...] = ()


@dataclass
class SmartObjectDefinition:
    object_id: str
    slots: dict[str, SmartObjectSlot] = field(default_factory=dict)
    enabled: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BehaviorNode:
    node_id: str
    kind: str
    children: tuple[str, ...] = ()
    conditions: tuple[dict[str, Any], ...] = ()
    action_id: str = ""
    utility: float = 0.0
    parameter_weights: dict[str, float] = field(default_factory=dict)


@dataclass
class BehaviorGraph:
    graph_id: str
    root_node: str
    nodes: dict[str, BehaviorNode] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DialogueAct:
    act_id: str
    intent: str
    authored_text: str
    conditions: tuple[dict[str, Any], ...] = ()
    effects: dict[str, Any] = field(default_factory=dict)
    priority: float = 0.5
    tags: tuple[str, ...] = ()
    allow_model_realization: bool = False


@dataclass
class DialogueSet:
    set_id: str
    acts: dict[str, DialogueAct] = field(default_factory=dict)
    fallback_act: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CharacterGroup:
    group_id: str
    members: list[str] = field(default_factory=list)
    leader: str = ""
    roles: dict[str, str] = field(default_factory=dict)
    shared_facts: dict[str, Any] = field(default_factory=dict)
    cohesion: float = 0.5
    morale: float = 0.5
    resources: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class AuthorityPolicy:
    mode: str = "server_authoritative"
    server_writer: str = "server"
    allowed_editor_writers: tuple[str, ...] = ("editor",)
    client_predictable_fields: tuple[str, ...] = ("movement.intent", "animation.intent")
    replicated_fields: tuple[str, ...] = ("world_facts", "characters", "groups", "reservations")


@dataclass
class WorldIntelligenceAsset:
    sensors: dict[str, list[PerceptionSensor]] = field(default_factory=dict)
    navigation_graphs: dict[str, NavigationGraph] = field(default_factory=dict)
    smart_objects: dict[str, SmartObjectDefinition] = field(default_factory=dict)
    behavior_graphs: dict[str, BehaviorGraph] = field(default_factory=dict)
    dialogue_sets: dict[str, DialogueSet] = field(default_factory=dict)
    groups: dict[str, CharacterGroup] = field(default_factory=dict)
    authority: AuthorityPolicy = field(default_factory=AuthorityPolicy)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": WORLD_INTELLIGENCE_SCHEMA,
            "sensors": {
                key: [asdict(sensor) for sensor in sensors]
                for key, sensors in self.sensors.items()
            },
            "navigation_graphs": {
                key: {
                    "graph_id": graph.graph_id,
                    "nodes": {node_id: asdict(node) for node_id, node in graph.nodes.items()},
                    "edges": [asdict(edge) for edge in graph.edges],
                    "metadata": dict(graph.metadata),
                }
                for key, graph in self.navigation_graphs.items()
            },
            "smart_objects": {
                key: {
                    "object_id": item.object_id,
                    "slots": {slot_id: asdict(slot) for slot_id, slot in item.slots.items()},
                    "enabled": item.enabled,
                    "metadata": dict(item.metadata),
                }
                for key, item in self.smart_objects.items()
            },
            "behavior_graphs": {
                key: {
                    "graph_id": graph.graph_id,
                    "root_node": graph.root_node,
                    "nodes": {node_id: asdict(node) for node_id, node in graph.nodes.items()},
                    "metadata": dict(graph.metadata),
                }
                for key, graph in self.behavior_graphs.items()
            },
            "dialogue_sets": {
                key: {
                    "set_id": value.set_id,
                    "acts": {act_id: asdict(act) for act_id, act in value.acts.items()},
                    "fallback_act": value.fallback_act,
                    "metadata": dict(value.metadata),
                }
                for key, value in self.dialogue_sets.items()
            },
            "groups": {key: asdict(value) for key, value in self.groups.items()},
            "authority": asdict(self.authority),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorldIntelligenceAsset":
        if str(data.get("schema") or "") != WORLD_INTELLIGENCE_SCHEMA:
            raise ValueError("Unsupported world-intelligence schema.")
        return cls(
            sensors={
                str(key): [_sensor_from_dict(row) for row in rows]
                for key, rows in dict(data.get("sensors") or {}).items()
            },
            navigation_graphs={
                str(key): _navigation_from_dict(value)
                for key, value in dict(data.get("navigation_graphs") or {}).items()
            },
            smart_objects={
                str(key): _smart_object_from_dict(value)
                for key, value in dict(data.get("smart_objects") or {}).items()
            },
            behavior_graphs={
                str(key): _behavior_graph_from_dict(value)
                for key, value in dict(data.get("behavior_graphs") or {}).items()
            },
            dialogue_sets={
                str(key): _dialogue_set_from_dict(value)
                for key, value in dict(data.get("dialogue_sets") or {}).items()
            },
            groups={
                str(key): CharacterGroup(**dict(value))
                for key, value in dict(data.get("groups") or {}).items()
            },
            authority=_authority_from_dict(dict(data.get("authority") or {})),
            metadata=dict(data.get("metadata") or {}),
        )


def _sensor_from_dict(data: dict[str, Any]) -> PerceptionSensor:
    values = dict(data)
    values["accepted_tags"] = tuple(values.get("accepted_tags") or ())
    values["blocked_tags"] = tuple(values.get("blocked_tags") or ())
    return PerceptionSensor(**values)


def add_navigating_characters(
    world: dict[str, Any], intents: Sequence[Mapping[str, Any]], *,
    source_actor: str, walk_clip: str, idle_clip: str = "",
    follow_terrain: bool = False, step_height: float = 0.25,
    maximum_slope: float = 45.0, ground_offset: float = 0.0,
    agent_height: float = 1.8, goal_platform: str = "",
) -> list[str]:
    """Add independently animated walkers to an authored XZ navigation area.

    Use the same names, positions, goals, preferred speeds and radii as
    preview_crowd_steering. A goal is an editable transform in the level.
    Only copy the source's skinned geometry, never player input or physics.
    Enable follow_terrain to walk on box and cooked triangle surfaces. Set Y to
    the intended floor plus ground_offset. Agent height measures clearance
    from the floor. A goal_platform binds a world-space goal to a kinematic
    deck at level start. Each intent may override these options.
    """
    navigation = world.get("navigation") or {}
    if not navigation.get("enabled") or len(navigation.get("bounds", ())) != 4:
        raise ValueError("Enable navigation and set the level's XZ bounds first.")
    x0, z0, x1, z1 = map(float, navigation["bounds"])
    if navigation.get("links"):
        raise ValueError("Crowd walking requires a navigation area without traversal links.")
    if not all(math.isfinite(v) for v in (x0, z0, x1, z1)) or x1 <= x0 or z1 <= z0:
        raise ValueError("Choose finite navigation bounds with positive width and depth.")
    if not intents or not walk_clip:
        raise ValueError("Choose a walk animation and at least one character.")
    for field_name in ("entities", "begin_play", "tick"):
        if not isinstance(world.get(field_name, []), list):
            raise ValueError(f"Expected a list for {field_name}.")
    entities = world.get("entities", [])
    names = {row.get("name", row.get("id")) for row in entities}
    nodes = {row.get("node_id") for key in ("begin_play", "tick") for row in world.get(key, ())}
    source = next((e for e in entities if e.get("name") == source_actor), None)
    if not source or not source.get("render", {}).get("skin_binding"):
        raise ValueError("Choose a skinned source character with a runtime skin binding.")
    surfaces = [e for e in entities if e.get("owner") == source_actor and
                e.get("role") == "character_surface_component" and e.get("render", {}).get("skin_binding")]

    def point(value, radius, label):
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise ValueError(f"{label} requires three coordinates.")
        x, y, z = map(float, value)
        if not (math.isfinite(y) and x0 + radius <= x <= x1 - radius and z0 + radius <= z <= z1 - radius):
            raise ValueError(f"{label} must be inside the navigation bounds with room for its radius.")
        return [x, y, z]

    # Reserve a vertical interval above each surface, independent of the
    # character's imported root offset. Legacy planar routes have no layers.
    def interval(position, arguments):
        if len(arguments) < 6:
            return None
        # Existing linked graph values are unresolved until runtime. Never
        # use a guess about their height to justify overlapping footprints.
        if any(isinstance(value, str) and value.startswith("@graph:") for value in arguments[7:9]):
            return None
        offset = float(arguments[7]) if len(arguments) > 7 else 0.0
        height = float(arguments[8]) if len(arguments) > 8 else 1.8
        bottom = position[1] - offset
        return bottom, bottom + height

    starts, goals = [], []
    by_name = {e.get("name"): e for e in entities}
    for node in world.get("tick", ()):
        args = node.get("arguments", ())
        if node.get("operation") != "ai.navigate_to" or len(args) < 2:
            continue
        agent = by_name.get(args[0], {})
        target = by_name.get(args[1], {})
        profile = agent.get("navigation_agent")
        if not profile or not profile.get("avoidance_enabled") or agent.get("rigid_body"):
            continue
        radius = float(profile.get("radius", .5))
        for previous, entity in ((starts, agent), (goals, target)):
            pos = entity.get("transform", {}).get("position")
            if pos and len(pos) == 3:
                point_xyz = list(map(float, pos))
                previous.append((point_xyz, radius, interval(point_xyz, args)))

    staged = {"entities": [], "begin_play": [], "tick": []}
    actors = []
    for row in intents:
        actor = str(row.get("character_id") or row.get("id") or "").strip()
        if not actor or any(ord(ch) < 32 for ch in actor):
            raise ValueError("Each character needs a distinct, single-line name.")
        if actor in names:
            raise ValueError(f"Already in use: {actor}")
        speed = float(row.get("preferred_speed", 1.0))
        radius = float(row.get("radius", 0.5))
        stop = float(row.get("stop_distance", min(0.08, radius * 0.25)))
        if not (math.isfinite(speed) and speed > 0 and 0 < radius <= 10 and 0 <= stop < radius):
            raise ValueError(f"Check {actor}'s speed, radius and stop distance.")
        start = point(row.get("position"), radius, actor)
        goal = point(row.get("goal"), radius, actor + " goal")
        terrain = row.get("follow_terrain", follow_terrain)
        if not isinstance(terrain, bool):
            raise ValueError("Set follow_terrain to true or false.")
        target = actor + "_Goal"
        travel = [actor, target, speed, stop, radius]
        platform = row.get("goal_platform", goal_platform)
        if not isinstance(platform, str) or platform != platform.strip():
            raise ValueError(f"Choose a valid goal platform name for {actor}.")
        if not terrain and (platform or "agent_height" in row or agent_height != 1.8):
            raise ValueError("Enable follow_terrain to use goal platforms or agent height.")
        if terrain:
            step = float(row.get("step_height", step_height))
            slope = float(row.get("maximum_slope", maximum_slope))
            offset = float(row.get("ground_offset", ground_offset))
            if not (0 <= step <= 5 and 0 <= slope < 90 and math.isfinite(offset)):
                raise ValueError(f"Check {actor}'s step height (0–5), slope (0 to under 90°), and root offset.")
            travel.extend((step, slope, offset))
            height = float(row.get("agent_height", agent_height))
            if not (math.isfinite(height) and height > 0):
                raise ValueError(f"Choose a positive agent height for {actor}.")
            if height != 1.8 or platform:
                travel.append(height)
            if platform:
                deck = by_name.get(platform) or {}
                shape = deck.get("collider") or {}
                if (not (deck.get("rigid_body") or {}).get("kinematic") or not shape
                        or shape.get("trigger") or shape.get("shape", "box") not in ("box", "triangle_mesh")):
                    raise ValueError(f"{platform} needs a kinematic body with a solid box or triangle mesh collider.")
                if shape.get("shape") == "triangle_mesh" and not shape.get("collision_asset"):
                    raise ValueError(f"{platform} needs a cooked triangle collision asset.")
                travel.append(platform)
        elif starts and not math.isclose(start[1], starts[0][0][1], abs_tol=1e-5):
            raise ValueError("Keep the crowd on one walking plane.")
        if not terrain and not math.isclose(start[1], goal[1], abs_tol=1e-5):
            raise ValueError(f"{actor} needs a goal on the same walking plane.")
        for position, previous, kind in ((start, starts, "start"), (goal, goals, "goal")):
            span = interval(position, travel)
            for other, size, occupied in previous:
                if span and occupied and min(span[1], occupied[1]) <= max(span[0], occupied[0]) + 1e-6:
                    continue
                if math.hypot(position[0] - other[0], position[2] - other[2]) < radius + size - 1e-6:
                    raise ValueError(f"{actor}'s {kind} overlaps another {kind}.")
            previous.append((position, radius, span))
        actors.append(actor)
        staged["entities"].append({"name": target, "transform": {"position": goal}})
        for index, part in enumerate([source, *surfaces]):
            render = deepcopy(part["render"])
            render.pop("hide_inside_camera_owner", None)
            transform = deepcopy(part.get("transform", {}))
            transform["position"] = list(start)
            entity = {"transform": transform, "render": render}
            if index:
                entity.update(name=f"{actor}__Part{index}", role="character_surface_component", owner=actor)
            else:
                entity.update(name=actor, role="character", navigation_agent={
                    "radius": radius, "allowed_link_modes": ["walk"], "avoidance_enabled": True})
            staged["entities"].append(entity)
        staged["begin_play"].append({"node_id": actor + "_walk", "operation": "animation.play",
                                     "arguments": [walk_clip, "restart", actor]})
        staged["tick"].append({"node_id": actor + "_navigate", "operation": "ai.navigate_to",
                               "arguments": travel})
        if idle_clip:
            control = ".navigation_resting" if terrain else ".navigation_arrived"
            for suffix, resting, clip in (("rest", 1, idle_clip), ("resume", 0, walk_clip)):
                staged["tick"].append({"node_id": actor + "_" + suffix, "operation": "animation.play",
                                       "arguments": [clip, "continue", actor],
                                       "guards": [{"variable": actor + control,
                                                   "comparison": "eq", "value": resting}]})
    for group, records in staged.items():
        identifiers, key = (names, "name") if group == "entities" else (nodes, "node_id")
        for item in records:
            if item[key] in identifiers:
                raise ValueError(f"Already in use: {item[key]}")
            identifiers.add(item[key])
    for group, records in staged.items():
        world.setdefault(group, []).extend(records)
    return actors


def _navigation_from_dict(data: dict[str, Any]) -> NavigationGraph:
    return NavigationGraph(
        graph_id=str(data.get("graph_id") or "navigation"),
        nodes={
            str(key): NavNode(
                node_id=str(value.get("node_id") or key),
                position=tuple(value.get("position") or (0.0, 0.0, 0.0)),
                tags=tuple(value.get("tags") or ()),
                capacity=int(value.get("capacity", 1)),
            )
            for key, value in dict(data.get("nodes") or {}).items()
        },
        edges=[
            NavEdge(
                source=str(row.get("source") or ""),
                target=str(row.get("target") or ""),
                cost=float(row.get("cost", 1.0)),
                bidirectional=bool(row.get("bidirectional", True)),
                required_tags=tuple(row.get("required_tags") or ()),
                blocked=bool(row.get("blocked", False)),
            )
            for row in data.get("edges") or ()
        ],
        metadata=dict(data.get("metadata") or {}),
    )


def _smart_object_from_dict(data: dict[str, Any]) -> SmartObjectDefinition:
    return SmartObjectDefinition(
        object_id=str(data.get("object_id") or "smart_object"),
        slots={
            str(key): SmartObjectSlot(
                slot_id=str(value.get("slot_id") or key),
                actions=tuple(value.get("actions") or ()),
                position=tuple(value.get("position") or (0.0, 0.0, 0.0)),
                capacity=int(value.get("capacity", 1)),
                tags=tuple(value.get("tags") or ()),
                required_character_tags=tuple(value.get("required_character_tags") or ()),
            )
            for key, value in dict(data.get("slots") or {}).items()
        },
        enabled=bool(data.get("enabled", True)),
        metadata=dict(data.get("metadata") or {}),
    )


def _behavior_graph_from_dict(data: dict[str, Any]) -> BehaviorGraph:
    return BehaviorGraph(
        graph_id=str(data.get("graph_id") or "behavior"),
        root_node=str(data.get("root_node") or ""),
        nodes={
            str(key): BehaviorNode(
                node_id=str(value.get("node_id") or key),
                kind=str(value.get("kind") or "action"),
                children=tuple(value.get("children") or ()),
                conditions=tuple(dict(row) for row in value.get("conditions") or ()),
                action_id=str(value.get("action_id") or ""),
                utility=float(value.get("utility", 0.0)),
                parameter_weights=dict(value.get("parameter_weights") or {}),
            )
            for key, value in dict(data.get("nodes") or {}).items()
        },
        metadata=dict(data.get("metadata") or {}),
    )


def _dialogue_set_from_dict(data: dict[str, Any]) -> DialogueSet:
    return DialogueSet(
        set_id=str(data.get("set_id") or "dialogue"),
        acts={
            str(key): DialogueAct(
                act_id=str(value.get("act_id") or key),
                intent=str(value.get("intent") or "inform"),
                authored_text=str(value.get("authored_text") or ""),
                conditions=tuple(dict(row) for row in value.get("conditions") or ()),
                effects=dict(value.get("effects") or {}),
                priority=float(value.get("priority", 0.5)),
                tags=tuple(value.get("tags") or ()),
                allow_model_realization=bool(value.get("allow_model_realization", False)),
            )
            for key, value in dict(data.get("acts") or {}).items()
        },
        fallback_act=str(data.get("fallback_act") or ""),
        metadata=dict(data.get("metadata") or {}),
    )


def _authority_from_dict(data: dict[str, Any]) -> AuthorityPolicy:
    return AuthorityPolicy(
        mode=str(data.get("mode") or "server_authoritative"),
        server_writer=str(data.get("server_writer") or "server"),
        allowed_editor_writers=tuple(data.get("allowed_editor_writers") or ("editor",)),
        client_predictable_fields=tuple(data.get("client_predictable_fields") or ("movement.intent", "animation.intent")),
        replicated_fields=tuple(data.get("replicated_fields") or ("world_facts", "characters", "groups", "reservations")),
    )
