from __future__ import annotations

from tech_connector.game_engine.authoring.game_template_service import available_game_templates
from tech_connector.game_engine.integration.template_task_parity_qualification_service import (
    TASK_CONTRACTS,
    _state_changed,
)


def test_template_task_contracts_cover_every_catalog_variant():
    expected = {str(row["qualified_id"]) for row in available_game_templates()}
    assert set(TASK_CONTRACTS) == expected
    assert all(set(contract) == {"actions", "operations"} for contract in TASK_CONTRACTS.values())


def test_template_task_state_comparison_detects_variables_entities_and_motion():
    baseline = {"variables": {"ammo": 30}, "entities": [{"name": "Player", "position": [0, 1, 0]}]}
    assert not _state_changed(baseline, baseline)
    assert _state_changed(baseline, {"variables": {"ammo": 29}, "entities": baseline["entities"]})
    assert _state_changed(baseline, {"variables": baseline["variables"], "entities": [
        {"name": "Player", "position": [1, 1, 0]},
    ]})
    assert _state_changed(baseline, {"variables": baseline["variables"], "entities": [
        *baseline["entities"], {"name": "Projectile", "position": [0, 1, 1]},
    ]})


def test_template_task_qualification_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )
    operation = native_editor_operation_catalog()["native.qualify_template_task_parity"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "qualify template task parity"
    ) == "native.qualify_template_task_parity"


def test_native_rig_proof_cannot_replace_other_traces_or_failed_checks():
    from tech_connector.game_engine.integration.template_task_parity_qualification_service import (
        _operations_executed,
    )

    operations = {"vehicle.drive", "vehicle.suspension", "race.time_trial"}
    counts = {"race.time_trial": 6}
    assert not _operations_executed(operations, counts, {})
    assert not _operations_executed(operations, {}, {"verified": True})
    assert _operations_executed(operations, counts, {"verified": True})
    legacy = dict.fromkeys(operations, 6)
    assert _operations_executed(operations, legacy, {})
    assert not _operations_executed(operations, legacy, {"verified": False})


def test_vehicle_task_requires_forces_and_complete_bound_rig(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import pytest

    from tech_connector.game_engine.authoring import playable_level_service
    from tech_connector.game_engine.integration import vehicle_motion_review
    from tech_connector.game_engine.integration.template_task_parity_qualification_service import (
        _vehicle_rig_evidence,
    )
    from tech_connector.game_engine.runtime import player_vehicle_records
    from tech_connector.game_engine.scene import federated_scene_service

    package = tmp_path / "packages" / "free_drive"
    scene = tmp_path / "workspaces" / package.name / "course.tcscene"
    scene.parent.mkdir(parents=True)
    scene.touch()
    manifest = package / "Content" / "main.tcruntime"
    manifest.parent.mkdir(parents=True)
    records = ["VEHICLERIG\tRover\t1"] + [
        f"GRAPH\ttick\tn{i}\tvehicle.{op}\tcourse\t0\tRover\t1\t1\t1\t1\t1\t1"
        for i, op in enumerate(("drive", "suspension"))
    ]
    manifest.write_text("\n".join(records), encoding="utf-8")
    (package / "TC_PLAYER_BUILD.json").write_text(json.dumps({"source_scene": str(scene)}), encoding="utf-8")
    actor = {"name": "Rover", "vehicle_rig": {"wheels": [{}]}}
    scene_doc = SimpleNamespace(metadata={"runtime_world": {"entities": [actor]}})
    monkeypatch.setattr(federated_scene_service, "load_federated_scene", lambda _: (scene_doc, {}))
    monkeypatch.setattr(player_vehicle_records, "prepare_vehicle_rigs", lambda *_: None)
    monkeypatch.setattr(vehicle_motion_review, "review_vehicle_motion", lambda *_, **kw: {
        "verified": kw["require_motion"] and kw["require_meshes"] and kw["require_steering"],
    })
    omitted = set()

    def replay(player, level, output, lines, ticks, *, vehicle_trace, **kwargs):
        frames = []
        for line in lines:
            duration, steer, throttle, *_ = line.split()
            wheel = {
                "drive_force": 0 if "drive" in omitted else float(throttle),
                "steering_angle": float(steer), "brake_force": int("handbrake" in line),
                "suspension_force": 0 if "load" in omitted else 20,
                "compression": .05, "grounded": True, "angular_velocity": 0,
            }
            for _ in range(int(duration)):
                frames.append(json.dumps({"chassis": "Rover", "frame": len(frames) + 1, "wheels": [wheel]}))
        vehicle_trace.write_text("\n".join(frames), encoding="utf-8")
        return {"events": ["VehicleHeadlights:Rover", "VehicleReset:Rover"]}

    monkeypatch.setattr(playable_level_service, "run_native_replay", replay)
    state = {"variables": {"Rover.physical_vehicle": 1}}
    assert _vehicle_rig_evidence(package, tmp_path, state)["verified"]
    for fault in ("drive", "load"):
        omitted.clear()
        omitted.add(fault)
        assert not _vehicle_rig_evidence(package, tmp_path, state)["verified"]
    manifest.write_text("\n".join(records[:-1]), encoding="utf-8")
    with pytest.raises(ValueError, match="tick bindings"):
        _vehicle_rig_evidence(package, tmp_path, state)
