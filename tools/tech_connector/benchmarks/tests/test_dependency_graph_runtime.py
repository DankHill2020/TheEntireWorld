from __future__ import annotations

from array import array
import time

from tech_connector.game_engine.authoring.dependency_graph_runtime_service import (
    cached_evaluation_schedule,
    compile_evaluation_schedule,
)
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph


def _chain_graph(length: int, *, prefix: str = "n") -> EditableRigGraph:
    graph = EditableRigGraph()
    for index in range(length):
        graph.add_node(
            f"Node {index}",
            "math.unit_conversion",
            node_id=f"{prefix}{index}",
            attributes={"value": index, "conversion_factor": 2.0},
        )
    for index in range(length - 1):
        graph.connect_attributes(
            f"{prefix}{index}", "value", f"{prefix}{index + 1}", "value"
        )
    return graph


def test_compact_schedule_orders_edges_and_propagates_only_downstream() -> None:
    graph = _chain_graph(8)
    schedule = cached_evaluation_schedule(graph)

    assert schedule.ordered_node_ids() == tuple(f"n{index}" for index in range(8))
    mask = schedule.downstream_mask(["n5"])
    assert schedule.ordered_node_ids(mask) == ("n5", "n6", "n7")
    assert isinstance(schedule.edge_offsets, array)
    assert isinstance(schedule.edge_targets, array)


def test_direct_propagation_reuses_schedule_and_limits_dirty_wave() -> None:
    graph = _chain_graph(10)
    graph.evaluate_direct_attribute_connections()
    schedule = graph._evaluation_schedule

    graph.set_node_attribute("n7", "value", 99)
    assert graph.evaluate_direct_attribute_connections() == []

    assert graph.nodes["n9"]["attributes"]["value"] == 99
    assert graph._evaluation_schedule is schedule
    stats = graph.evaluation_runtime_stats()
    assert stats["last_direct_dirty_root_count"] == 1
    assert stats["last_direct_evaluated_node_count"] == 3
    assert stats["cache_hits"] >= 1


def test_structural_api_edit_invalidates_cached_schedule() -> None:
    graph = _chain_graph(3)
    first = cached_evaluation_schedule(graph)
    graph.connect_attributes("n0", "other", "n2", "other")
    second = cached_evaluation_schedule(graph)

    assert second is not first
    assert second.edge_count == first.edge_count + 1


def test_bulk_root_insertion_does_not_rescan_existing_siblings() -> None:
    class CountingNodes(dict):
        values_calls = 0

        def values(self):
            self.values_calls += 1
            return super().values()

    graph = EditableRigGraph()
    graph.nodes = CountingNodes()
    for index in range(1_000):
        graph.add_node(f"Node {index}", "dag.transform", node_id=f"n{index}")

    assert graph.nodes.values_calls == 1
    assert graph.nodes["n0"]["source_order"] == 0
    assert graph.nodes["n999"]["source_order"] == 999


def test_deep_hierarchy_build_and_validation_remain_linear_and_non_recursive() -> None:
    graph = EditableRigGraph()
    parent = ""
    started = time.perf_counter()
    for index in range(20_000):
        node_id = f"n{index}"
        graph.add_node(
            f"Node {index}", "dag.transform", node_id=node_id, parent_id=parent,
        )
        parent = node_id
    assert graph.validate() == []
    assert time.perf_counter() - started < 2.0

    graph.nodes["n0"]["dag_parent_id"] = "n19999"
    errors = graph.validate()
    assert any("cyclic DAG hierarchy" in error for error in errors)


def test_cycles_are_reported_without_recursive_walks() -> None:
    graph = _chain_graph(4)
    graph.connect_attributes("n3", "value", "n1", "value")
    schedule = cached_evaluation_schedule(graph)

    assert set(schedule.cyclic_node_ids) == {"n1", "n2", "n3"}
    assert set(graph.evaluate_direct_attribute_connections()) == {"n1", "n2", "n3"}


def test_schedule_exposes_independent_parallel_batches() -> None:
    graph = EditableRigGraph()
    for node_id in ("left", "right", "join"):
        graph.add_node(node_id, "math.unit_conversion", node_id=node_id)
    graph.connect_attributes("left", "output", "join", "left")
    graph.connect_attributes("right", "output", "join", "right")

    schedule = cached_evaluation_schedule(graph)

    assert set(schedule.evaluation_batches()[0]) == {"left", "right"}
    assert schedule.evaluation_batches()[1] == ("join",)
    assert schedule.stats()["max_parallel_width"] == 2


def test_full_rig_evaluation_reuses_forward_schedule() -> None:
    graph = EditableRigGraph()
    graph.add_node(
        "Input", "math.unit_conversion", node_id="input",
        attributes={"input": 3.0, "conversion_factor": 2.0},
    )
    graph.add_node(
        "Output", "math.unit_conversion", node_id="output",
        attributes={"conversion_factor": 4.0},
    )
    graph.connect_attributes("input", "output", "output", "input")

    first = graph.evaluate_local()
    schedule = graph._evaluation_schedule
    second = graph.evaluate_local()

    assert first.attributes["output"]["output"] == 24.0
    assert second.attributes == first.attributes
    assert second.evaluated_node_ids == []
    assert set(second.reused_node_ids) == {"input", "output"}
    assert graph._evaluation_schedule is schedule
    assert graph.evaluation_runtime_stats()["cache_hits"] >= 1


def test_full_evaluation_recooks_only_dirty_node_and_downstream_consumers() -> None:
    graph = EditableRigGraph()
    for index in range(10):
        graph.add_node(
            f"Node {index}", "math.unit_conversion", node_id=f"n{index}",
            attributes={"input": 1.0, "conversion_factor": 2.0},
        )
    for index in range(9):
        graph.connect_attributes(f"n{index}", "output", f"n{index + 1}", "input")

    graph.evaluate_local()
    graph.set_node_attribute("n7", "input", 3.0)
    result = graph.evaluate_local()

    assert result.evaluated_node_ids == ["n7", "n8", "n9"]
    assert set(result.reused_node_ids) == {f"n{index}" for index in range(7)}
    assert result.attributes["n9"]["output"] == 24.0
    stats = graph.evaluation_runtime_stats()
    assert stats["last_full_dirty_root_count"] == 1
    assert stats["last_full_evaluated_node_count"] == 3
    assert stats["last_full_reused_node_count"] == 7


def test_direct_propagation_does_not_consume_full_evaluator_dirty_state() -> None:
    graph = EditableRigGraph()
    graph.add_node(
        "Input", "math.unit_conversion", node_id="input",
        attributes={"input": 3.0, "conversion_factor": 2.0},
    )
    graph.add_node(
        "Output", "math.unit_conversion", node_id="output",
        attributes={"conversion_factor": 4.0},
    )
    graph.connect_attributes("input", "output", "output", "input")
    graph.evaluate_local()

    graph.set_node_attribute("input", "input", 5.0)
    graph.evaluate_direct_attribute_connections()
    result = graph.evaluate_local()

    assert result.evaluated_node_ids == ["input", "output"]
    assert result.attributes["output"]["output"] == 40.0


def test_reused_mutable_outputs_are_isolated_from_result_callers() -> None:
    graph = EditableRigGraph()
    graph.add_node(
        "Matrix", "matrix.literal", node_id="matrix",
        attributes={"matrix": list(range(16))},
    )
    expected = graph.evaluate_local().attributes["matrix"]["output"][0]

    reused = graph.evaluate_local()
    reused.attributes["matrix"]["output"][0] = 999.0
    next_result = graph.evaluate_local()

    assert next_result.attributes["matrix"]["output"][0] == expected


def test_evaluated_output_cache_honors_configured_node_budget(monkeypatch) -> None:
    monkeypatch.setenv("TECH_CONNECTOR_EVALUATION_CACHE_MAX_NODES", "2")
    graph = _chain_graph(3)

    first = graph.evaluate_local()
    second = graph.evaluate_local()

    assert len(first.evaluated_node_ids) == 3
    assert len(second.evaluated_node_ids) == 3
    assert second.reused_node_ids == []
    stats = graph.evaluation_runtime_stats()
    assert stats["evaluated_output_cache_enabled"] is False
    assert stats["evaluated_output_cache_node_count"] == 0


def test_third_party_mutation_can_invalidate_only_its_downstream_wave() -> None:
    graph = _chain_graph(10)
    graph.evaluate_local()
    graph.nodes["n7"]["attributes"]["input"] = 3.0
    graph.invalidate_evaluated_outputs(("n7",))

    result = graph.evaluate_local()

    assert result.evaluated_node_ids == ["n7", "n8", "n9"]


def test_opt_in_node_cook_profile_reports_counts_and_self_time(monkeypatch) -> None:
    monkeypatch.setenv("TECH_CONNECTOR_PROFILE_GRAPH", "1")
    graph = _chain_graph(3)

    graph.evaluate_local()
    graph.evaluate_local()  # clean reuse must not inflate cook counts
    graph.set_node_attribute("n1", "input", 2.0)
    graph.evaluate_local()

    hotspots = {row["node_id"]: row for row in graph.evaluation_hotspots()}
    assert set(hotspots) == {"n0", "n1", "n2"}
    assert hotspots["n0"]["cook_count"] == 1
    assert hotspots["n1"]["cook_count"] == 2
    assert hotspots["n2"]["cook_count"] == 2
    assert all(row["total_ms"] >= row["last_ms"] >= 0.0 for row in hotspots.values())


def test_large_schedule_has_bounded_compact_storage_and_fast_reuse() -> None:
    count = 10_000
    nodes = {
        f"n{index}": {"evaluation_mode": "local", "node_type": "math.unit_conversion"}
        for index in range(count)
    }
    connections = {
        f"e{index}": {
            "source_node": f"n{index}", "source_attribute": "output",
            "target_node": f"n{index + 1}", "target_attribute": "input",
            "connection_type": "attribute",
        }
        for index in range(count - 1)
    }
    schedule = compile_evaluation_schedule(nodes, connections)

    assert schedule.node_count == count
    assert schedule.edge_count == count - 1
    assert schedule.memory_bytes() < 2 * 1024 * 1024
    started = time.perf_counter()
    schedule.downstream_mask(["n9990"])
    assert time.perf_counter() - started < 0.1
    assert schedule.stats()["last_dirty_node_count"] == 10


def test_large_full_evaluator_reuses_clean_outputs_and_recooks_small_dirty_tail() -> None:
    count = 5_000
    graph = EditableRigGraph(
        nodes={
            f"n{index}": {
                "id": f"n{index}", "evaluation_mode": "local",
                "node_type": "math.unit_conversion",
                "attributes": {"input": 1.0, "conversion_factor": 2.0},
            }
            for index in range(count)
        },
        connections={
            f"e{index}": {
                "source_node": f"n{index}", "source_attribute": "output",
                "target_node": f"n{index + 1}", "target_attribute": "input",
                "connection_type": "attribute",
            }
            for index in range(count - 1)
        },
    )
    graph.evaluate_local()

    started = time.perf_counter()
    clean = graph.evaluate_local()
    graph.nodes["n4990"]["attributes"]["input"] = 3.0
    graph.invalidate_evaluated_outputs(("n4990",))
    dirty = graph.evaluate_local()
    elapsed = time.perf_counter() - started

    assert clean.evaluated_node_ids == []
    assert len(clean.reused_node_ids) == count
    assert dirty.evaluated_node_ids == [f"n{index}" for index in range(4990, 5000)]
    assert elapsed < 1.0
