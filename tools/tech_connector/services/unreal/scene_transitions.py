"""Project the session pin across explicitly reviewed Unreal map changes.

A scene name only constrains the editor session. It never proves that an edit
succeeded. The independent map reader still checks the exact loaded package.
"""
from __future__ import annotations

from collections.abc import Iterable

_MAP_ARGUMENT = {
    "navigation.load_level": "level_path",
    "level.create_validation_map": "map_path",
}


def reviewed_scene_scope(graph: dict, dispatched_ids: Iterable[str]) -> dict:
    """Return the scope after the supplied dispatch prefix without modifying the review.

    Use successful writes in dispatch order before further work. A reconciliation
    probe may also include a write whose reply was lost. Never pass future steps,
    receipt-provided destinations, or the physical order of a serialized DAG.
    """
    snapshot = graph.get("host_session_snapshot") or {}
    ports = graph.get("dcc_session_ports") or {}
    host = snapshot.get("host") or (next(iter(ports)) if len(ports) == 1 else None)
    scene = snapshot.get("scene")
    if host != "unreal" or not isinstance(scene, str) or isinstance(dispatched_ids, str):
        return graph

    rows = graph.get("actions") or []
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(rows):
        return graph
    for key in reversed(tuple(dispatched_ids)):
        row = by_id.get(key)
        if not row or row.get("type") != "execute_dcc":
            continue
        args = row.get("args") or {}
        operation = args.get("operation")
        if args.get("host") != host or operation not in _MAP_ARGUMENT:
            continue
        if args.get("session_port") is not None:
            port = ports.get(host) or snapshot.get("port")
            if str(args["session_port"]) != str(port):
                return graph
        from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
        from unreal_tools.change_inspection import _package

        field = _MAP_ARGUMENT[operation]
        params = args.get("params") or {}
        path = params.get(field, UNREAL_OPERATIONS[operation].optional.get(field))
        if not isinstance(path, str) or path != path.strip():
            return graph
        try:
            package = _package(path)
        except ValueError:
            return graph
        # A full path pin must never degrade to a potentially duplicated short name.
        name = package.rsplit("/", 1)[1]
        if scene.startswith("/"):
            expected = package + "." + name if "." in scene.rsplit("/", 1)[1] else package
        else:
            expected = name
        return {**graph, "host_session_snapshot": {**snapshot, "scene": expected}}
    return graph
