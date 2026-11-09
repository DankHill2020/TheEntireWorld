from __future__ import annotations

import json

from tech_connector.game_engine.integration import animation_physics_gate_closure_service as gates

from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
    _tc_projectile_world,
    write_gate_closure_receipt,
)


def test_projectile_fixture_forces_eight_substeps() -> None:
    discrete = _tc_projectile_world(ccd=False, maximum_substeps=1)
    substepped = _tc_projectile_world(ccd=True, maximum_substeps=8)
    assert discrete["entities"][1]["rigid_body"]["velocity"] == [600.0, 0.0, 0.0]
    assert discrete["simulation"]["fixed_timestep_seconds"] == 1.0 / 60.0
    assert substepped["simulation"]["fixed_timestep_seconds"] == 1.0 / 480.0
    assert substepped["simulation"]["maximum_substeps"] == 8
    assert substepped["entities"][1]["rigid_body"]["continuous_collision"] is True


def test_gate_receipt_requires_every_gate(tmp_path) -> None:
    passed = {"status": "passed"}
    receipt = write_gate_closure_receipt(
        tmp_path, control_rig=passed, root_motion=passed,
        physics=passed, graphical_capture=passed,
    )
    assert receipt["status"] == "passed"
    stored = json.loads((tmp_path / "animation_physics_gate_closure.json").read_text())
    assert stored["schema"] == "tech_connector.animation_physics_gate_closure.v1"
    failed = write_gate_closure_receipt(
        tmp_path, control_rig=passed, root_motion={"status": "failed"},
        physics=passed, graphical_capture=passed,
    )
    assert failed["status"] == "failed"


def test_packaged_ragdoll_capture_requires_ordered_visible_lifecycle(tmp_path, monkeypatch) -> None:
    content = tmp_path / "Content"
    content.mkdir()
    (content / "capture.bmp").write_bytes(b"BM" + bytes(64))
    monkeypatch.setattr(gates, "validate_windowed_player", lambda *_args, **_kwargs: {
        "status": "passed", "renderer": "d3d11", "screenshot": "Content/capture.bmp",
        "skinned_draws_min": 1, "debug_snapshot_written": True,
        "ragdoll_events": [
            "RagdollRequested:Hero", "RagdollEntered:Hero",
            "RagdollRecoveryStarted:Hero:face_up", "RagdollGetUpStarted:Hero:face_up",
            "RagdollRecovered:Hero",
        ],
    })
    receipt = gates.qualify_packaged_ragdoll_capture(tmp_path)
    assert receipt["status"] == "passed"
    assert all(receipt["checks"].values())
