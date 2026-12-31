"""Cook a collection of pre-fractured level actors into native piece records.

Each piece binds to one visible actor with a solid collider by its actor name
(or its own ID if actor is omitted). The collection owns the rigid bodies.
"""
from __future__ import annotations

from collections import Counter

from .fracture_collection import _build_graph, _id, _number
from .player_record_values import _encode, _flag, _real


def collection_schema(identifier, record):
    positive = {"type": "number", "exclusiveMinimum": 0}
    speed = {"type": "number", "minimum": 0}
    links = {"type": "array", "items": identifier, "uniqueItems": True}
    piece = record({
        "id": identifier, "actor": {"type": "string", "minLength": 1}, "anchored": {"type": "boolean"},
        "neighbors": links, "mass": positive, "minimum_speed": speed, "strain_threshold": positive,
    }, "id")
    group = record({"id": identifier, "children": {**links, "minItems": 1}, "strain_threshold": positive},
                   "id", "children")
    collection = record({"id": identifier, "minimum_speed": speed,
                         "pieces": {"type": "array", "minItems": 1, "items": piece},
                         "clusters": {"type": "array", "items": group}}, "id", "pieces")
    return {"type": "array", "minItems": 1, "items": collection, "description": (
        "Append breakable structures. Each piece binds to a separate visible solid actor without a rigid body "
        "(defaults to its id). Neighbors form undirected support links. Anchors stay fixed. Damage accumulates "
        "from qualifying impact impulses until the piece and cluster thresholds are reached. Pieces losing "
        "their last path to an anchor also fall. Use positive masses in kg and minimum speeds in m/s.")}


def fracture_records(collections, entities, *, partial=False):
    """In patch preflight, defer missing actors until the patch is merged with the actual level."""
    if not isinstance(collections, list):
        raise ValueError("fracture_collections must be an array.")
    actors = {entity.get("name"): entity for entity in entities}
    counts = Counter(entity.get("name") for entity in entities)
    seen, assigned, records = set(), set(), []
    for collection in collections:
        if not isinstance(collection, dict):
            raise ValueError("Each fracture collection must be an object.")
        group = _id(collection.get("id"))
        if group in seen or ":" in group:
            raise ValueError("Use unique fracture collection IDs without colons.")
        seen.add(group)
        graph = _build_graph(collection)
        pieces = {_id(row.get("id", i)): row for i, row in enumerate(collection["pieces"])}
        names = {key: _id(row.get("actor", key)) for key, row in pieces.items()}
        for key in sorted(pieces):
            actor, row = names[key], pieces[key]
            if ":" in key or actor in assigned or counts[actor] > 1 or (actor not in actors and not partial):
                raise ValueError(f"Fracture piece {key} needs a unique level actor and an ID without colons.")
            if actor in actors:
                entity = actors[actor]
                render, collider = entity.get("render"), entity.get("collider")
                if (not render or not render.get("visible", True) or not collider or collider.get("trigger")
                        or collider.get("is_trigger") or not collider.get("enabled", True) or entity.get("rigid_body")
                        or entity.get("attachment") or entity.get("character_controller") or entity.get("editor_locked")):
                    raise ValueError(f"{actor} must be an unlocked, visible solid without a separate body or attachment.")
            assigned.add(actor)
            mass = _number(row.get("mass", 1.), "Piece mass", positive=True)
            speed = _number(row.get("minimum_speed", collection.get("minimum_speed", .5)), "Minimum closing speed")
            if speed < 0:
                raise ValueError("Minimum closing speed must be nonnegative.")
            if partial:
                continue
            records.append("\t".join((
                "FRACTUREPIECE", _encode(group), _encode(key), _encode(actor),
                _flag(key in graph.anchors), _real(graph.thresholds[key]), _real(mass), _real(speed),
                *(_encode(names[neighbor]) for neighbor in sorted(graph.links[key])),
            )))
    return records
