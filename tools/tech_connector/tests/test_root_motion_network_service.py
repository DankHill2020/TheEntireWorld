from __future__ import annotations

import pytest

from tech_connector.game_engine.runtime.tc_root_motion_network_service import (
    RootMotionDelta, RootMotionPredictionSession, root_motion_packet,
)


def test_authoritative_root_motion_reconciles_and_replays_prediction():
    server = RootMotionPredictionSession()
    client = RootMotionPredictionSession()
    for frame in range(1, 21):
        authoritative = RootMotionDelta((0.0, 0.0, 0.1), 1.0)
        server.advance(authoritative)
        client.advance(RootMotionDelta((0.0, 0.0, 0.2), 1.0) if frame == 5 else authoritative)

    receipt = client.apply_authoritative(root_motion_packet(server.states[5]))

    assert receipt["corrected"] is True
    assert receipt["replayed_through_frame"] == 20
    assert client.state == server.state


def test_root_motion_rejects_tampering_and_stale_packets():
    session = RootMotionPredictionSession()
    packet = root_motion_packet(session.advance(RootMotionDelta((1.0, 0.0, 0.0), 90.0)))
    assert session.apply_authoritative(packet)["accepted"] is True
    assert session.apply_authoritative(packet)["reason"] == "stale"
    packet["position"][0] = 200.0
    with pytest.raises(ValueError, match="hash"):
        RootMotionPredictionSession().apply_authoritative(packet)
