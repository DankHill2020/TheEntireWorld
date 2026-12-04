import json
from pathlib import Path

import pytest

from tech_connector.game_engine.integration import distributed_network_qualification_service as service
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def _package(root: Path):
    package = root / "package"; (package / "Content").mkdir(parents=True)
    (package / "TCPlayer.exe").write_bytes(b"current-player")
    (package / "Content" / "main.tcruntime").write_text(
        "TCRUNTIME\t1\n" + "".join(f"ENTITY\tPlayer{index}\n" for index in range(1, 9)), encoding="utf-8",
    )
    token = root / "network-session.token"; token.write_bytes(b"qualified-distributed-network-token")
    return package, token


def _supplements(root: Path):
    rows = {
        "impaired.json": "tech_connector.packaged_impaired_transport.v1",
        "reconnect.json": "tech_connector.packaged_client_reconnect.v1",
        "travel.json": "tech_connector.packaged_session_travel.v1",
        "continuity.json": "tech_connector.multiplayer_session_continuity_qualification.v1",
    }
    result = []
    for name, schema in rows.items():
        path = root / name; path.write_text(json.dumps({"schema": schema, "status": "passed"}), encoding="utf-8"); result.append(path)
    return result


def test_distributed_plan_rejects_loopback_and_missing_entities(tmp_path):
    package, token = _package(tmp_path)
    with pytest.raises(ValueError, match="non-loopback"):
        service.create_distributed_network_plan(
            package, tmp_path / "out", network_session_token_file=token,
            server_host_id="server", server_address="127.0.0.1",
            clients=[{"host_id": "client", "address": "10.0.0.2", "owned_entity": "Player1"}] * 2,
        )
    with pytest.raises(ValueError, match="absent"):
        service.create_distributed_network_plan(
            package, tmp_path / "out", network_session_token_file=token,
            server_host_id="server", server_address="10.0.0.1",
            clients=[
                {"host_id": "client", "address": "10.0.0.2", "port": 41001, "owned_entity": "Player1"},
                {"host_id": "client", "address": "10.0.0.2", "port": 41002, "owned_entity": "Missing"},
            ],
        )


def test_signed_cross_machine_receipts_promote_runtime_and_scale_only_with_full_evidence(tmp_path, monkeypatch):
    package, token = _package(tmp_path)
    clients = [
        {"client_id": f"client_{index}", "host_id": "client-host", "address": "10.0.0.2",
         "port": 41000 + index, "owned_entity": f"Player{index}"}
        for index in range(1, 9)
    ]
    plan = service.create_distributed_network_plan(
        package, tmp_path / "plan", network_session_token_file=token,
        server_host_id="server-host", server_address="10.0.0.1", clients=clients, soak_seconds=60,
    )
    server_log = tmp_path / "server.log"
    server_log.write_text(
        "TC_ROOT_MOTION_SERVER_OK packets=1000 rpc_requests=40 rpc_accepted=8 "
        "rpc_duplicate_rejected=8 rpc_unauthorized_rejected=8 rpc_unowned_rejected=8 "
        "authenticated=1 auth_rejected=0 replicated_state_hash=9988\nTC_SOAK_COMPLETE seconds=60 frames=1000\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(service, "_machine_fingerprint", lambda: "a" * 64)
    receipt_paths = [tmp_path / "server.receipt.json"]
    service.create_distributed_network_host_receipt(
        plan["plan_path"], package, server_log, receipt_paths[0],
        network_session_token_file=token, host_id="server-host", role="server", exit_code=0,
    )
    monkeypatch.setattr(service, "_machine_fingerprint", lambda: "b" * 64)
    for index in range(1, 9):
        log = tmp_path / f"client_{index}.log"
        log.write_text(
            "TC_ROOT_MOTION_CLIENT_OK packets=900 corrections=3 latest_frame=999 "
            "authenticated=1 auth_rejected=0 replicated_state_hash=9988\nTC_SOAK_COMPLETE seconds=60 frames=1000\n",
            encoding="utf-8",
        )
        receipt = tmp_path / f"client_{index}.receipt.json"; receipt_paths.append(receipt)
        service.create_distributed_network_host_receipt(
            plan["plan_path"], package, log, receipt,
            network_session_token_file=token, host_id="client-host", role="client",
            client_id=f"client_{index}", exit_code=0,
        )
    impaired, reconnect, travel, continuity = _supplements(tmp_path)
    result = service.qualify_distributed_network_receipts(
        plan["plan_path"], receipt_paths, tmp_path / "qualified",
        network_session_token_file=token, impaired_transport_qualification=impaired,
        reconnect_qualification=reconnect, session_travel_qualification=travel,
        session_continuity_qualification=continuity,
    )
    assert result["status"] == "passed"
    assert result["machine_count"] == 2 and result["client_count"] == 8
    assert result["evidence"]["runtime.networking"]["status"] == "passed"
    assert result["evidence"]["production.network_scale"]["status"] == "passed"
    scorecard = build_unreal_parity_scorecard(
        tmp_path, receipts=list(result["evidence"].values()),
    )
    gates = {
        gate["gate_id"]: gate for dimension in scorecard["dimensions"]
        for gate in dimension["gates"]
    }
    assert gates["runtime.networking"]["status"] == "passed"
    assert gates["production.network_scale"]["status"] == "passed"
    assert all(
        Path(path).is_relative_to(tmp_path)
        for receipt in result["evidence"].values() for path in receipt["artifacts"]
    )
    captured_receipts = list((tmp_path / "qualified" / "inputs" / "hosts").rglob("*.receipt.json"))
    assert len(captured_receipts) == 9
    for captured_receipt in captured_receipts:
        row = json.loads(captured_receipt.read_text(encoding="utf-8"))
        captured_log = captured_receipt.parent / row["log_file"]
        assert captured_log.is_file()
        assert service._sha256(captured_log) == row["log_sha256"]


def test_tampered_host_receipt_fails_closed(tmp_path, monkeypatch):
    package, token = _package(tmp_path)
    plan = service.create_distributed_network_plan(
        package, tmp_path / "plan", network_session_token_file=token,
        server_host_id="server", server_address="10.0.0.1", clients=[
            {"client_id": "one", "host_id": "client", "address": "10.0.0.2", "port": 41001, "owned_entity": "Player1"},
            {"client_id": "two", "host_id": "client", "address": "10.0.0.2", "port": 41002, "owned_entity": "Player2"},
        ],
    )
    log = tmp_path / "server.log"; log.write_text("authenticated=1\n", encoding="utf-8")
    receipt = tmp_path / "server.receipt.json"
    service.create_distributed_network_host_receipt(
        plan["plan_path"], package, log, receipt, network_session_token_file=token,
        host_id="server", role="server", exit_code=0,
    )
    row = json.loads(receipt.read_text(encoding="utf-8")); row["exit_code"] = 99
    receipt.write_text(json.dumps(row), encoding="utf-8")
    impaired, reconnect, travel, continuity = _supplements(tmp_path)
    result = service.qualify_distributed_network_receipts(
        plan["plan_path"], [receipt], tmp_path / "qualified",
        network_session_token_file=token, impaired_transport_qualification=impaired,
        reconnect_qualification=reconnect, session_travel_qualification=travel,
        session_continuity_qualification=continuity,
    )
    assert result["runtime_checks"]["signed_receipts"] is False
    assert result["evidence"]["runtime.networking"]["status"] == "failed"
