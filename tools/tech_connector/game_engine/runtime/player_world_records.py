"""Write physics joints, streamed regions, AI queries and navigation for the player."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .player_record_values import (
    _encode,
    _flag,
    _number,
    _real,
    _vector,
)


def _physics_joint_records(
    runtime: dict[str, Any], entity_names: set[str], warnings: list[str],
) -> list[str]:
    """Compile body constraints separately from skeletal rig joints."""

    records: list[str] = []
    supported = {"fixed", "ball", "hinge", "slider", "distance", "spring", "cone_twist", "six_dof"}
    seen: set[str] = set()
    for index, source in enumerate(runtime.get("physics_joints") or ()):
        if not isinstance(source, dict):
            warnings.append(f"Physics joint {index + 1} is not an object and was skipped.")
            continue
        joint = dict(source)
        joint_id = str(joint.get("id") or f"physics_joint_{index + 1}")
        kind = str(joint.get("type") or "fixed").casefold().replace("-", "_")
        first = str(joint.get("first") or joint.get("body_a") or "")
        second = str(joint.get("second") or joint.get("body_b") or "")
        if joint_id in seen:
            warnings.append(f"Duplicate physics joint id '{joint_id}' was skipped.")
            continue
        if kind not in supported:
            warnings.append(f"Physics joint '{joint_id}' has unsupported type '{kind}' and was skipped.")
            continue
        if not first or not second or first == second or first not in entity_names or second not in entity_names:
            warnings.append(f"Physics joint '{joint_id}' must connect two different runtime entities and was skipped.")
            continue
        seen.add(joint_id)
        first_anchor = _vector(joint.get("first_anchor") or joint.get("anchor_a"), 3, (0.0, 0.0, 0.0))
        second_anchor = _vector(joint.get("second_anchor") or joint.get("anchor_b"), 3, (0.0, 0.0, 0.0))
        axis = _vector(joint.get("axis"), 3, (1.0, 0.0, 0.0))
        records.append("\t".join((
            "PHYSICSJOINT", _encode(joint_id), kind, _encode(first), _encode(second),
            *map(_real, first_anchor + second_anchor + axis),
            _real(joint.get("minimum_limit", joint.get("min_limit", 0.0))),
            _real(joint.get("maximum_limit", joint.get("max_limit", 0.0))),
            _number(joint.get("stiffness", 1.0)), _number(joint.get("damping", 0.1)),
            _real(joint.get("motor_target_velocity", 0.0)), _real(joint.get("motor_maximum_force", 0.0)),
            _real(joint.get("break_force", 0.0)), _real(joint.get("break_torque", 0.0)),
            _flag(joint.get("limits_enabled", False)), _flag(joint.get("motor_enabled", False)),
            _flag(joint.get("collision_enabled", False)), _flag(joint.get("enabled", True)),
        )))
        if kind == "six_dof":
            records.append("\t".join((
                "JOINT6DOF", _encode(joint_id),
                *map(_real, _vector(joint.get("linear_lower_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_upper_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_lower_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_upper_limit"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_spring_stiffness"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_spring_damping"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_spring_stiffness"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_spring_damping"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_drive_velocity"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_drive_velocity"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("linear_drive_maximum_force"), 3, (0.0, 0.0, 0.0))),
                *map(_real, _vector(joint.get("angular_drive_maximum_force"), 3, (0.0, 0.0, 0.0))),
            )))
    return records


def _world_streaming_records(runtime: dict[str, Any], entity_names: set[str]) -> list[str]:
    source = runtime.get("world_streaming")
    if not source:
        return []
    if not isinstance(source, dict):
        raise ValueError("world_streaming must be an object.")
    budgets = source.get("budgets") or {}
    if not isinstance(budgets, dict):
        raise ValueError("world_streaming.budgets must be an object.")
    maximum_cells = max(1, int(budgets.get("maximum_loaded_cells", 256)))
    memory_mb = max(1.0, float(budgets.get("memory_mb", 2048.0)))
    maximum_requests = max(1, int(budgets.get("maximum_requests", 16)))
    hysteresis = max(0, int(budgets.get("unload_hysteresis_frames", 8)))
    preload = max(0.0, float(budgets.get("preload_seconds", 0.35)))
    loading_range = max(0.0, float(budgets.get("loading_range", 100.0)))
    records = ["\t".join((
        "STREAMSETTINGS", str(maximum_cells), _number(memory_mb), str(maximum_requests),
        str(hysteresis), _number(preload), _number(loading_range),
    ))]
    data_layer_ids: set[str] = set()
    for raw in source.get("data_layers") or ():
        if not isinstance(raw, dict):
            raise ValueError("world_streaming data_layers must be objects.")
        layer_id = str(raw.get("id") or "").strip()
        state = str(raw.get("state") or "activated").strip().lower()
        if not layer_id or layer_id in data_layer_ids:
            raise ValueError(f"Duplicate or empty world-streaming data layer: {layer_id!r}")
        if state not in {"unloaded", "loaded", "activated"}:
            raise ValueError(f"Invalid world-streaming data-layer state: {state!r}")
        data_layer_ids.add(layer_id)
        records.append("\t".join(("STREAMDATALAYER", _encode(layer_id), state)))
    source_entities: set[str] = set()
    for raw in source.get("sources") or ():
        if not isinstance(raw, dict):
            raise ValueError("world_streaming sources must be objects.")
        entity = str(raw.get("entity") or "").strip()
        if entity not in entity_names:
            raise ValueError(f"World-streaming source references unknown entity: {entity!r}")
        if entity in source_entities:
            raise ValueError(f"Duplicate world-streaming source: {entity!r}")
        source_entities.add(entity)
        source_range = max(0.0, float(raw.get("loading_range", loading_range)))
        priority = int(raw.get("priority", 0))
        records.append("\t".join((
            "STREAMSOURCE", _encode(entity), _number(source_range), str(priority),
        )))
    cell_ids: set[str] = set()
    assigned: set[str] = set()
    for raw in source.get("cells") or ():
        if not isinstance(raw, dict):
            raise ValueError("world_streaming cells must be objects.")
        cell_id = str(raw.get("id") or "").strip()
        if not cell_id or cell_id in cell_ids:
            raise ValueError(f"Duplicate or empty world-streaming cell: {cell_id!r}")
        cell_ids.add(cell_id)
        bounds = list(raw.get("bounds") or ())
        if len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
            raise ValueError(f"World-streaming cell {cell_id!r} needs four finite XZ bounds.")
        members = [str(value).strip() for value in raw.get("entities") or ()]
        missing = sorted(set(members) - entity_names)
        if missing:
            raise ValueError(f"World-streaming cell {cell_id!r} references unknown entity: {missing[0]!r}")
        overlap = sorted(set(members) & assigned)
        if overlap:
            raise ValueError(f"Runtime entity belongs to multiple world-streaming cells: {overlap[0]!r}")
        assigned.update(members)
        records.append("\t".join((
            "STREAMCELL", _encode(cell_id), *(_number(float(value)) for value in bounds),
            _number(max(0.001, float(raw.get("memory_mb", max(1.0, len(members) * 4.0))))),
            *(_encode(member) for member in members),
        )))
        cell_layers = [str(value).strip() for value in raw.get("data_layers") or ()]
        unknown_layers = sorted(set(cell_layers) - data_layer_ids)
        if unknown_layers:
            raise ValueError(f"World-streaming cell {cell_id!r} references unknown data layer: {unknown_layers[0]!r}")
        if len(set(cell_layers)) != len(cell_layers):
            raise ValueError(f"World-streaming cell {cell_id!r} repeats a data layer.")
        if cell_layers:
            records.append("\t".join((
                "STREAMCELLLAYER", _encode(cell_id), *(_encode(layer) for layer in cell_layers),
            )))
        hlod_entity = str(raw.get("hlod_entity") or "").strip()
        if hlod_entity:
            if hlod_entity not in entity_names:
                raise ValueError(f"World-streaming cell {cell_id!r} references unknown HLOD entity: {hlod_entity!r}")
            if hlod_entity in assigned:
                raise ValueError(f"HLOD entity has conflicting world-streaming membership: {hlod_entity!r}")
            assigned.add(hlod_entity)
            records.append("\t".join(("STREAMHLOD", _encode(cell_id), _encode(hlod_entity))))
    return records


def _behavior_tree_records(runtime: dict[str, Any], entities: list[dict[str, Any]]) -> list[str]:
    raw_trees = list(runtime.get("behavior_trees") or ())
    if len(raw_trees) > 128:
        raise ValueError("Runtime supports at most 128 behavior trees.")
    entity_names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    records: list[str] = []
    tree_ids: set[str] = set()
    allowed_kinds = {"selector", "sequence", "utility_selector", "action"}
    allowed_comparisons = {"equal", "not_equal", "greater", "greater_equal", "less", "less_equal"}
    for raw_tree in raw_trees:
        if not isinstance(raw_tree, Mapping):
            raise ValueError("Runtime behavior trees must be objects.")
        tree = dict(raw_tree)
        tree_id = str(tree.get("id") or "").strip()
        actor = str(tree.get("actor") or "").strip()
        root = str(tree.get("root") or "root").strip()
        if not tree_id or tree_id in tree_ids:
            raise ValueError(f"Duplicate or empty runtime behavior tree ID: {tree_id!r}")
        if actor not in entity_names:
            raise ValueError(f"Runtime behavior tree references unknown actor: {actor!r}")
        tree_ids.add(tree_id)
        raw_nodes = list(tree.get("nodes") or ())
        if not raw_nodes or len(raw_nodes) > 256:
            raise ValueError(f"Runtime behavior tree {tree_id!r} needs 1 to 256 nodes.")
        nodes: dict[str, dict[str, Any]] = {}
        for raw_node in raw_nodes:
            if not isinstance(raw_node, Mapping):
                raise ValueError(f"Runtime behavior tree {tree_id!r} nodes must be objects.")
            node = dict(raw_node)
            node_id = str(node.get("id") or "").strip()
            kind = str(node.get("kind") or "action").strip().casefold()
            if not node_id or node_id in nodes:
                raise ValueError(f"Runtime behavior tree {tree_id!r} has duplicate or empty node IDs.")
            if kind not in allowed_kinds:
                raise ValueError(f"Runtime behavior node {node_id!r} has unsupported kind {kind!r}.")
            nodes[node_id] = node | {"kind": kind}
        if root not in nodes:
            raise ValueError(f"Runtime behavior tree {tree_id!r} root is missing: {root!r}")
        records.append("\t".join(("BEHAVIORTREE", _encode(tree_id), _encode(actor), _encode(root))))
        for node_id in sorted(nodes, key=str.casefold):
            node = nodes[node_id]
            children = [str(value).strip() for value in node.get("children") or ()]
            missing = [child for child in children if child not in nodes]
            if missing:
                raise ValueError(f"Runtime behavior node {node_id!r} references missing child {missing[0]!r}.")
            action = float(node.get("action", 0.0))
            utility = float(node.get("utility", 0.0))
            if not math.isfinite(action) or not math.isfinite(utility):
                raise ValueError(f"Runtime behavior node {node_id!r} action and utility must be finite.")
            records.append("\t".join((
                "BEHAVIORNODE", _encode(tree_id), _encode(node_id), node["kind"],
                _number(action), _number(utility), *(_encode(child) for child in children),
            )))
            for raw_condition in node.get("conditions") or ():
                if not isinstance(raw_condition, Mapping):
                    raise ValueError(f"Runtime behavior node {node_id!r} conditions must be objects.")
                condition = dict(raw_condition)
                variable = str(condition.get("variable") or "").strip()
                comparison = str(condition.get("comparison") or "equal").strip().casefold()
                value = float(condition.get("value", 0.0))
                if not variable or comparison not in allowed_comparisons or not math.isfinite(value):
                    raise ValueError(f"Runtime behavior node {node_id!r} has an invalid condition.")
                records.append("\t".join((
                    "BEHAVIORCOND", _encode(tree_id), _encode(node_id), _encode(variable),
                    comparison, _number(value),
                )))
    return records


def _environment_query_records(runtime: dict[str, Any], entities: list[dict[str, Any]]) -> list[str]:
    raw_queries = list(runtime.get("environment_queries") or ())
    if len(raw_queries) > 128:
        raise ValueError("Runtime supports at most 128 environment queries.")
    entity_names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    query_ids: set[str] = set()
    records: list[str] = []
    for raw_query in raw_queries:
        if not isinstance(raw_query, Mapping):
            raise ValueError("Runtime environment queries must be objects.")
        query = dict(raw_query)
        query_id = str(query.get("id") or "").strip()
        actor = str(query.get("actor") or "").strip()
        target = str(query.get("target") or "").strip()
        result_mode = str(query.get("result_mode") or "best").strip().casefold()
        if not query_id or query_id in query_ids:
            raise ValueError(f"Duplicate or empty runtime environment query ID: {query_id!r}")
        if actor not in entity_names or (target and target not in entity_names):
            raise ValueError(f"Runtime environment query {query_id!r} references an unknown entity.")
        if result_mode not in {"best", "all"}:
            raise ValueError(f"Runtime environment query {query_id!r} has an invalid result mode.")
        query_ids.add(query_id)
        records.append("\t".join((
            "EQS", _encode(query_id), _encode(actor), _encode(target), result_mode,
        )))
        generators = list(query.get("generators") or ())
        tests = list(query.get("tests") or ())
        if not generators or len(generators) > 16 or len(tests) > 32:
            raise ValueError(f"Runtime environment query {query_id!r} has invalid generator/test counts.")
        for raw_generator in generators:
            if not isinstance(raw_generator, Mapping):
                raise ValueError(f"Runtime environment query {query_id!r} generators must be objects.")
            generator = dict(raw_generator)
            kind = str(generator.get("kind") or "navigation_obstacle_edges").strip().casefold()
            radius = float(generator.get("radius", 12.0))
            count = int(generator.get("count", 16))
            offset = float(generator.get("offset", 0.75))
            if kind not in {"navigation_obstacle_edges", "circle"} or not all(
                math.isfinite(value) for value in (radius, offset)
            ) or not 0.0 < radius <= 1000.0 or not 1 <= count <= 256 or not 0.0 <= offset <= 100.0:
                raise ValueError(f"Runtime environment query {query_id!r} has an invalid generator.")
            records.append("\t".join((
                "EQSGEN", _encode(query_id), kind, _number(radius), str(count), _number(offset),
            )))
        for raw_test in tests:
            if not isinstance(raw_test, Mapping):
                raise ValueError(f"Runtime environment query {query_id!r} tests must be objects.")
            test = dict(raw_test)
            kind = str(test.get("kind") or "distance").strip().casefold()
            reference = str(test.get("reference") or "").strip()
            weight = float(test.get("weight", 1.0))
            ideal = float(test.get("ideal", 0.0))
            required = bool(test.get("require", False))
            if kind not in {"cover", "distance", "reachable"} or (
                reference and reference not in entity_names
            ) or not math.isfinite(weight) or not math.isfinite(ideal):
                raise ValueError(f"Runtime environment query {query_id!r} has an invalid test.")
            records.append("\t".join((
                "EQSTEST", _encode(query_id), kind, _encode(reference), _number(weight),
                _number(ideal), _flag(required),
            )))
    return records


def _navigation_records(runtime: dict[str, Any], entities: list[dict[str, Any]]) -> list[str]:
    navigation = dict(runtime.get("navigation") or {})
    if not navigation or not bool(navigation.get("enabled", False)):
        return []
    bounds = list(navigation.get("bounds") or ())
    if len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
        raise ValueError("Runtime navigation needs four finite XZ bounds.")
    minimum_x, minimum_z, maximum_x, maximum_z = (float(value) for value in bounds)
    if maximum_x <= minimum_x or maximum_z <= minimum_z:
        raise ValueError("Runtime navigation bounds must have positive X and Z extents.")
    cell_size = float(navigation.get("cell_size", 0.5))
    agent_radius = float(navigation.get("agent_radius", 0.35))
    tile_size_cells = int(navigation.get("tile_size_cells", 16))
    if not math.isfinite(cell_size) or not 0.1 <= cell_size <= 10.0:
        raise ValueError("Runtime navigation cell_size must be finite and between 0.1 and 10 meters.")
    if not math.isfinite(agent_radius) or not 0.0 <= agent_radius <= 10.0:
        raise ValueError("Runtime navigation agent_radius must be finite and between 0 and 10 meters.")
    if not 4 <= tile_size_cells <= 128:
        raise ValueError("Runtime navigation tile_size_cells must be between 4 and 128.")
    columns = int(math.ceil((maximum_x - minimum_x) / cell_size))
    rows = int(math.ceil((maximum_z - minimum_z) / cell_size))
    if columns * rows > 262_144:
        raise ValueError("Runtime navigation grid exceeds the 262144-cell safety limit.")
    entity_names = {str(item.get("name") or item.get("id") or "Entity") for item in entities}
    obstacles = {
        str(value).strip() for value in navigation.get("obstacles") or () if str(value).strip()
    }
    obstacles.update(
        str(item.get("name") or item.get("id") or "Entity")
        for item in entities if bool(item.get("navigation_obstacle", False))
    )
    missing = sorted(obstacles - entity_names)
    if missing:
        raise ValueError(f"Runtime navigation obstacle references unknown entity: {missing[0]!r}")
    records = ["\t".join((
        "NAVIGATION", *(_number(value) for value in bounds), _number(cell_size), _number(agent_radius),
        str(tile_size_cells),
    ))]
    records.extend("\t".join(("NAVOBSTACLE", _encode(name))) for name in sorted(obstacles))
    raw_areas = list(navigation.get("areas") or ())
    if len(raw_areas) > 256:
        raise ValueError("Runtime navigation supports at most 256 cost areas.")
    areas: list[tuple[str, list[float], float, int]] = []
    area_names: set[str] = set()
    for index, raw_area in enumerate(raw_areas):
        if not isinstance(raw_area, Mapping):
            raise ValueError(f"Runtime navigation area {index} must be an object.")
        area = dict(raw_area)
        name = str(area.get("name") or "").strip()
        if not name:
            raise ValueError(f"Runtime navigation area {index} needs a name.")
        if name in area_names:
            raise ValueError(f"Runtime navigation area name is duplicated: {name!r}")
        area_names.add(name)
        area_bounds = list(area.get("bounds") or ())
        if len(area_bounds) != 4 or not all(math.isfinite(float(value)) for value in area_bounds):
            raise ValueError(f"Runtime navigation area {name!r} needs four finite XZ bounds.")
        normalized_bounds = [float(value) for value in area_bounds]
        area_minimum_x, area_minimum_z, area_maximum_x, area_maximum_z = normalized_bounds
        if area_maximum_x <= area_minimum_x or area_maximum_z <= area_minimum_z:
            raise ValueError(f"Runtime navigation area {name!r} must have positive X and Z extents.")
        if (area_maximum_x <= minimum_x or area_minimum_x >= maximum_x or
                area_maximum_z <= minimum_z or area_minimum_z >= maximum_z):
            raise ValueError(f"Runtime navigation area {name!r} does not intersect the navigation bounds.")
        cost = float(area.get("cost", 1.0))
        if not math.isfinite(cost) or not 1.0 <= cost <= 1000.0:
            raise ValueError(f"Runtime navigation area {name!r} cost must be finite and between 1 and 1000.")
        priority = int(area.get("priority", 0))
        if not -10_000 <= priority <= 10_000:
            raise ValueError(f"Runtime navigation area {name!r} priority must be between -10000 and 10000.")
        areas.append((name, normalized_bounds, cost, priority))
    for name, area_bounds, cost, priority in sorted(areas, key=lambda row: row[0].casefold()):
        records.append("\t".join((
            "NAVAREA", _encode(name), *(_number(value) for value in area_bounds),
            _number(cost), str(priority),
        )))
    raw_links = list(navigation.get("links") or ())
    if len(raw_links) > 256:
        raise ValueError("Runtime navigation supports at most 256 off-mesh links.")
    links: list[tuple[
        str, list[float], list[float], float, float, float, bool, str, float, float, float,
    ]] = []
    link_names: set[str] = set()
    for index, raw_link in enumerate(raw_links):
        if not isinstance(raw_link, Mapping):
            raise ValueError(f"Runtime navigation link {index} must be an object.")
        link = dict(raw_link)
        name = str(link.get("name") or "").strip()
        if not name:
            raise ValueError(f"Runtime navigation link {index} needs a name.")
        if name in link_names:
            raise ValueError(f"Runtime navigation link name is duplicated: {name!r}")
        link_names.add(name)
        start = list(link.get("start") or ())
        end = list(link.get("end") or ())
        if (len(start) not in {2, 3} or len(end) not in {2, 3} or
                not all(math.isfinite(float(value)) for value in (*start, *end))):
            raise ValueError(f"Runtime navigation link {name!r} needs finite start and end XZ or XYZ points.")
        normalized_start = [float(start[0]), float(start[-1])]
        normalized_end = [float(end[0]), float(end[-1])]
        start_y = float(start[1]) if len(start) == 3 else float(link.get("start_height", 0.0))
        end_y = float(end[1]) if len(end) == 3 else float(link.get("end_height", 0.0))
        for label, point in (("start", normalized_start), ("end", normalized_end)):
            if not (minimum_x <= point[0] <= maximum_x and minimum_z <= point[1] <= maximum_z):
                raise ValueError(f"Runtime navigation link {name!r} {label} is outside navigation bounds.")
        if math.sqrt(
            (normalized_end[0] - normalized_start[0]) ** 2 +
            (end_y - start_y) ** 2 +
            (normalized_end[1] - normalized_start[1]) ** 2
        ) < 1.0e-6:
            raise ValueError(f"Runtime navigation link {name!r} endpoints must be distinct.")
        cost = float(link.get("cost", 1.0))
        if not math.isfinite(cost) or not 0.01 <= cost <= 1000.0:
            raise ValueError(f"Runtime navigation link {name!r} cost must be finite and between 0.01 and 1000.")
        traversal_mode = str(link.get("traversal_mode") or "walk").strip().casefold()
        if traversal_mode not in {"walk", "jump", "teleport", "climb", "vault"}:
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_mode must be walk, jump, teleport, climb, or vault."
            )
        traversal_impulse = float(link.get("traversal_impulse", 0.0))
        if not math.isfinite(traversal_impulse) or not 0.0 <= traversal_impulse <= 100.0:
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_impulse must be finite and between 0 and 100."
            )
        if traversal_mode == "jump" and traversal_impulse <= 0.0:
            raise ValueError(f"Runtime navigation jump link {name!r} needs a positive traversal_impulse.")
        traversal_duration = float(link.get(
            "traversal_duration", 0.6 if traversal_mode in {"climb", "vault"} else 0.0,
        ))
        traversal_height = float(link.get(
            "traversal_height", 0.8 if traversal_mode == "vault" else 0.0,
        ))
        if (not math.isfinite(traversal_duration) or
                not 0.0 <= traversal_duration <= 60.0):
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_duration must be between 0 and 60 seconds."
            )
        if traversal_mode in {"climb", "vault"} and traversal_duration < 0.05:
            raise ValueError(f"Runtime navigation timed link {name!r} needs a positive traversal_duration.")
        if not math.isfinite(traversal_height) or not 0.0 <= traversal_height <= 100.0:
            raise ValueError(
                f"Runtime navigation link {name!r} traversal_height must be between 0 and 100."
            )
        if traversal_mode == "vault" and traversal_height <= 0.0:
            raise ValueError(f"Runtime navigation vault link {name!r} needs a positive traversal_height.")
        links.append((
            name, normalized_start, normalized_end, start_y, end_y, cost,
            bool(link.get("bidirectional", True)), traversal_mode, traversal_impulse,
            traversal_duration, traversal_height,
        ))
    for (name, start, end, start_y, end_y, cost, bidirectional, traversal_mode,
         traversal_impulse, traversal_duration, traversal_height) in sorted(
        links, key=lambda row: row[0].casefold(),
    ):
        records.append("\t".join((
            "NAVLINK", _encode(name), *(_number(value) for value in (*start, *end)),
            _number(cost), _flag(bidirectional), traversal_mode, _number(traversal_impulse),
            _number(start_y), _number(end_y), _number(traversal_duration),
            _number(traversal_height),
        )))
    navigation_agents: list[tuple[
        str, float, set[str], list[str], list[tuple[str, float]], bool, float, float, int, float,
    ]] = []
    for entity in entities:
        raw_profile = entity.get("navigation_agent")
        if raw_profile is None:
            continue
        if not isinstance(raw_profile, Mapping):
            raise ValueError("Runtime navigation_agent must be an object.")
        profile = dict(raw_profile)
        entity_name = str(entity.get("name") or entity.get("id") or "Entity")
        radius = float(profile.get("radius", agent_radius))
        if not math.isfinite(radius) or not 0.0 <= radius <= 10.0:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} radius must be finite and between 0 and 10."
            )
        allowed_modes = {
            str(value).strip().casefold() for value in
            profile.get("allowed_link_modes", ("walk", "jump", "teleport", "climb", "vault"))
            if str(value).strip()
        }
        unknown_modes = sorted(allowed_modes - {"walk", "jump", "teleport", "climb", "vault"})
        if unknown_modes:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} has an unknown link mode: {unknown_modes[0]!r}"
            )
        excluded_areas = sorted({
            str(value).strip() for value in profile.get("excluded_areas", ()) if str(value).strip()
        }, key=str.casefold)
        unknown_areas = sorted(set(excluded_areas) - area_names)
        if unknown_areas:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} excludes an unknown area: {unknown_areas[0]!r}"
            )
        raw_costs = profile.get("area_costs") or {}
        if not isinstance(raw_costs, Mapping):
            raise ValueError(f"Runtime navigation agent {entity_name!r} area_costs must be an object.")
        area_costs: list[tuple[str, float]] = []
        for raw_name, raw_cost in raw_costs.items():
            area_name = str(raw_name).strip()
            if area_name not in area_names:
                raise ValueError(
                    f"Runtime navigation agent {entity_name!r} overrides an unknown area: {area_name!r}"
                )
            cost = float(raw_cost)
            if not math.isfinite(cost) or not 0.01 <= cost <= 1000.0:
                raise ValueError(
                    f"Runtime navigation agent {entity_name!r} area cost must be between 0.01 and 1000."
                )
            area_costs.append((area_name, cost))
        avoidance_enabled = bool(profile.get("avoidance_enabled", True))
        avoidance_horizon = float(profile.get("avoidance_horizon", 1.5))
        avoidance_weight = float(profile.get("avoidance_weight", 1.0))
        avoidance_priority = int(profile.get("avoidance_priority", 50))
        avoidance_radius_multiplier = float(profile.get("avoidance_radius_multiplier", 1.0))
        if not math.isfinite(avoidance_horizon) or not 0.1 <= avoidance_horizon <= 10.0:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_horizon must be between 0.1 and 10."
            )
        if not math.isfinite(avoidance_weight) or not 0.0 <= avoidance_weight <= 5.0:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_weight must be between 0 and 5."
            )
        if not 0 <= avoidance_priority <= 100:
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_priority must be between 0 and 100."
            )
        if (not math.isfinite(avoidance_radius_multiplier) or
                not 0.1 <= avoidance_radius_multiplier <= 5.0):
            raise ValueError(
                f"Runtime navigation agent {entity_name!r} avoidance_radius_multiplier must be between 0.1 and 5."
            )
        navigation_agents.append((
            entity_name, radius, allowed_modes, excluded_areas,
            sorted(area_costs, key=lambda row: row[0].casefold()),
            avoidance_enabled, avoidance_horizon, avoidance_weight, avoidance_priority,
            avoidance_radius_multiplier,
        ))
    for (entity_name, radius, allowed_modes, excluded_areas, area_costs, avoidance_enabled,
         avoidance_horizon, avoidance_weight, avoidance_priority,
         avoidance_radius_multiplier) in sorted(
        navigation_agents, key=lambda row: row[0].casefold(),
    ):
        records.append("\t".join((
            "NAVAGENT", _encode(entity_name), _number(radius),
            _flag("walk" in allowed_modes), _flag("jump" in allowed_modes),
            _flag("teleport" in allowed_modes), str(len(excluded_areas)),
            *(_encode(name) for name in excluded_areas), str(len(area_costs)),
            *(value for name, cost in area_costs for value in (_encode(name), _number(cost))),
            _flag("climb" in allowed_modes), _flag("vault" in allowed_modes),
            _flag(avoidance_enabled), _number(avoidance_horizon), _number(avoidance_weight),
            str(avoidance_priority), _number(avoidance_radius_multiplier),
        )))
    return records
