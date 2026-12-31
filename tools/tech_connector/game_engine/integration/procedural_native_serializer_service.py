from __future__ import annotations

"""Target-native procedural graph documents with lossless TC round-tripping."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Mapping

from tech_connector.game_engine.authoring.procedural_generation_service import ProceduralGraph
from .procedural_transfer_service import TARGET_NODE_MAPPINGS, procedural_target_capabilities


@dataclass(frozen=True)
class ProceduralNativeDocument:
    target: str
    schema: str
    graph_id: str
    nodes: tuple[dict[str, Any], ...]
    links: tuple[dict[str, Any], ...]
    unsupported_nodes: tuple[str, ...]
    fallback: str
    tc_source_graph: dict[str, Any]

    @property
    def lossless(self) -> bool: return not self.unsupported_nodes
    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["lossless"] = self.lossless
        # A plain adapter must keep its behavior even if the TC extension is stripped.
        for key in ("name", "seed", "metadata", "output_node"):
            if key in self.tc_source_graph:
                data[key] = deepcopy(self.tc_source_graph[key])
        return data


TARGET_GRAPH_SCHEMAS = {
    "unreal": "unreal.pcg.graph.adapter.v1",
    "blender": "blender.geometry_nodes.adapter.v1",
    "houdini": "houdini.sop.network.adapter.v1",
    "unity": "unity.tc.procedural.graph.v1",
    "godot": "godot.tc.procedural.resource.v1",
}


def serialize_native_procedural_graph(graph: ProceduralGraph, target: str) -> ProceduralNativeDocument:
    normalized = str(target or "").strip().lower()
    procedural_target_capabilities(normalized)
    mapping = TARGET_NODE_MAPPINGS[normalized]; nodes: list[dict[str, Any]] = []; links: list[dict[str, Any]] = []
    unsupported: list[str] = []
    for node_id in _order(graph):
        node = graph.nodes[node_id]; native_type = mapping.get(node.operation, "")
        if not native_type: unsupported.append(node_id)
        nodes.append({"id": node_id, "native_type": native_type or "TC_BakedGeometry",
                      "tc_operation": node.operation, "label": node.label, "enabled": node.enabled,
                      "position": [node.x, node.y], "parameters": deepcopy(node.parameters),
                      "execution": "native" if native_type else "baked_fallback"})
        links.extend({"source_node": source, "source_socket": "geometry", "target_node": node_id,
                      "target_socket": f"input_{index}"} for index, source in enumerate(node.inputs))
    return ProceduralNativeDocument(normalized, TARGET_GRAPH_SCHEMAS[normalized], graph.graph_id,
                                    tuple(nodes), tuple(links), tuple(unsupported),
                                    "baked_mesh_and_instance_manifest" if unsupported else "none",
                                    graph.to_dict())


def _graph_from_adapter(document, target):
    """Decode every node and socket. A missing connection changes graph semantics."""
    mapping = TARGET_NODE_MAPPINGS[target]
    graph = ProceduralGraph(name=str(document.get("name") or "Imported Procedural Graph"),
                            graph_id=str(document.get("graph_id") or "imported_procedural"),
                            seed=int(document.get("seed", 0)), metadata=deepcopy(document.get("metadata") or {}))
    for row in document.get("nodes") or ():
        key = row.get("id")
        if not isinstance(key, str) or not key or key.strip() != key:
            raise ValueError("Every procedural node needs an unambiguous ID.")
        native = row.get("native_type")
        operation = str(row.get("tc_operation") or "").strip().lower()
        if not operation:
            choices = [op for op, value in mapping.items() if value == native]
            if len(choices) != 1:
                raise ValueError(f"Unknown or ambiguous native node type for {key}.")
            operation = choices[0]
        if native and mapping.get(operation, "TC_BakedGeometry") != native:
            raise ValueError(f"Native type disagrees with operation at {key}.")
        position = row.get("position", (0, 0))
        enabled = row.get("enabled", True)
        if (type(enabled) is not bool or not isinstance(position, (tuple, list)) or len(position) != 2
                or any(type(coord) not in (int, float) for coord in position)):
            raise ValueError(f"Invalid enabled flag or editor position at {key}.")
        node = graph.add_node(key, operation, parameters=dict(row.get("parameters") or {}),
                              label=str(row.get("label") or ""))
        node.enabled = enabled
        node.x, node.y = map(float, position)

    sockets = {}
    for link in document.get("links") or ():
        source, dest = link.get("source_node"), link.get("target_node")
        if source not in graph.nodes or dest not in graph.nodes:
            raise ValueError("A procedural link has a missing endpoint.")
        if link.get("source_socket", "geometry") != "geometry":
            raise ValueError("Unsupported procedural output socket.")
        socket = link.get("target_socket")
        slots = sockets.setdefault(dest, {})
        if socket is None and not slots:
            slots[None] = source
            continue
        index = str(socket).removeprefix("input_")
        if not index.isdecimal() or socket != f"input_{int(index)}" or None in slots or int(index) in slots:
            raise ValueError(f"Ambiguous procedural input at {dest}.")
        slots[int(index)] = source
    for dest, slots in sockets.items():
        if None in slots:
            graph.nodes[dest].inputs = [slots[None]]
        else:
            if set(slots) != set(range(len(slots))):
                raise ValueError(f"Missing procedural input socket at {dest}.")
            graph.nodes[dest].inputs = [slots[i] for i in range(len(slots))]
    if "output_node" in document:
        graph.output_node = str(document["output_node"] or "")
    elif document.get("tc_source_graph") is None:
        used = {key for node in graph.nodes.values() for key in node.inputs}
        candidates = set(graph.nodes) - used
        if len(candidates) != 1:
            raise ValueError("The adapter needs an explicit output node.")
        graph.output_node = candidates.pop()
    return graph


def deserialize_native_procedural_graph(document: Mapping[str, Any]) -> ProceduralGraph:
    """Validate both representations when the adapter includes a round-trip source."""
    target = str(document.get("target") or "").strip().lower()
    source = document.get("tc_source_graph")
    adapter = source is None or "nodes" in document or "links" in document
    if target or adapter:
        if target not in TARGET_GRAPH_SCHEMAS or document.get("schema", TARGET_GRAPH_SCHEMAS[target]) != TARGET_GRAPH_SCHEMAS[target]:
            raise ValueError("Unsupported procedural adapter target or schema.")
    if source is None:
        graph = _graph_from_adapter(document, target)
    else:
        if not isinstance(source, Mapping) or any(
            not isinstance(row, Mapping) or type(row.get("enabled", True)) is not bool
            for row in source.get("nodes") or ()
        ):
            raise ValueError("Invalid embedded procedural nodes.")
        graph = ProceduralGraph.from_dict(dict(source))
        if len(graph.nodes) != len(source.get("nodes") or ()) or "" in graph.nodes:
            raise ValueError("Missing or duplicate node IDs in the procedural source.")
        for key in ("graph_id", "name", "seed", "metadata", "output_node"):
            if key in document and json.dumps(document[key], sort_keys=True) != json.dumps(getattr(graph, key), sort_keys=True):
                raise ValueError(f"Adapter {key} disagrees with the embedded source.")
        if adapter:
            native = _graph_from_adapter(document, target)
            if json.dumps(native.to_dict()["nodes"], sort_keys=True) != json.dumps(graph.to_dict()["nodes"], sort_keys=True):
                raise ValueError("Adapter nodes or links disagree with the embedded source.")
    problems = graph.validate()
    if problems:
        raise ValueError("Invalid procedural graph: " + ", ".join(problems))
    return graph


def write_native_procedural_graph(graph: ProceduralGraph, target: str, path: str | Path) -> Path:
    destination = Path(path).expanduser().resolve(); destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(serialize_native_procedural_graph(graph, target).to_dict(), indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    return destination


def _order(graph: ProceduralGraph) -> list[str]:
    ordered: list[str] = []; visited: set[str] = set()
    def visit(node_id: str) -> None:
        if node_id in visited: return
        for source in graph.nodes[node_id].inputs:
            if source in graph.nodes: visit(source)
        visited.add(node_id); ordered.append(node_id)
    for node_id in sorted(graph.nodes): visit(node_id)
    return ordered


__all__ = ["ProceduralNativeDocument", "TARGET_GRAPH_SCHEMAS", "deserialize_native_procedural_graph",
           "serialize_native_procedural_graph", "write_native_procedural_graph"]
