"""Compact cached scheduling and dirty propagation for editable dependency graphs."""

from __future__ import annotations

from array import array
from collections import deque
from dataclasses import dataclass, field
import hashlib
import os
import sys
import time
from typing import Any, Iterable, Mapping


def _text_digest(digest: Any, value: Any) -> None:
    digest.update(str(value or "").encode("utf-8", errors="surrogatepass"))
    digest.update(b"\0")


def topology_signature(
    nodes: Mapping[str, Mapping[str, Any]],
    connections: Mapping[str, Mapping[str, Any]],
) -> bytes:
    """Return a bounded fingerprint that detects direct mutable-dict edits."""
    digest = hashlib.blake2b(digest_size=16)
    digest.update(len(nodes).to_bytes(8, "little"))
    digest.update(len(connections).to_bytes(8, "little"))
    for node_id, node in nodes.items():
        _text_digest(digest, node_id)
        _text_digest(digest, node.get("evaluation_mode") or "local")
        _text_digest(digest, node.get("node_type") or node.get("source_type"))
    for connection_id, connection in connections.items():
        _text_digest(digest, connection_id)
        _text_digest(digest, connection.get("connection_type") or "attribute")
        _text_digest(digest, connection.get("source_node"))
        _text_digest(digest, connection.get("source_attribute"))
        _text_digest(digest, connection.get("target_node"))
        _text_digest(digest, connection.get("target_attribute"))
    return digest.digest()


@dataclass
class CompactEvaluationSchedule:
    """Forward-evaluation schedule stored as compact CSR adjacency arrays."""

    signature: bytes
    node_ids: tuple[str, ...]
    source_proxy_node_ids: tuple[str, ...]
    node_index: dict[str, int]
    edge_offsets: array
    edge_targets: array
    edge_connection_ids: tuple[str, ...]
    edge_source_attributes: tuple[str, ...]
    edge_target_attributes: tuple[str, ...]
    topological_order: tuple[int, ...]
    node_levels: array
    cyclic_node_indices: tuple[int, ...]
    transform_node_ids: tuple[str, ...]
    compiled_seconds: float
    source_nodes_id: int = 0
    source_connections_id: int = 0
    source_node_count: int = 0
    source_connection_count: int = 0
    cache_hits: int = 0
    _last_dirty_count: int = field(default=0, repr=False)

    @property
    def node_count(self) -> int:
        return len(self.node_ids)

    @property
    def edge_count(self) -> int:
        return len(self.edge_targets)

    @property
    def cyclic_node_ids(self) -> tuple[str, ...]:
        return tuple(self.node_ids[index] for index in self.cyclic_node_indices)

    def downstream_mask(self, dirty_node_ids: Iterable[str]) -> bytearray:
        """Mark dirty nodes and every reachable dependent without Python sets."""
        affected = bytearray(self.node_count)
        queue: deque[int] = deque()
        for node_id in dirty_node_ids:
            index = self.node_index.get(str(node_id))
            if index is None or affected[index]:
                continue
            affected[index] = 1
            queue.append(index)
        while queue:
            source = queue.popleft()
            for offset in range(self.edge_offsets[source], self.edge_offsets[source + 1]):
                target = self.edge_targets[offset]
                if not affected[target]:
                    affected[target] = 1
                    queue.append(target)
        self._last_dirty_count = affected.count(1)
        return affected

    def ordered_node_ids(self, mask: bytearray | None = None) -> tuple[str, ...]:
        if mask is None:
            return tuple(self.node_ids[index] for index in self.topological_order)
        return tuple(self.node_ids[index] for index in self.topological_order if mask[index])

    def evaluation_batches(self, mask: bytearray | None = None) -> tuple[tuple[str, ...], ...]:
        """Return independent level batches suitable for a future parallel executor."""
        batches: list[list[str]] = []
        for index in self.topological_order:
            if mask is not None and not mask[index]:
                continue
            level = self.node_levels[index]
            while len(batches) <= level:
                batches.append([])
            batches[level].append(self.node_ids[index])
        return tuple(tuple(batch) for batch in batches if batch)

    def memory_bytes(self) -> int:
        """Report owned container bytes without double-counting shared graph strings."""
        return sum((
            sys.getsizeof(self.node_ids),
            sys.getsizeof(self.source_proxy_node_ids),
            sys.getsizeof(self.node_index),
            sys.getsizeof(self.edge_offsets),
            sys.getsizeof(self.edge_targets),
            sys.getsizeof(self.edge_connection_ids),
            sys.getsizeof(self.edge_source_attributes),
            sys.getsizeof(self.edge_target_attributes),
            sys.getsizeof(self.topological_order),
            sys.getsizeof(self.node_levels),
            sys.getsizeof(self.cyclic_node_indices),
            sys.getsizeof(self.transform_node_ids),
        ))

    def stats(self) -> dict[str, Any]:
        widths: dict[int, int] = {}
        for index in self.topological_order:
            level = int(self.node_levels[index])
            widths[level] = widths.get(level, 0) + 1
        return {
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "cyclic_node_count": len(self.cyclic_node_indices),
            "transform_node_count": len(self.transform_node_ids),
            "compiled_ms": round(self.compiled_seconds * 1000.0, 3),
            "cache_hits": self.cache_hits,
            "last_dirty_node_count": self._last_dirty_count,
            "schedule_memory_bytes": self.memory_bytes(),
            "storage": "compressed_sparse_row",
            "critical_path_levels": max(widths, default=-1) + 1,
            "max_parallel_width": max(widths.values(), default=0),
        }


def compile_evaluation_schedule(
    nodes: Mapping[str, Mapping[str, Any]],
    connections: Mapping[str, Mapping[str, Any]],
    *,
    signature: bytes | None = None,
) -> CompactEvaluationSchedule:
    """Compile local nodes and attribute edges into a stable forward schedule."""
    started = time.perf_counter()
    node_ids = tuple(
        str(node_id)
        for node_id, node in nodes.items()
        if str(node.get("evaluation_mode") or "local") == "local"
    )
    local = set(node_ids)
    source_proxy_node_ids = tuple(str(node_id) for node_id in nodes if str(node_id) not in local)
    node_index = {node_id: index for index, node_id in enumerate(node_ids)}
    edge_counts = [0] * len(node_ids)
    indegree = array("I", [0]) * len(node_ids)
    edge_total = 0
    for connection in connections.values():
        if str(connection.get("connection_type") or "attribute") != "attribute":
            continue
        source = node_index.get(str(connection.get("source_node") or ""))
        target = node_index.get(str(connection.get("target_node") or ""))
        if source is None or target is None:
            continue
        edge_total += 1
        edge_counts[source] += 1
        if source != target:
            indegree[target] += 1

    edge_offsets = array("I", [0])
    for count in edge_counts:
        edge_offsets.append(edge_offsets[-1] + count)
    cursor = list(edge_offsets[:-1])
    edge_targets = array("I", [0]) * edge_total
    edge_connection_ids = [""] * edge_total
    edge_source_attributes = [""] * edge_total
    edge_target_attributes = [""] * edge_total
    for connection_id, connection in connections.items():
        if str(connection.get("connection_type") or "attribute") != "attribute":
            continue
        source = node_index.get(str(connection.get("source_node") or ""))
        target = node_index.get(str(connection.get("target_node") or ""))
        if source is None or target is None:
            continue
        offset = cursor[source]
        cursor[source] += 1
        edge_targets[offset] = target
        edge_connection_ids[offset] = str(connection_id)
        edge_source_attributes[offset] = str(connection.get("source_attribute") or "")
        edge_target_attributes[offset] = str(connection.get("target_attribute") or "")

    pending = array("I", indegree)
    node_levels = array("I", [0]) * len(node_ids)
    queue = deque(index for index, degree in enumerate(pending) if degree == 0)
    topological_order: list[int] = []
    while queue:
        source = queue.popleft()
        topological_order.append(source)
        for offset in range(edge_offsets[source], edge_offsets[source + 1]):
            target = edge_targets[offset]
            if target == source:
                continue
            node_levels[target] = max(node_levels[target], node_levels[source] + 1)
            pending[target] -= 1
            if pending[target] == 0:
                queue.append(target)
    cyclic = tuple(index for index, degree in enumerate(pending) if degree > 0)
    transform_node_ids = tuple(
        node_id
        for node_id in node_ids
        if str(nodes[node_id].get("node_type") or nodes[node_id].get("source_type") or "")
        in {"dag.transform", "dag.joint", "dag.control"}
    )
    return CompactEvaluationSchedule(
        signature=topology_signature(nodes, connections) if signature is None else signature,
        node_ids=node_ids,
        source_proxy_node_ids=source_proxy_node_ids,
        node_index=node_index,
        edge_offsets=edge_offsets,
        edge_targets=edge_targets,
        edge_connection_ids=tuple(edge_connection_ids),
        edge_source_attributes=tuple(edge_source_attributes),
        edge_target_attributes=tuple(edge_target_attributes),
        topological_order=tuple(topological_order),
        node_levels=node_levels,
        cyclic_node_indices=cyclic,
        transform_node_ids=transform_node_ids,
        compiled_seconds=time.perf_counter() - started,
        source_nodes_id=id(nodes),
        source_connections_id=id(connections),
        source_node_count=len(nodes),
        source_connection_count=len(connections),
    )


def cached_evaluation_schedule(graph: Any) -> CompactEvaluationSchedule:
    """Reuse a schedule until an API structural edit invalidates it.

    Mutable graph dictionaries remain supported for loading and bulk import. Code
    that mutates topology directly after evaluation must call the graph's
    ``invalidate_evaluation_schedule`` method. Set
    ``TECH_CONNECTOR_VERIFY_GRAPH_TOPOLOGY=1`` to fingerprint every reuse while
    diagnosing third-party mutations.
    """
    nodes = getattr(graph, "nodes", {})
    connections = getattr(graph, "connections", {})
    cached = getattr(graph, "_evaluation_schedule", None)
    if isinstance(cached, CompactEvaluationSchedule):
        same_shape = (
            cached.source_nodes_id == id(nodes)
            and cached.source_connections_id == id(connections)
            and cached.source_node_count == len(nodes)
            and cached.source_connection_count == len(connections)
        )
        verify = os.environ.get("TECH_CONNECTOR_VERIFY_GRAPH_TOPOLOGY") == "1"
        if same_shape and (not verify or cached.signature == topology_signature(nodes, connections)):
            cached.cache_hits += 1
            return cached
    verify = os.environ.get("TECH_CONNECTOR_VERIFY_GRAPH_TOPOLOGY") == "1"
    signature = topology_signature(nodes, connections) if verify else b""
    schedule = compile_evaluation_schedule(nodes, connections, signature=signature)
    setattr(graph, "_evaluation_schedule", schedule)
    return schedule


__all__ = [
    "CompactEvaluationSchedule",
    "cached_evaluation_schedule",
    "compile_evaluation_schedule",
    "topology_signature",
]
