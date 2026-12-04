from __future__ import annotations

from tech_connector.game_engine.integration.network_runtime_qualification_service import (
    qualify_combat_replication_runtime,
    qualify_networked_runtime,
)
from tech_connector.game_engine.runtime.tc_network_impairment_service import (
    DeterministicNetworkSimulator,
    NetworkImpairmentProfile,
)


def test_packaged_transport_qualifies_allow_listed_scalar_replication(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration import animation_physics_gate_closure_service as gate

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "Content" / "main.tcruntime").write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    launches = []

    class Process:
        next_pid = 100

        def __init__(self, command, **_kwargs):
            self.command = command
            self.pid = Process.next_pid
            Process.next_pid += 1
            self.returncode = 0
            launches.append(command)

        def communicate(self, timeout):
            assert timeout == 60
            if "--root-motion-client-port" in self.command:
                return (
                    "TC_ROOT_MOTION_CLIENT_OK packets=118 corrections=2 latest_frame=117 "
                    "worst_error=3.25 ragdoll_phase_changes=0 latest_ragdoll_phase=-1 "
                    "replicated_values=236 variable_corrections=2 rpc_datagrams_sent=4 "
                    "replicated_entity_spawns=2 replicated_entity_transforms=48 "
                    "replicated_entity_despawns=2 replicated_entity_authoritative_despawns=1 "
                    "replicated_entity_relevancy_despawns=1 "
                    "replicated_state_hash=123456\n",
                    "",
                )
            return (
                "TC_ROOT_MOTION_SERVER_OK packets=120 latest_ragdoll_phase=-1 "
                "replicated_variables=2 rpc_requests=4 rpc_accepted=1 "
                "rpc_duplicate_rejected=1 rpc_unauthorized_rejected=1 rpc_unowned_rejected=1 "
                "rpc_invalid_rejected=0 "
                "replicated_state_hash=123456\n",
                "",
            )

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

    monkeypatch.setattr(gate.subprocess, "Popen", Process)
    monkeypatch.setattr(gate.time, "sleep", lambda _seconds: None)
    receipt = gate.qualify_packaged_root_motion_transport(
        package, frames=120, replicated_variables=("Player.health", "Match.score"),
    )

    assert receipt["status"] == "passed"
    assert receipt["checks"]["named_state_replicated"] is True
    assert receipt["checks"]["client_state_divergence_corrected"] is True
    assert receipt["checks"]["allow_listed_client_rpcs_applied_once"] is True
    assert receipt["checks"]["duplicate_rpcs_rejected"] is True
    assert receipt["checks"]["unauthorized_rpcs_rejected"] is True
    assert receipt["checks"]["unowned_entity_rpcs_rejected"] is True
    assert receipt["checks"]["authoritative_state_converged"] is True
    assert receipt["checks"]["replicated_entities_spawned"] is True
    assert receipt["checks"]["replicated_entity_transforms_applied"] is True
    assert receipt["checks"]["replicated_entities_destroyed"] is True
    assert receipt["checks"]["relevancy_exit_culled_entities"] is True
    assert receipt["checks"]["relevancy_reentry_respawned_entities"] is True
    assert receipt["checks"]["authoritative_destroy_distinguished_from_relevancy"] is True
    assert receipt["replicated_variables"] == ["Player.health", "Match.score"]
    assert receipt["replicated_values"] == 236
    assert receipt["variable_corrections"] == 2
    assert receipt["rpc_accepted"] == 1
    assert receipt["rpc_duplicate_rejected"] == 1
    assert receipt["rpc_unauthorized_rejected"] == 1
    assert receipt["rpc_unowned_rejected"] == 1
    assert receipt["server_replicated_state_hash"] == receipt["client_replicated_state_hash"]
    assert receipt["replicated_entity_spawns"] == 2
    assert receipt["replicated_entity_despawns"] == 2
    assert receipt["replicated_entity_relevancy_despawns"] == 1
    for command in launches:
        assert command.count("--replicate-variable") == 2
        assert command.count("--allow-client-variable-add") == 1
        assert command.count("--client-owned-entity") == 1
        assert command.count("--replicate-entity") == 1
        assert "--scripted-replicated-entity-lifecycle" in command
        assert "--replication-relevancy-radius" in command


def test_network_impairment_simulator_is_bounded_and_seed_replayable():
    profile = NetworkImpairmentProfile(
        latency_ms=40.0, jitter_ms=10.0, packet_loss=0.25,
        duplicate_probability=0.2, reorder_probability=0.3,
        reorder_delay_ms=35.0, retry_ms=20.0, maximum_attempts=6,
        maximum_queued_packets=128,
    )

    def run():
        network = DeterministicNetworkSimulator(profile, seed=77)
        for frame in range(20):
            network.send({"frame": frame}, now_ms=float(frame * 5), reliable=True)
        delivered = []
        for now_ms in range(0, 1001, 5):
            delivered.extend((packet.sequence, packet.attempt, packet.duplicate)
                             for packet in network.advance(float(now_ms)))
        return delivered, network.metrics()

    first = run()
    second = run()
    assert first == second
    assert first[1]["dropped_transmissions"] > 0
    assert first[1]["retries"] > 0
    assert first[1]["pending_packets"] == 0
    assert first[1]["queue_overflows"] == 0


def test_packaged_multi_client_transport_scopes_ownership_and_replay(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration import animation_physics_gate_closure_service as gate

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "Content" / "main.tcruntime").write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    launches = []

    class Process:
        next_pid = 200

        def __init__(self, command, **_kwargs):
            self.command = command; self.pid = Process.next_pid; Process.next_pid += 1
            self.returncode = 0; launches.append(command)

        def communicate(self, timeout):
            assert timeout == 90
            if "--root-motion-client-port" in self.command:
                return (
                    "TC_ROOT_MOTION_CLIENT_OK packets=118 corrections=2 latest_frame=117 "
                    "worst_error=3.0 authenticated=1 replicated_state_hash=9988\n", "",
                )
            return (
                "TC_ROOT_MOTION_SERVER_OK packets=240 rpc_requests=8 rpc_accepted=2 "
                "rpc_duplicate_rejected=2 rpc_unauthorized_rejected=2 "
                "rpc_unowned_rejected=2 authenticated=1 replicated_state_hash=9988\n", "",
            )

        def poll(self): return self.returncode
        def kill(self): self.returncode = -9

    monkeypatch.setattr(gate.subprocess, "Popen", Process)
    monkeypatch.setattr(gate.time, "sleep", lambda _seconds: None)
    receipt = gate.qualify_packaged_multi_client_transport(
        package, frames=120, client_owned_entities=("PlayerOne", "PlayerTwo"),
    )

    assert receipt["status"] == "passed"
    assert all(receipt["checks"].values())
    assert [row["owner"] for row in receipt["clients"]] == ["PlayerOne", "PlayerTwo"]
    assert launches[-1].count("--root-motion-server-client") == 2
    assert receipt["rpc_accepted"] == 2
    assert receipt["rpc_duplicate_rejected"] == 2


def test_packaged_multi_client_transport_emits_explicit_remote_endpoints(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration import animation_physics_gate_closure_service as gate

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "Content" / "main.tcruntime").write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    launches = []

    class Process:
        next_pid = 300

        def __init__(self, command, **_kwargs):
            self.command = command; self.pid = Process.next_pid; Process.next_pid += 1
            self.returncode = 0; launches.append(command)

        def communicate(self, timeout):
            assert timeout == 90
            if "--root-motion-client-port" in self.command:
                return (
                    "TC_ROOT_MOTION_CLIENT_OK packets=118 corrections=2 latest_frame=117 "
                    "worst_error=3.0 authenticated=1 replicated_state_hash=9988\n", "",
                )
            return (
                "TC_ROOT_MOTION_SERVER_OK packets=240 rpc_requests=8 rpc_accepted=2 "
                "rpc_duplicate_rejected=2 rpc_unauthorized_rejected=2 "
                "rpc_unowned_rejected=2 authenticated=1 replicated_state_hash=9988\n", "",
            )

        def poll(self): return self.returncode
        def kill(self): self.returncode = -9

    monkeypatch.setattr(gate.subprocess, "Popen", Process)
    monkeypatch.setattr(gate.time, "sleep", lambda _seconds: None)
    token_file = tmp_path / "network-session.token"
    token_file.write_text("synthetic-network-session-token-32", encoding="utf-8")
    receipt = gate.qualify_packaged_multi_client_transport(
        package, frames=120,
        client_owned_entities=("PlayerOne", "PlayerTwo"),
        endpoint_addresses=("10.20.30.41", "10.20.30.42"),
        client_bind_addresses=("0.0.0.0", "0.0.0.0"),
        network_session_token_file=token_file,
        output_directory=tmp_path / "receipt",
    )

    assert receipt["status"] == "passed"
    assert receipt["transport"] == "UDP/IPv4 explicit endpoints"
    assert receipt["endpoint_addresses"] == ["10.20.30.41", "10.20.30.42"]
    assert receipt["authentication"] == "hmac-sha256"
    for command in launches[:-1]:
        assert command[command.index("--root-motion-bind-address") + 1] == "0.0.0.0"
    server = launches[-1]
    assert server.count("--root-motion-server-client-endpoint") == 2
    assert "10.20.30.41" in server and "10.20.30.42" in server
    assert (tmp_path / "receipt" / "packaged_multi_client_transport_qualification.json").is_file()


def test_packaged_multi_client_transport_rejects_incomplete_endpoint_lists(tmp_path):
    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_multi_client_transport,
    )

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "Content" / "main.tcruntime").write_text("TC_RUNTIME\t1\n", encoding="utf-8")

    import pytest
    with pytest.raises(ValueError, match="one non-empty IPv4 address per client"):
        qualify_packaged_multi_client_transport(
            package,
            client_owned_entities=("PlayerOne", "PlayerTwo"),
            endpoint_addresses=("10.20.30.41",),
        )


def test_packaged_network_scale_requires_auth_and_sustained_eight_client_soak(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration import animation_physics_gate_closure_service as gate

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    entity_names = ("Player", "PhysicsCube", "Ground", "Ramp", "KillVolume", "RuntimeCamera", "Sun", "ArenaEnemy")
    (package / "Content" / "main.tcruntime").write_text(
        "TC_RUNTIME\t1\n" + "".join(f"ENTITY\t{name}\n" for name in entity_names), encoding="utf-8",
    )
    token_file = tmp_path / "network-session.token"
    token_file.write_text("synthetic-network-session-token-32", encoding="utf-8")
    launches = []

    class Process:
        next_pid = 400

        def __init__(self, command, **_kwargs):
            self.command = command; self.pid = Process.next_pid; Process.next_pid += 1
            self.returncode = 0; launches.append(command)

        def communicate(self, timeout):
            assert timeout == 90
            if "--root-motion-client-port" in self.command:
                return (
                    "TC_ROOT_MOTION_CLIENT_OK packets=120 corrections=2 latest_frame=119 "
                    "authenticated=1 auth_rejected=0 replicated_state_hash=7788\n"
                    "TC_SOAK_COMPLETE seconds=10.01 requested_seconds=10 frames=121\n"
                    "TC_PLAYER_OK frames=121 entities=12 events=0\n", "",
                )
            return (
                "TC_ROOT_MOTION_SERVER_OK packets=121 rpc_requests=40 rpc_accepted=8 "
                "rpc_duplicate_rejected=8 rpc_unauthorized_rejected=8 "
                "rpc_unowned_rejected=8 authenticated=1 auth_rejected=0 "
                "replicated_state_hash=7788\n"
                "TC_SOAK_COMPLETE seconds=10.01 requested_seconds=10 frames=121\n"
                "TC_PLAYER_OK frames=121 entities=12 events=0\n", "",
            )

        def poll(self): return self.returncode
        def kill(self): self.returncode = -9

    ticks = iter((100.0, 110.01))
    monkeypatch.setattr(gate.subprocess, "Popen", Process)
    monkeypatch.setattr(gate.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(gate.time, "monotonic", lambda: next(ticks))
    receipt = gate.qualify_packaged_network_scale(
        package,
        network_session_token_file=token_file,
        soak_seconds=10.0,
        output_directory=tmp_path / "scale",
    )

    assert receipt["status"] == "passed"
    assert receipt["scope"] == "local_multi_process_scale_readiness"
    assert receipt["production_parity_claimed"] is False
    assert len(receipt["detail"]["clients"]) == 8
    assert receipt["client_owned_entities"] == list(entity_names)
    assert all("--soak-seconds" in command and "--frames" not in command for command in launches)
    assert (tmp_path / "scale" / "packaged_network_scale_readiness.json").is_file()


def test_packaged_client_reconnect_accepts_new_epoch_without_weakening_replay_checks(tmp_path, monkeypatch):
    from tech_connector.game_engine.integration import animation_physics_gate_closure_service as gate

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "Content" / "main.tcruntime").write_text("TC_RUNTIME\t1\n", encoding="utf-8")
    token_file = tmp_path / "network-session.token"
    token_file.write_text("synthetic-network-session-token-32", encoding="utf-8")
    launches = []

    class Process:
        next_pid = 500

        def __init__(self, command, **_kwargs):
            self.command = command; self.pid = Process.next_pid; Process.next_pid += 1
            self.returncode = 0; launches.append(command)

        def communicate(self, timeout):
            assert timeout >= 62
            if "--root-motion-server-client-endpoint" in self.command:
                return (
                    "TC_ROOT_MOTION_SERVER_OK packets=4500 rpc_requests=8 rpc_accepted=2 "
                    "rpc_duplicate_rejected=2 rpc_unauthorized_rejected=2 rpc_unowned_rejected=2 "
                    "rpc_invalid_rejected=0 rpc_reconnects_accepted=1 authenticated=1 auth_rejected=0 "
                    "replicated_state_hash=222\nTC_SOAK_COMPLETE seconds=24 frames=4500\n", "",
                )
            state_hash = 111 if self.pid == 501 else 222
            return (
                "TC_ROOT_MOTION_CLIENT_OK packets=1000 corrections=2 latest_frame=3000 "
                "authenticated=1 auth_rejected=0 replicated_state_hash=" + str(state_hash) +
                "\nTC_SOAK_COMPLETE seconds=10 frames=1000\n", "",
            )

        def poll(self): return self.returncode
        def kill(self): self.returncode = -9

    ticks = iter((100.0, 125.0))
    monkeypatch.setattr(gate.subprocess, "Popen", Process)
    monkeypatch.setattr(gate.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(gate.time, "monotonic", lambda: next(ticks))
    receipt = gate.qualify_packaged_client_reconnect(
        package,
        network_session_token_file=token_file,
        output_directory=tmp_path / "reconnect",
    )

    assert receipt["status"] == "passed"
    assert receipt["rpc_reconnects_accepted"] == 1
    assert receipt["rpc_duplicate_rejected"] == 2
    assert launches[1][-2:] == ["--soak-seconds", "10.0"]
    assert launches[2][-2:] == ["--soak-seconds", "10.0"]
    assert (tmp_path / "reconnect" / "packaged_client_reconnect_qualification.json").is_file()


def test_udp_impairment_proxy_forwards_opaque_authenticated_payloads_both_directions():
    import socket

    from tech_connector.game_engine.runtime.tc_udp_impairment_proxy import UdpImpairmentProxy

    profile = NetworkImpairmentProfile(
        latency_ms=0.0, jitter_ms=0.0, packet_loss=0.0,
        duplicate_probability=0.0, reorder_probability=0.0,
        reorder_delay_ms=0.0,
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client, socket.socket(
        socket.AF_INET, socket.SOCK_DGRAM,
    ) as server:
        client.bind(("127.0.0.1", 0)); client.settimeout(2.0)
        server.bind(("127.0.0.1", 0)); server.settimeout(2.0)
        proxy = UdpImpairmentProxy(client.getsockname(), profile=profile, seed=7).start()
        try:
            server.sendto(b"TCAUTH1 opaque-authority", proxy.listen_endpoint)
            assert client.recvfrom(1024)[0] == b"TCAUTH1 opaque-authority"
            client.sendto(b"TCAUTH1 opaque-rpc", proxy.listen_endpoint)
            assert server.recvfrom(1024)[0] == b"TCAUTH1 opaque-rpc"
        finally:
            proxy.stop()
    metrics = proxy.metrics()
    assert metrics["forwarded_downstream"] == 1
    assert metrics["forwarded_upstream"] == 1
    assert metrics["queue_overflows"] == 0


def test_packaged_session_travel_rejects_ambiguous_destination_identity(tmp_path):
    import pytest

    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_session_travel,
    )

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    scene = "TCRUNTIME\t1\nSCENEID\t0123456789abcdef01234567\n"
    (package / "Content" / "main.tcruntime").write_text(scene, encoding="utf-8")
    (package / "Content" / "travel.tcruntime").write_text(scene, encoding="utf-8")
    token = tmp_path / "session.token"
    token.write_text("synthetic-network-session-token-32", encoding="utf-8")

    with pytest.raises(ValueError, match="distinct explicit SCENEID"):
        qualify_packaged_session_travel(
            package,
            travel_scene="Content/travel.tcruntime",
            network_session_token_file=token,
        )


def test_packaged_session_travel_preflights_destination_assets(tmp_path):
    import pytest

    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_session_travel,
    )

    package = tmp_path / "package"
    (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"player")
    (package / "Content" / "main.tcruntime").write_text(
        "TCRUNTIME\t1\nSCENEID\t0123456789abcdef01234567\n", encoding="utf-8"
    )
    (package / "Content" / "travel.tcruntime").write_text(
        "TCRUNTIME\t1\n"
        "SCENEID\tfedcba9876543210fedcba98\n"
        "ASSET\tmissing_mesh\tmesh\tAssets/missing.f32\t"
        + "0" * 64
        + "\n",
        encoding="utf-8",
    )
    token = tmp_path / "session.token"
    token.write_text("synthetic-network-session-token-32", encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="Packaged asset is missing"):
        qualify_packaged_session_travel(
            package,
            travel_scene="Content/travel.tcruntime",
            network_session_token_file=token,
        )


def test_networked_runtime_qualifies_prediction_under_adverse_conditions():
    receipt = qualify_networked_runtime(frames=180)
    assert receipt["qualified"] is True
    assert receipt["blockers"] == []
    assert all(receipt["checks"].values())
    assert receipt["trial"]["network"]["dropped_transmissions"] > 0
    assert receipt["trial"]["corrections"] > 0
    assert receipt["trial"]["final_position_error"] <= 1.0e-9
    assert receipt["fighting_rollback"]["converged"] is True
    assert receipt["fighting_rollback"]["corrections"] > 0
    assert receipt["checks"]["fighting_independent_player_inputs"] is True
    assert receipt["checks"]["fighting_rollback_deterministic"] is True
    assert receipt["checks"]["combat_authoritative_replication"] is True
    assert receipt["combat_replication"]["client_health"] == receipt["combat_replication"]["authoritative_health"]


def test_combat_receipts_replicate_authoritatively_once_with_bounded_presentation(tmp_path):
    receipt = qualify_combat_replication_runtime(output_dir=tmp_path)
    assert receipt["qualified"] is True
    assert all(receipt["checks"].values())
    assert receipt["accepted_receipts"] >= 1
    assert receipt["rejected_receipts"] >= 1
    assert receipt["presentation_event_count"] >= receipt["accepted_receipts"]
    assert receipt["network"]["pending_packets"] == 0
    assert receipt["network"]["queue_overflows"] == 0
    assert (tmp_path / "combat_replication_qualification.json").is_file()


def test_combat_replication_qualification_is_public_editor_and_prompt_accessible(tmp_path):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_from_text,
    )

    direct = api.qualify_combat_replication_runtime(tmp_path / "direct")
    assert direct["qualified"] is True
    editor = TCEditorAPI(tmp_path / "project")
    exposed = editor.qualify_combat_replication_runtime()
    assert exposed["qualified"] is True
    assert "qualify_combat_replication_runtime" in editor.capability_contract()["launch_operations"]
    assert native_editor_operation_from_text(
        "Qualify authoritative combat replication under packet loss"
    ) == "native.qualify_combat_replication_runtime"


def test_fighting_rollback_replays_late_second_player_input_to_exact_state():
    from tech_connector.game_engine.runtime.tc_fighting_rollback_service import (
        FighterInput,
        FightingRollbackSession,
        fighting_frame_hash,
    )

    authoritative = FightingRollbackSession(history_frames=64)
    predicted = FightingRollbackSession(history_frames=64)
    second_inputs = {}
    for frame in range(1, 31):
        first = FighterInput(move=1 if frame < 10 else 0, attack=frame in {12, 20})
        second = FighterInput(move=-1 if frame < 10 else 0, guard=frame in {12, 13})
        second_inputs[frame] = second
        authoritative.advance(first, second)
        predicted.advance(first, FighterInput())

    for frame, controls in second_inputs.items():
        predicted.correct_input(frame, 2, controls)

    assert predicted.corrections > 0
    assert predicted.replayed_frames > predicted.corrections
    assert fighting_frame_hash(predicted.state) == fighting_frame_hash(authoritative.state)


def test_multiplayer_session_preserves_identity_ownership_and_rejects_ticket_replay(tmp_path):
    from tech_connector.game_engine.integration.network_runtime_qualification_service import (
        qualify_multiplayer_session_continuity,
    )

    receipt = qualify_multiplayer_session_continuity(output_dir=tmp_path)

    assert receipt["qualified"] is True
    assert all(receipt["checks"].values())
    assert receipt["migration"]["host_player_id"] == "player-2"
    assert receipt["travel"]["ownership"]["FighterOne"] == "player-1"
    assert receipt["snapshot"]["host_migrations"] == 1
    assert (tmp_path / "multiplayer_session_continuity_qualification.json").is_file()


def test_network_qualification_is_exposed_and_writes_a_receipt(tmp_path):
    from tech_connector import api
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    direct = api.qualify_networked_runtime(tmp_path / "direct", frames=90)
    assert direct["qualified"] is True
    assert (tmp_path / "direct" / "network_runtime_qualification.json").is_file()

    editor = TCEditorAPI(tmp_path / "project")
    exposed = editor.qualify_networked_runtime(frames=90)
    assert exposed["qualified"] is True
    assert exposed["report"].endswith("network_runtime_qualification.json")

    rollback = api.qualify_fighting_rollback_runtime(tmp_path / "rollback", frames=120)
    assert rollback["qualified"] is True
    assert rollback["report"].endswith("fighting_rollback_qualification.json")
    editor_rollback = editor.qualify_fighting_rollback_runtime(frames=120)
    assert editor_rollback["qualified"] is True
    continuity = api.qualify_multiplayer_session_continuity(tmp_path / "continuity")
    assert continuity["qualified"] is True
    assert continuity["report"].endswith("multiplayer_session_continuity_qualification.json")
    assert editor.qualify_multiplayer_session_continuity()["qualified"] is True


def test_network_qualification_is_available_from_natural_editor_prompts():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    catalog = native_editor_operation_catalog()
    operation = catalog["native.qualify_networked_runtime"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "Qualify the networked runtime under packet loss and latency"
    ) == "native.qualify_networked_runtime"
    rollback = catalog["native.qualify_fighting_rollback_runtime"]
    assert rollback.mutates_project is False
    assert native_editor_operation_from_text(
        "Test fighting rollback netcode with late inputs"
    ) == "native.qualify_fighting_rollback_runtime"
    continuity = catalog["native.qualify_multiplayer_session_continuity"]
    assert continuity.mutates_project is False
    assert native_editor_operation_from_text(
        "Qualify host migration and lobby continuity"
    ) == "native.qualify_multiplayer_session_continuity"
    multi_client = catalog["native.qualify_packaged_multi_client_transport"]
    assert multi_client.mutates_project is False
    assert native_editor_operation_from_text(
        "Qualify simultaneous packaged clients with connection scoped ownership"
    ) == "native.qualify_packaged_multi_client_transport"
    assert native_editor_operation_from_text(
        "Test packaged multiplayer clients on remote machines"
    ) == "native.create_distributed_network_plan"
    assert native_editor_operation_from_text(
        "Qualify cross-machine multiplayer with clients at 10.20.30.41 and 10.20.30.42"
    ) == "native.create_distributed_network_plan"
    host_receipt = catalog["native.create_distributed_network_host_receipt"]
    assert host_receipt.mutates_project is False
    assert {"player_executable", "scene_path", "platform_name", "host_kind"}.issubset(
        host_receipt.optional
    )
    assert native_editor_operation_from_text(
        "Capture this machine's host receipt for the distributed multiplayer run"
    ) == "native.create_distributed_network_host_receipt"
    assert native_editor_operation_from_text(
        "Sign the host log and create a distributed network machine receipt"
    ) == "native.create_distributed_network_host_receipt"
    host_execution = catalog["native.execute_distributed_network_host_plan"]
    assert host_execution.mutates_project is False
    assert native_editor_operation_from_text(
        "Run this host's distributed multiplayer plan entry"
    ) == "native.execute_distributed_network_host_plan"
    assert native_editor_operation_from_text(
        "Launch the distributed network plan on this machine"
    ) == "native.execute_distributed_network_host_plan"
    assert native_editor_operation_from_text(
        "Verify the cross-machine multiplayer receipt evidence and validate logs"
    ) == "native.qualify_distributed_network_receipts"
    assert native_editor_operation_from_text(
        "Run the multi-client network transport qualification"
    ) == "native.qualify_packaged_multi_client_transport"
    assert native_editor_operation_from_text(
        "Run the authenticated multiplayer scale soak with eight clients"
    ) == "native.qualify_packaged_network_scale"
    assert native_editor_operation_from_text(
        "Qualify client disconnect and reconnect during multiplayer"
    ) == "native.qualify_packaged_client_reconnect"
    assert native_editor_operation_from_text(
        "Qualify the packaged network under packet loss, latency, jitter, duplication, and reordering"
    ) == "native.qualify_packaged_impaired_transport"
    assert native_editor_operation_from_text(
        "Qualify authoritative server travel between levels during multiplayer"
    ) == "native.qualify_packaged_session_travel"
