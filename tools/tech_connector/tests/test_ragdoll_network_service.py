from __future__ import annotations

import pytest

from tech_connector.game_engine.runtime.tc_ragdoll_network_service import (
    RagdollAuthoritySession,
    RagdollNetworkState,
    ragdoll_packet,
)


def _initial() -> RagdollNetworkState:
    return RagdollNetworkState(
        sequence=0, server_frame=0, character_id="Player", skeleton_id="HeroSkeleton",
        phase="active", phase_alpha=1.0, movement_locked=False, face_up=True,
        selected_get_up_clip="", recovery_position=(0.0, 1.0, 0.0),
    )


def test_server_owns_ragdoll_and_client_applies_ordered_state() -> None:
    server = RagdollAuthoritySession(authority="server", initial=_initial())
    client = RagdollAuthoritySession(authority="client", initial=_initial())
    entered = server.transition("entering", server_frame=10, phase_alpha=0.25)
    receipt = client.apply_authoritative(ragdoll_packet(entered))
    assert receipt == {
        "accepted": True, "corrected": True, "sequence": 1,
        "phase": "entering", "movement_locked": True,
    }
    ragdoll = server.transition("ragdoll", server_frame=14, phase_alpha=1.0)
    packet = ragdoll_packet(ragdoll)
    assert client.apply_authoritative(packet)["accepted"] is True
    assert client.apply_authoritative(packet)["reason"] == "stale"


def test_client_cannot_author_or_accept_tampered_ragdoll_state() -> None:
    client = RagdollAuthoritySession(authority="client", initial=_initial())
    with pytest.raises(PermissionError, match="server"):
        client.transition("ragdoll", server_frame=1)
    server = RagdollAuthoritySession(authority="server", initial=_initial())
    packet = ragdoll_packet(server.transition("ragdoll", server_frame=1))
    packet["movement_locked"] = False
    with pytest.raises(ValueError, match="hash"):
        client.apply_authoritative(packet)


def test_recovery_replication_includes_clip_alignment_and_unlock() -> None:
    server = RagdollAuthoritySession(authority="server", initial=_initial())
    server.transition("ragdoll", server_frame=1)
    recovering = server.transition(
        "recovering", server_frame=20, face_up=False,
        selected_get_up_clip="GetUpFront", recovery_position=(3.0, 1.0, 2.0),
    )
    assert recovering.movement_locked is True
    server.transition("getting_up", server_frame=28, phase_alpha=0.5)
    active = server.transition("active", server_frame=36, phase_alpha=1.0)
    assert active.movement_locked is False
    assert active.selected_get_up_clip == "GetUpFront"
