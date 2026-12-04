from __future__ import annotations

import json

from tech_connector.game_engine.integration.production_soak_golden_qualification_service import (
    CORE_VERTICAL_SLICE_TEMPLATES,
    REPRESENTATIVE_TEMPLATES,
    _finite_state,
    _memory_stability,
)


def test_soak_memory_stability_accepts_plateau_and_rejects_growth(tmp_path):
    stable = tmp_path / "stable.jsonl"
    stable.write_text("\n".join(json.dumps({
        "type": "frame", "frame": index * 60,
        "private_bytes": 100_000_000 + index * 500_000,
        "working_set_bytes": 120_000_000 + index * 500_000,
    }) for index in range(12)) + "\n", encoding="utf-8")
    assert _memory_stability(stable)["stable"] is True

    growing = tmp_path / "growing.jsonl"
    growing.write_text("\n".join(json.dumps({
        "type": "frame", "frame": index * 60,
        "private_bytes": 100_000_000 + index * 50_000_000,
        "working_set_bytes": 120_000_000 + index * 50_000_000,
    }) for index in range(12)) + "\n", encoding="utf-8")
    assert _memory_stability(growing)["stable"] is False


def test_soak_golden_state_must_be_finite_and_covers_representative_families():
    assert _finite_state({"variables": {"health": 100.0}, "position": [0.0, 1.0, 2.0]})
    assert not _finite_state({"variables": {"health": float("nan")}})
    assert CORE_VERTICAL_SLICE_TEMPLATES == (
        "third_person/combat",
        "fighting/versus",
        "first_person/arena_shooter",
    )
    assert set(CORE_VERTICAL_SLICE_TEMPLATES).issubset(REPRESENTATIVE_TEMPLATES)
    assert len(REPRESENTATIVE_TEMPLATES) == 7
    assert len({value.split("/", 1)[0] for value in REPRESENTATIVE_TEMPLATES}) == 6


def test_production_soak_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    operation = native_editor_operation_catalog()["native.qualify_production_soak_golden"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "qualify production soak golden"
    ) == "native.qualify_production_soak_golden"
    assert native_editor_operation_from_text(
        "Run the core vertical slice qualification"
    ) == "native.qualify_production_soak_golden"
