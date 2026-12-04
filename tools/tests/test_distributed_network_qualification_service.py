from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from tech_connector.game_engine.integration.distributed_network_qualification_service import (
    create_distributed_network_host_receipt,
    create_distributed_network_plan,
    execute_distributed_network_host_plan,
    qualify_distributed_network_receipts,
)


def _write(path: Path, value: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, bytes):
        path.write_bytes(value)
    else:
        path.write_text(value, encoding="utf-8")
    return path


def _supplement(path: Path, schema: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": schema, "status": "passed"}), encoding="utf-8")
    return path


def _fixture(tmp_path: Path) -> dict[str, Path | dict]:
    package = tmp_path / "package"
    _write(package / "TCPlayer.exe", b"windows-player")
    scene = _write(
        package / "Content" / "main.tcruntime",
        "TCRUNTIME\t1\nENTITY\tPlayer\nENTITY\tPhysicsCube\n",
    )
    token = _write(tmp_path / "network-session.token", "0123456789abcdef0123456789abcdef")
    plan = create_distributed_network_plan(
        package, tmp_path / "plan", network_session_token_file=token,
        server_host_id="server-host", server_address="10.0.0.1",
        clients=(
            {"client_id": "android-client", "host_id": "android-host",
             "address": "10.0.0.2", "port": 41001, "owned_entity": "Player",
             "platform": "android", "host_kind": "physical"},
            {"client_id": "linux-client", "host_id": "linux-host",
             "address": "10.0.0.3", "port": 41002, "owned_entity": "PhysicsCube",
             "platform": "linux", "host_kind": "physical"},
        ),
        soak_seconds=60,
    )
    return {"package": package, "scene": scene, "token": token, "plan": plan}


def test_plan_emits_platform_specific_client_commands(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    clients = fixture["plan"]["clients"]

    assert clients[0]["platform"] == "android"
    assert clients[0]["command"][0] == "./TCPlayer"
    assert clients[1]["platform"] == "linux"
    assert fixture["plan"]["server"]["host_kind"] == "physical"


def test_host_runner_uses_local_package_binary_and_captures_signed_receipt(
    tmp_path: Path,
) -> None:
    fixture = _fixture(tmp_path)
    fixture["plan"] = create_distributed_network_plan(
        fixture["package"], tmp_path / "runner-plan",
        network_session_token_file=fixture["token"], server_host_id="server-host",
        server_address="10.0.0.1", server_player_command="do-not-execute.exe",
        clients=(
            {"client_id": "one", "host_id": "client-one", "address": "10.0.0.2",
             "port": 41001, "owned_entity": "Player"},
            {"client_id": "two", "host_id": "client-two", "address": "10.0.0.3",
             "port": 41002, "owned_entity": "PhysicsCube"},
        ),
    )
    completed = subprocess.CompletedProcess(
        args=[], returncode=0,
        stdout="TC_ROOT_MOTION_SERVER_OK authenticated=1 auth_rejected=0\n",
        stderr="",
    )
    run_probe = (
        "tech_connector.game_engine.integration.distributed_network_qualification_service."
        "subprocess.run"
    )
    with patch(run_probe, return_value=completed) as invoked:
        result = execute_distributed_network_host_plan(
            fixture["plan"]["plan_path"], fixture["package"], tmp_path / "host-run",
            network_session_token_file=fixture["token"], host_id="server-host", role="server",
        )

    command = invoked.call_args.args[0]
    assert Path(command[0]).resolve() == Path(fixture["package"] / "TCPlayer.exe").resolve()
    assert "do-not-execute.exe" not in command
    assert result["status"] == "passed"
    assert Path(result["stdout_path"]).read_text(encoding="utf-8").startswith("TC_ROOT_MOTION_SERVER_OK")
    assert Path(result["receipt_path"]).is_file()
    assert result["receipt"]["exit_code"] == 0


def test_heterogeneous_physical_receipts_pass_runtime_gate(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    package = fixture["package"]
    plan = fixture["plan"]
    plan_path = Path(plan["plan_path"])
    token = fixture["token"]
    scene = fixture["scene"]
    logs = tmp_path / "logs"
    server_log = _write(
        logs / "server.log",
        "TC_ROOT_MOTION_SERVER_OK packets=300 rpc_requests=8 rpc_accepted=2 "
        "rpc_duplicate_rejected=2 rpc_unauthorized_rejected=2 rpc_unowned_rejected=2 "
        "authenticated=1 auth_rejected=0 replicated_state_hash=4242\n"
        "TC_SOAK_COMPLETE seconds=60 frames=300\n",
    )
    client_text = (
        "TC_ROOT_MOTION_CLIENT_OK packets=280 corrections=40 latest_frame=299 "
        "authenticated=1 auth_rejected=0 replicated_state_hash=4242\n"
        "TC_SOAK_COMPLETE seconds=60 frames=300\n"
    )
    android_log = _write(logs / "android.log", client_text)
    linux_log = _write(logs / "linux.log", client_text)
    android_player = _write(tmp_path / "android" / "TCPlayer", b"android-player")
    linux_player = _write(tmp_path / "linux" / "TCPlayer", b"linux-player")
    receipts = tmp_path / "receipts"
    fingerprint_probe = (
        "tech_connector.game_engine.integration.distributed_network_qualification_service."
        "_machine_fingerprint"
    )
    platform_probe = (
        "tech_connector.game_engine.integration.distributed_network_qualification_service."
        "_local_platform_name"
    )
    with patch(fingerprint_probe, return_value="1" * 64), patch(
        platform_probe, return_value="windows",
    ):
        server = create_distributed_network_host_receipt(
            plan_path, package, server_log, receipts / "server.json",
            network_session_token_file=token, host_id="server-host", role="server", exit_code=0,
            platform_name="windows", host_kind="physical",
        )
    with patch(fingerprint_probe, return_value="2" * 64), patch(
        platform_probe, return_value="android",
    ):
        android = create_distributed_network_host_receipt(
            plan_path, package, android_log, receipts / "android.json",
            network_session_token_file=token, host_id="android-host", role="client",
            client_id="android-client", exit_code=0, player_executable=android_player,
            scene_path=scene, platform_name="android", host_kind="physical",
        )
    with patch(fingerprint_probe, return_value="3" * 64), patch(
        platform_probe, return_value="linux",
    ):
        linux = create_distributed_network_host_receipt(
            plan_path, package, linux_log, receipts / "linux.json",
            network_session_token_file=token, host_id="linux-host", role="client",
            client_id="linux-client", exit_code=0, player_executable=linux_player,
            scene_path=scene, platform_name="linux", host_kind="physical",
        )
    supplements = tmp_path / "supplements"
    impaired = _supplement(
        supplements / "impaired.json", "tech_connector.packaged_impaired_transport.v1",
    )
    reconnect = _supplement(
        supplements / "reconnect.json", "tech_connector.packaged_client_reconnect.v1",
    )
    travel = _supplement(
        supplements / "travel.json", "tech_connector.packaged_session_travel.v1",
    )
    continuity = _supplement(
        supplements / "continuity.json",
        "tech_connector.multiplayer_session_continuity_qualification.v1",
    )

    result = qualify_distributed_network_receipts(
        plan_path, [server["receipt_path"], android["receipt_path"], linux["receipt_path"]],
        tmp_path / "result", network_session_token_file=token,
        impaired_transport_qualification=impaired, reconnect_qualification=reconnect,
        session_travel_qualification=travel,
        session_continuity_qualification=continuity,
    )

    assert result["status"] == "passed"
    assert result["runtime_checks"]["identical_scene_across_platforms"] is True
    assert result["runtime_checks"]["platform_binaries_identified"] is True
    assert result["runtime_checks"]["cross_machine_physical"] is True
    assert result["platforms"] == ["android", "linux", "windows"]
    assert result["evidence"]["runtime.networking"]["status"] == "passed"
    assert result["evidence"]["production.network_scale"]["status"] == "failed"


def test_tampered_plan_is_rejected(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    path = Path(fixture["plan"]["plan_path"])
    plan = json.loads(path.read_text(encoding="utf-8"))
    plan["soak_seconds"] = 1
    path.write_text(json.dumps(plan), encoding="utf-8")

    with pytest.raises(ValueError, match="plan is missing or invalid"):
        create_distributed_network_host_receipt(
            path, fixture["package"], _write(tmp_path / "server.log", "log"),
            tmp_path / "receipt.json", network_session_token_file=fixture["token"],
            host_id="server-host", role="server", exit_code=0,
        )


def test_plan_cannot_be_tampered_by_recomputing_its_public_id(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    path = Path(fixture["plan"]["plan_path"])
    plan = json.loads(path.read_text(encoding="utf-8"))
    plan["server"]["address"] = "10.0.0.99"
    core = {
        key: value for key, value in plan.items()
        if key not in {"plan_id", "plan_signature", "created_at", "plan_path"}
    }
    canonical = json.dumps(
        core, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ).encode("utf-8")
    plan["plan_id"] = hashlib.sha256(canonical).hexdigest()
    # An attacker can recompute the public ID, but cannot produce this HMAC
    # without the session token. Preserve the old signature to prove that the
    # collector checks both values.
    path.write_text(json.dumps(plan), encoding="utf-8")

    with pytest.raises(ValueError, match="plan is missing or invalid"):
        create_distributed_network_host_receipt(
            path, fixture["package"], _write(tmp_path / "server.log", "log"),
            tmp_path / "receipt.json", network_session_token_file=fixture["token"],
            host_id="server-host", role="server", exit_code=0,
        )


def test_receipt_cannot_attest_a_different_collector_platform(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    platform_probe = (
        "tech_connector.game_engine.integration.distributed_network_qualification_service."
        "_local_platform_name"
    )
    with patch(platform_probe, return_value="windows"), pytest.raises(
        ValueError, match="must be generated on the platform",
    ):
        create_distributed_network_host_receipt(
            fixture["plan"]["plan_path"], fixture["package"],
            _write(tmp_path / "android.log", "log"), tmp_path / "android.json",
            network_session_token_file=fixture["token"], host_id="android-host",
            role="client", client_id="android-client", exit_code=0,
            player_executable=_write(tmp_path / "TCPlayer", b"android"),
            scene_path=fixture["scene"], platform_name="android", host_kind="physical",
        )
