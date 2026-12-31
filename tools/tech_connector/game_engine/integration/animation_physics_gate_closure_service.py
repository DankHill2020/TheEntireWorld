from __future__ import annotations

"""Receipt-backed closure for the deepest TC/Unreal animation/physics gates."""

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import socket
import subprocess
import time
from typing import Any

from tech_connector.game_engine.integration.third_person_acceptance_service import (
    check_ui_image_pixels,
    check_visual_landmarks,
)
from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import _unreal_check
from tech_connector.game_engine.runtime.tc_physics_stress_service import write_physics_stress_manifest
from tech_connector.game_engine.runtime.tc_player_build_service import (
    validate_packaged_assets,
    validate_windowed_player,
)
from tech_connector.game_engine.runtime.tc_network_impairment_service import NetworkImpairmentProfile
from tech_connector.game_engine.runtime.tc_udp_impairment_proxy import UdpImpairmentProxy


SCHEMA = "tech_connector.animation_physics_gate_closure.v1"
_LEGACY_NETWORK_SCALE_OWNERS = (
    "Player", "PhysicsCube", "Ground", "Ramp", "KillVolume", "RuntimeCamera", "Sun", "Stalker",
)


def _runtime_manifest_entity_names(scene: Path) -> tuple[str, ...]:
    """Read stable entity names without loading or mutating a packaged runtime."""
    try:
        lines = scene.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    names: list[str] = []
    for line in lines:
        if not line.startswith("ENTITY\t"):
            continue
        encoded = line.split("\t", 2)[1]
        name = encoded
        for escaped, plain in (("%0A", "\n"), ("%0D", "\r"), ("%09", "\t"), ("%25", "%")):
            name = name.replace(escaped, plain)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def qualify_packaged_root_motion_transport(
    package_directory: str | Path, *, frames: int = 240, pacing_ms: int = 5,
    scripted_ragdoll: bool = False,
    replicated_variables: tuple[str, ...] = ("Network.probe_value",),
    client_variable_adds: tuple[str, ...] | None = None,
    replicated_entities: tuple[str, ...] = ("Network.ReplicatedProbe",),
    relevancy_radius: float = 10.0,
    client_owned_entities: tuple[str, ...] = ("Player",),
) -> dict[str, Any]:
    """Run authoritative movement and named scalar state across packaged processes."""

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    if not executable.is_file() or not scene.is_file():
        raise FileNotFoundError("Packaged root motion requires TCPlayer.exe and Content/main.tcruntime.")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])
    common = [
        str(executable), "--headless", "--scene", str(scene), "--frames", str(max(120, int(frames))),
        "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
    ]
    for variable in replicated_variables:
        common.extend(("--replicate-variable", str(variable)))
    selected_client_adds = (
        tuple(replicated_variables[:1]) if client_variable_adds is None
        else tuple(client_variable_adds)
    )
    for variable in selected_client_adds:
        common.extend(("--allow-client-variable-add", str(variable)))
    for entity in client_owned_entities:
        common.extend(("--client-owned-entity", str(entity)))
    for entity in replicated_entities:
        common.extend(("--replicate-entity", str(entity)))
    if replicated_entities:
        common.append("--scripted-replicated-entity-lifecycle")
        common.extend(("--replication-relevancy-radius", str(max(0.0, float(relevancy_radius)))))
    if scripted_ragdoll:
        common.append("--scripted-ragdoll")
    client = subprocess.Popen(
        [*common, "--root-motion-client-port", str(port)], cwd=package,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    time.sleep(0.05)
    server = subprocess.Popen(
        [*common, "--root-motion-server-target-port", str(port)], cwd=package,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        server_stdout, server_stderr = server.communicate(timeout=60)
        client_stdout, client_stderr = client.communicate(timeout=60)
    finally:
        for process in (server, client):
            if process.poll() is None:
                process.kill()
    server_match = re.search(r"TC_ROOT_MOTION_SERVER_OK packets=(\d+)", server_stdout)
    client_match = re.search(
        r"TC_ROOT_MOTION_CLIENT_OK packets=(\d+) corrections=(\d+) latest_frame=(\d+) worst_error=([\d.eE+-]+)",
        client_stdout,
    )
    server_packets = int(server_match.group(1)) if server_match else 0
    client_packets = int(client_match.group(1)) if client_match else 0
    corrections = int(client_match.group(2)) if client_match else 0
    latest_frame = int(client_match.group(3)) if client_match else -1
    worst_error = float(client_match.group(4)) if client_match else math.inf
    ragdoll_match = re.search(
        r"ragdoll_phase_changes=(\d+) latest_ragdoll_phase=(-?\d+)", client_stdout,
    )
    ragdoll_changes = int(ragdoll_match.group(1)) if ragdoll_match else 0
    latest_ragdoll_phase = int(ragdoll_match.group(2)) if ragdoll_match else -1
    variable_match = re.search(
        r"replicated_values=(\d+) variable_corrections=(\d+)", client_stdout,
    )
    replicated_values = int(variable_match.group(1)) if variable_match else 0
    variable_corrections = int(variable_match.group(2)) if variable_match else 0
    rpc_server_match = re.search(
        r"rpc_requests=(\d+) rpc_accepted=(\d+) rpc_duplicate_rejected=(\d+) "
        r"rpc_unauthorized_rejected=(\d+) rpc_unowned_rejected=(\d+) "
        r"rpc_invalid_rejected=(\d+)", server_stdout,
    )
    (rpc_requests, rpc_accepted, rpc_duplicate_rejected, rpc_unauthorized_rejected,
     rpc_unowned_rejected, rpc_invalid_rejected) = (
        tuple(int(value) for value in rpc_server_match.groups())
        if rpc_server_match else (0, 0, 0, 0, 0, 0)
    )
    rpc_client_match = re.search(r"rpc_datagrams_sent=(\d+)", client_stdout)
    rpc_datagrams_sent = int(rpc_client_match.group(1)) if rpc_client_match else 0
    server_state_match = re.search(r"replicated_state_hash=(\d+)", server_stdout)
    client_state_match = re.search(r"replicated_state_hash=(\d+)", client_stdout)
    server_state_hash = int(server_state_match.group(1)) if server_state_match else 0
    client_state_hash = int(client_state_match.group(1)) if client_state_match else 0
    entity_match = re.search(
        r"replicated_entity_spawns=(\d+) replicated_entity_transforms=(\d+) "
        r"replicated_entity_despawns=(\d+)", client_stdout,
    )
    entity_spawns, entity_transforms, entity_despawns = (
        tuple(int(value) for value in entity_match.groups())
        if entity_match else (0, 0, 0)
    )
    relevancy_match = re.search(
        r"replicated_entity_authoritative_despawns=(\d+) "
        r"replicated_entity_relevancy_despawns=(\d+)", client_stdout,
    )
    entity_authoritative_despawns, entity_relevancy_despawns = (
        tuple(int(value) for value in relevancy_match.groups())
        if relevancy_match else (0, 0)
    )
    checks = {
        "separate_packaged_processes": server.pid != client.pid,
        "clean_exit": server.returncode == 0 and client.returncode == 0,
        "authoritative_packets_sent": server_packets >= max(120, int(frames)),
        "authoritative_packets_received": client_packets >= max(120, int(frames)) * 9 // 10,
        "prediction_error_corrected": corrections > 0 and worst_error >= 2.9,
        "replayed_near_latest_frame": latest_frame >= max(120, int(frames)) * 9 // 10,
        "named_state_replicated": (
            replicated_values >= max(120, int(frames)) * 9 // 10 * len(replicated_variables)
        ),
        "client_state_divergence_corrected": variable_corrections >= len(replicated_variables),
        "allow_listed_client_rpcs_applied_once": (
            rpc_accepted >= len(selected_client_adds)
            and rpc_datagrams_sent >= len(selected_client_adds) * 2 + 2
        ),
        "duplicate_rpcs_rejected": rpc_duplicate_rejected >= len(selected_client_adds),
        "unauthorized_rpcs_rejected": rpc_unauthorized_rejected >= 1,
        "unowned_entity_rpcs_rejected": rpc_unowned_rejected >= 1,
        "authoritative_state_converged": (
            server_state_hash != 0 and server_state_hash == client_state_hash
        ),
        "replicated_entities_spawned": entity_spawns >= len(replicated_entities),
        "replicated_entity_transforms_applied": (
            entity_transforms >= len(replicated_entities) * 10
        ),
        "replicated_entities_destroyed": entity_despawns >= len(replicated_entities),
        "relevancy_exit_culled_entities": (
            relevancy_radius <= 0.0 or
            entity_relevancy_despawns >= len(replicated_entities)
        ),
        "relevancy_reentry_respawned_entities": (
            relevancy_radius <= 0.0 or entity_spawns >= len(replicated_entities) * 2
        ),
        "authoritative_destroy_distinguished_from_relevancy": (
            entity_authoritative_despawns >= len(replicated_entities)
        ),
    }
    if scripted_ragdoll:
        checks.update({
            "ragdoll_phases_replicated": ragdoll_changes >= 4,
            "authoritative_recovery_completed": latest_ragdoll_phase == 0,
        })
    return {
        "status": "passed" if all(checks.values()) else "failed", "transport": "UDP/IPv4 localhost",
        "checks": checks, "server_packets": server_packets, "client_packets": client_packets,
        "corrections": corrections, "latest_frame": latest_frame, "worst_position_error": worst_error,
        "ragdoll_phase_changes": ragdoll_changes,
        "latest_ragdoll_phase": latest_ragdoll_phase,
        "replicated_variables": list(replicated_variables),
        "replicated_values": replicated_values,
        "variable_corrections": variable_corrections,
        "client_variable_adds": list(selected_client_adds),
        "client_owned_entities": list(client_owned_entities),
        "rpc_requests": rpc_requests,
        "rpc_accepted": rpc_accepted,
        "rpc_duplicate_rejected": rpc_duplicate_rejected,
        "rpc_unauthorized_rejected": rpc_unauthorized_rejected,
        "rpc_unowned_rejected": rpc_unowned_rejected,
        "rpc_invalid_rejected": rpc_invalid_rejected,
        "rpc_datagrams_sent": rpc_datagrams_sent,
        "server_replicated_state_hash": server_state_hash,
        "client_replicated_state_hash": client_state_hash,
        "replicated_entities": list(replicated_entities),
        "replicated_entity_spawns": entity_spawns,
        "replicated_entity_transforms": entity_transforms,
        "replicated_entity_despawns": entity_despawns,
        "replication_relevancy_radius": float(relevancy_radius),
        "replicated_entity_authoritative_despawns": entity_authoritative_despawns,
        "replicated_entity_relevancy_despawns": entity_relevancy_despawns,
        "server_exit": server.returncode, "client_exit": client.returncode,
        "server_stderr": server_stderr[-1000:], "client_stderr": client_stderr[-1000:],
    }


def qualify_packaged_ragdoll_transport(
    package_directory: str | Path, *, frames: int = 180, pacing_ms: int = 5,
) -> dict[str, Any]:
    """Run authoritative ragdoll phases through two packaged UDP player processes."""

    return qualify_packaged_root_motion_transport(
        package_directory, frames=max(150, int(frames)), pacing_ms=pacing_ms,
        scripted_ragdoll=True,
    )


def qualify_packaged_multi_client_transport(
    package_directory: str | Path, *, frames: int = 240, soak_seconds: float = 0.0,
    pacing_ms: int = 5,
    client_owned_entities: tuple[str, ...] = ("Player", "PhysicsCube"),
    replicated_variables: tuple[str, ...] = ("Network.probe_value",),
    endpoint_addresses: tuple[str, ...] = (),
    client_bind_addresses: tuple[str, ...] = (),
    network_session_token_file: str | Path | None = None,
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify simultaneous packaged clients with connection-scoped ownership.

    Explicit endpoint and bind addresses exercise the same command contract used
    across LAN machines.  Process launching remains local; a distributed lab can
    run the emitted client/server commands on their respective hosts.
    """

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    owners = tuple(str(value).strip() for value in client_owned_entities if str(value).strip())
    if not executable.is_file() or not scene.is_file():
        raise FileNotFoundError("Packaged multi-client transport requires TCPlayer.exe and Content/main.tcruntime.")
    if len(owners) < 2 or len(set(owners)) != len(owners) or len(owners) > 8:
        raise ValueError("Multi-client qualification requires two to eight distinct owned entities.")
    addresses = tuple(str(value).strip() for value in endpoint_addresses)
    bind_addresses = tuple(str(value).strip() for value in client_bind_addresses)
    if addresses and (len(addresses) != len(owners) or any(not value for value in addresses)):
        raise ValueError("Endpoint addresses must provide one non-empty IPv4 address per client.")
    if bind_addresses and (
        len(bind_addresses) != len(owners) or any(not value for value in bind_addresses)
    ):
        raise ValueError("Client bind addresses must provide one non-empty IPv4 address per client.")
    selected_addresses = addresses or tuple("127.0.0.1" for _ in owners)
    selected_bind_addresses = bind_addresses or tuple("127.0.0.1" for _ in owners)
    token_file = (
        Path(network_session_token_file).expanduser().resolve()
        if network_session_token_file is not None else None
    )
    non_loopback = any(value != "127.0.0.1" for value in (*selected_addresses, *selected_bind_addresses))
    if non_loopback and token_file is None:
        raise ValueError("Non-loopback multiplayer requires a network session token file.")
    if token_file is not None:
        if not token_file.is_file():
            raise FileNotFoundError(f"Network session token file does not exist: {token_file}")
        token_size = len(token_file.read_bytes().rstrip())
        if token_size < 16 or token_size > 256:
            raise ValueError("Network session tokens must contain 16 to 256 bytes.")
    reservations: list[socket.socket] = []
    try:
        for _ in owners:
            reservation = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            reservation.bind(("127.0.0.1", 0)); reservations.append(reservation)
        ports = tuple(int(item.getsockname()[1]) for item in reservations)
    finally:
        for reservation in reservations: reservation.close()
    frame_count = max(120, int(frames))
    duration = float(soak_seconds)
    if not math.isfinite(duration) or duration < 0.0:
        raise ValueError("Soak duration must be a finite non-negative number.")
    base = [str(executable), "--headless", "--scene", str(scene)]
    if duration > 0.0:
        base.extend(("--soak-seconds", str(duration)))
    else:
        base.extend(("--frames", str(frame_count)))
    base.extend(("--network-frame-pacing-ms", str(max(1, int(pacing_ms)))))
    if token_file is not None:
        base.extend(("--network-session-token-file", str(token_file)))
    for variable in replicated_variables:
        base.extend(("--replicate-variable", str(variable), "--allow-client-variable-add", str(variable)))
    clients: list[subprocess.Popen[str]] = []
    client_commands: list[list[str]] = []
    for port, owner, bind_address in zip(ports, owners, selected_bind_addresses):
        command = [
            *base, "--client-owned-entity", owner,
            "--root-motion-bind-address", bind_address,
            "--root-motion-client-port", str(port),
        ]
        client_commands.append(command)
        clients.append(subprocess.Popen(
            command,
            cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ))
    server_command = list(base)
    for address, port, owner in zip(selected_addresses, ports, owners):
        server_command.extend(("--client-owned-entity", owner))
        if addresses:
            server_command.extend(
                ("--root-motion-server-client-endpoint", address, str(port), owner)
            )
        else:
            server_command.extend(("--root-motion-server-client", str(port), owner))
    time.sleep(0.05)
    server = subprocess.Popen(
        server_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    outputs: list[tuple[str, str]] = []
    started = time.monotonic()
    process_timeout = max(90.0, duration + 60.0)
    try:
        server_stdout, server_stderr = server.communicate(timeout=process_timeout)
        for client in clients: outputs.append(client.communicate(timeout=process_timeout))
    finally:
        for process in [server, *clients]:
            if process.poll() is None: process.kill()
    elapsed_seconds = time.monotonic() - started
    server_rpc = re.search(
        r"rpc_requests=(\d+) rpc_accepted=(\d+) rpc_duplicate_rejected=(\d+) "
        r"rpc_unauthorized_rejected=(\d+) rpc_unowned_rejected=(\d+)", server_stdout,
    )
    rpc_values = tuple(int(value) for value in server_rpc.groups()) if server_rpc else (0, 0, 0, 0, 0)
    server_hash_match = re.search(r"replicated_state_hash=(\d+)", server_stdout)
    server_hash = int(server_hash_match.group(1)) if server_hash_match else 0
    server_frames_match = re.search(r"TC_PLAYER_OK frames=(\d+)", server_stdout)
    server_frames = int(server_frames_match.group(1)) if server_frames_match else 0
    server_auth_rejected_match = re.search(r"auth_rejected=(\d+)", server_stdout)
    server_auth_rejected = int(server_auth_rejected_match.group(1)) if server_auth_rejected_match else 0
    client_rows: list[dict[str, Any]] = []
    for (stdout, stderr), process, port, owner in zip(outputs, clients, ports, owners):
        status = re.search(
            r"TC_ROOT_MOTION_CLIENT_OK packets=(\d+) corrections=(\d+) latest_frame=(\d+)", stdout,
        )
        state_hash = re.search(r"replicated_state_hash=(\d+)", stdout)
        completed = re.search(r"TC_PLAYER_OK frames=(\d+)", stdout)
        auth_rejected = re.search(r"auth_rejected=(\d+)", stdout)
        client_rows.append({
            "pid": process.pid, "port": port, "owner": owner, "exit": process.returncode,
            "packets": int(status.group(1)) if status else 0,
            "corrections": int(status.group(2)) if status else 0,
            "latest_frame": int(status.group(3)) if status else -1,
            "completed_frames": int(completed.group(1)) if completed else 0,
            "authentication_rejected": int(auth_rejected.group(1)) if auth_rejected else 0,
            "state_hash": int(state_hash.group(1)) if state_hash else 0,
            "stderr": stderr[-1000:], "stdout_tail": stdout[-2000:],
        })
    variable_count = len(replicated_variables)
    minimum_timed_packets = max(60, int(duration * 10.0)) if duration > 0.0 else 0
    received_authority = (
        all(row["packets"] >= minimum_timed_packets for row in client_rows)
        if duration > 0.0 else
        all(row["packets"] >= frame_count * 9 // 10 for row in client_rows)
    )
    reconciled = (
        all(row["corrections"] > 0 and row["latest_frame"] >= minimum_timed_packets for row in client_rows)
        if duration > 0.0 else
        all(row["corrections"] > 0 and row["latest_frame"] >= frame_count * 9 // 10 for row in client_rows)
    )
    checks = {
        "simultaneous_distinct_processes": len({server.pid, *(row["pid"] for row in client_rows)}) == len(client_rows) + 1,
        "distinct_client_endpoints": len(set(ports)) == len(ports),
        "clean_exit": server.returncode == 0 and all(row["exit"] == 0 for row in client_rows),
        "all_clients_received_authority": received_authority,
        "all_clients_reconciled": reconciled,
        "connection_scoped_rpcs_accepted": rpc_values[1] >= len(owners) * variable_count,
        "per_connection_replays_rejected": rpc_values[2] >= len(owners) * variable_count,
        "unauthorized_rpcs_rejected": rpc_values[3] >= len(owners),
        "cross_owner_rpcs_rejected": rpc_values[4] >= len(owners),
        "all_clients_converged": server_hash != 0 and all(row["state_hash"] == server_hash for row in client_rows),
        "session_authentication_active": token_file is None or (
            "authenticated=1" in server_stdout
            and all("authenticated=1" in row[0] for row in outputs)
        ),
        "no_authentication_rejections": token_file is None or (
            server_auth_rejected == 0
            and all(row["authentication_rejected"] == 0 for row in client_rows)
        ),
        "timed_soak_completed": duration <= 0.0 or (
            elapsed_seconds >= duration * 0.9
            and server_frames > 0
            and all(row["completed_frames"] > 0 for row in client_rows)
            and "TC_SOAK_COMPLETE" in server_stdout
            and all("TC_SOAK_COMPLETE" in stdout for stdout, _stderr in outputs)
        ),
    }
    result = {
        "status": "passed" if all(checks.values()) else "failed",
        "transport": "UDP/IPv4 explicit endpoints" if addresses else "UDP/IPv4 localhost",
        "checks": checks, "clients": client_rows,
        "endpoint_addresses": list(selected_addresses),
        "client_bind_addresses": list(selected_bind_addresses),
        "authentication": "hmac-sha256" if token_file is not None else "none",
        "client_commands": client_commands, "server_command": server_command,
        "server_pid": server.pid, "server_exit": server.returncode, "server_state_hash": server_hash,
        "server_completed_frames": server_frames,
        "requested_soak_seconds": duration, "elapsed_seconds": elapsed_seconds,
        "server_authentication_rejected": server_auth_rejected,
        "rpc_requests": rpc_values[0], "rpc_accepted": rpc_values[1],
        "rpc_duplicate_rejected": rpc_values[2], "rpc_unauthorized_rejected": rpc_values[3],
        "rpc_unowned_rejected": rpc_values[4], "server_stderr": server_stderr[-1000:],
        "server_stdout_tail": server_stdout[-2000:],
    }
    if output_directory is not None:
        output = Path(output_directory).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "packaged_multi_client_transport_qualification.json"
        result["report"] = str(report)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def qualify_packaged_network_scale(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    soak_seconds: float = 60.0, pacing_ms: int = 5,
    client_owned_entities: tuple[str, ...] = _LEGACY_NETWORK_SCALE_OWNERS,
    replicated_variables: tuple[str, ...] = ("Network.probe_value",),
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify an authenticated eight-client local multi-process production soak.

    This is deliberately a local scale-readiness result.  It does not claim
    multi-machine, WAN, console, or storefront production parity.
    """

    selected_entities = tuple(str(value).strip() for value in client_owned_entities if str(value).strip())
    manifest_entities = _runtime_manifest_entity_names(
        Path(package_directory).expanduser().resolve() / "Content" / "main.tcruntime"
    )
    if (
        selected_entities == _LEGACY_NETWORK_SCALE_OWNERS
        and len(manifest_entities) >= 8
        and not set(selected_entities).issubset(manifest_entities)
    ):
        selected_entities = manifest_entities[:8]
    if len(selected_entities) != 8 or len(set(selected_entities)) != 8:
        raise ValueError("Network scale qualification requires eight distinct client-owned entities.")
    missing_entities = sorted(set(selected_entities) - set(manifest_entities)) if manifest_entities else []
    if missing_entities:
        raise ValueError(
            "Network scale qualification references entities absent from the packaged runtime: "
            + ", ".join(missing_entities)
        )
    duration = float(soak_seconds)
    if not math.isfinite(duration) or duration < 10.0:
        raise ValueError("Network scale qualification requires at least a 10-second soak.")
    output = Path(output_directory).expanduser().resolve() if output_directory is not None else None
    detail_output = output / "multi_client_detail" if output is not None else None
    detail = qualify_packaged_multi_client_transport(
        package_directory,
        soak_seconds=duration,
        pacing_ms=pacing_ms,
        client_owned_entities=selected_entities,
        replicated_variables=replicated_variables,
        network_session_token_file=network_session_token_file,
        output_directory=detail_output,
    )
    checks = {
        "eight_simultaneous_clients": len(detail.get("clients", ())) == 8,
        "authenticated_transport": detail.get("authentication") == "hmac-sha256",
        "sustained_wall_clock_soak": bool(detail.get("checks", {}).get("timed_soak_completed")),
        "all_processes_clean": bool(detail.get("checks", {}).get("clean_exit")),
        "all_clients_converged": bool(detail.get("checks", {}).get("all_clients_converged")),
        "ownership_and_replay_protected": all(bool(detail.get("checks", {}).get(name)) for name in (
            "connection_scoped_rpcs_accepted", "per_connection_replays_rejected",
            "unauthorized_rpcs_rejected", "cross_owner_rpcs_rejected",
            "no_authentication_rejections",
        )),
        "base_transport_qualification_passed": detail.get("status") == "passed",
    }
    result: dict[str, Any] = {
        "schema": "tech_connector.packaged_network_scale.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "scope": "local_multi_process_scale_readiness",
        "production_parity_claimed": False,
        "requested_clients": 8,
        "client_owned_entities": list(selected_entities),
        "requested_soak_seconds": duration,
        "checks": checks,
        "detail": detail,
        "remaining_external_evidence": [
            "multi-machine authenticated soak",
            "WAN impairment and reconnect soak",
            "dedicated-server fleet load",
            "console certification and storefront deployment",
        ],
    }
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        report = output / "packaged_network_scale_readiness.json"
        result["report"] = str(report)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def _fracture_reconnect_evidence(server_log: str, first_log: str, restart_log: str) -> dict[str, Any]:
    """Compare actual receipt ticks, never the terminal positions of two moving simulations."""
    pattern = re.compile(r"^TC_FRACTURE_STATE frame=(-?\d+) released=(\d+) moving=(\d+) hash=(\d+)$", re.M)
    def snapshots(log):
        return [tuple(map(int, row)) for row in pattern.findall(log)]

    server, first, restarted = map(snapshots, (server_log, first_log, restart_log))
    authority = {row[0]: row for row in server}
    releases = [row for row in server if row[1]]
    joined = restarted[1:]
    clients = first[1:] + joined
    first_break = releases[0][0] if releases else None
    events = re.findall(r"^TC_EVENT (FractureBreak:[^\r\n]+)", server_log, re.M)
    checks = {
        "all_started_intact": all(rows and rows[0][0:3] == (-1, 0, 0) and rows[0][3]
                                   and rows[0] == server[0] for rows in (server, first, restarted)),
        "monotonic_snapshots": all(all(a[0] < b[0] for a, b in zip(rows, rows[1:]))
                                   for rows in (server, first, restarted)),
        "initial_client_intact": len(first) > 1 and all(row[1] == 0 for row in first),
        "break_during_disconnect": bool(first and joined and releases and first[-1][0] < first_break < joined[0][0]),
        "authority_breaks_observed": bool(releases and len(events) == len(set(events)) == releases[-1][1]),
        "first_rejoined_snapshot_broken": bool(joined and joined[0][1] > 0),
        "moving_debris_restored": any(row[2] > 0 for row in joined),
        "every_received_state_matches": bool(clients and all(row[3] and row == authority.get(row[0]) for row in clients)),
        "no_historical_break_events": "TC_EVENT FractureBreak:" not in first_log + restart_log,
    }
    return {"checks": checks, "server_first_break_frame": first_break, "server_break_events": events,
            "initial_client_last_snapshot": first[-1] if first else None,
            "restart_before_network": restarted[0] if restarted else None,
            "restart_first_snapshot": joined[0] if joined else None,
            "snapshot_fields": ["server_frame", "released", "moving", "state_hash"],
            "initial_received": max(0, len(first) - 1), "rejoined_received": len(joined),
            "received_in_motion": sum(row[2] > 0 for row in joined)}


def qualify_packaged_fracture_reconnect(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    output_directory: str | Path, pacing_ms: int = 8,
) -> dict[str, Any]:
    """Test a packaged scene with one delayed fracture between ticks 150 and 300.

    Uses an authenticated local server, an initial client and a clean restart
    on its previous endpoint. Every snapshot is matched against its server tick.
    """
    import hashlib
    from tempfile import TemporaryDirectory

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    token = Path(network_session_token_file).expanduser().resolve()
    if not executable.is_file() or not scene.is_file() or not token.is_file():
        raise FileNotFoundError("Supply a packaged Windows player, Content/main.tcruntime and a session token file.")
    if not 16 <= len(token.read_bytes().rstrip()) <= 256:
        raise ValueError("Use the existing network session token format.")
    if not 1 <= sum(line.startswith("FRACTUREPIECE\t") for line in scene.read_text(encoding="utf-8").splitlines()) <= 8:
        raise ValueError("Use a packaged level with 1 to 8 fracture pieces.")
    if not 3 <= int(pacing_ms) <= 50:
        raise ValueError("Choose a frame pacing interval between 3 and 50 ms.")
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = str(reservation.getsockname()[1])
    common = [str(executable), "--headless", "--scene", str(scene), "--trace-graph",
              "--network-frame-pacing-ms", str(int(pacing_ms)), "--network-session-token-file", str(token)]
    client = [*common, "--root-motion-bind-address", "127.0.0.1", "--root-motion-client-port", port,
              "--frames", "108"]
    server_command = [*common, "--root-motion-server-client-endpoint", "127.0.0.1", port, "Player",
                      "--frames", "510"]
    started = time.monotonic()
    timeout = 30 + int(pacing_ms) * .510
    # Drain server output directly to a file while disconnected. A pipe can
    # fill with trace data and stall the authority before the expected impact.
    with TemporaryDirectory(dir=output, prefix="fracture_trace_") as directory:
        path = Path(directory) / "authority.log"
        with path.open("wb") as stream:
            server = subprocess.Popen(server_command, cwd=package, stdout=stream, stderr=subprocess.STDOUT)
            try:
                time.sleep(.08)
                first = subprocess.run(client, cwd=package, capture_output=True, timeout=timeout)
                deadline = started + timeout
                while server.poll() is None and time.monotonic() < deadline:
                    if b"TC_EVENT FractureBreak:" in path.read_bytes():
                        break
                    time.sleep(.01)
                restarted = subprocess.run(client, cwd=package, capture_output=True, timeout=timeout)
                server.wait(timeout=timeout)
            finally:
                if server.poll() is None:
                    server.kill()
                    server.wait()
        logs = [raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
                for raw in (path.read_bytes(), first.stdout, restarted.stdout)]
    evidence = _fracture_reconnect_evidence(*logs)
    checks = evidence["checks"]
    checks["completed"] = (server.returncode == first.returncode == restarted.returncode == 0 and
                           "TC_ROOT_MOTION_SERVER_OK" in logs[0] and
                           all("TC_ROOT_MOTION_CLIENT_OK" in log for log in logs[1:]))
    checks["authenticated"] = all("authenticated=1" in log and "auth_rejected=0" in log for log in logs)
    for name, log in zip(("authority", "initial_client", "restarted_client"), logs):
        (output / (name + ".log")).write_text(log, encoding="utf-8")
    report = output / "fracture_reconnect.json"
    result = {**evidence, "schema": "tech_connector.packaged_fracture_reconnect.v1",
              "status": "passed" if all(checks.values()) else "failed",
              "scope": "authenticated_localhost_fixed_fracture_collection",
              "elapsed_seconds": time.monotonic() - started, "report": str(report),
              "exit_codes": [server.returncode, first.returncode, restarted.returncode],
              "client_errors": [v.stderr[-1000:].decode(errors="replace") for v in (first, restarted)],
              "manifest_sha256": hashlib.sha256(scene.read_bytes()).hexdigest(),
              "player_sha256": hashlib.sha256(executable.read_bytes()).hexdigest()}
    report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def qualify_packaged_client_reconnect(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    client_owned_entity: str = "Player",
    replicated_variable: str = "Network.reconnect_probe",
    initial_client_seconds: float = 10.0,
    disconnect_seconds: float = 2.0,
    restarted_client_seconds: float = 10.0,
    pacing_ms: int = 5,
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify authenticated same-endpoint client restart during a live server soak."""

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    token_file = Path(network_session_token_file).expanduser().resolve()
    if not executable.is_file() or not scene.is_file():
        raise FileNotFoundError("Packaged reconnect qualification requires TCPlayer.exe and Content/main.tcruntime.")
    if not token_file.is_file():
        raise FileNotFoundError(f"Network session token file does not exist: {token_file}")
    token_size = len(token_file.read_bytes().rstrip())
    if token_size < 16 or token_size > 256:
        raise ValueError("Network session tokens must contain 16 to 256 bytes.")
    durations = tuple(float(value) for value in (
        initial_client_seconds, disconnect_seconds, restarted_client_seconds,
    ))
    if any(not math.isfinite(value) or value < 0.0 for value in durations):
        raise ValueError("Reconnect durations must be finite non-negative numbers.")
    if durations[0] < 2.0 or durations[2] < 2.0:
        raise ValueError("Each reconnect client phase must run for at least two seconds.")
    owner = str(client_owned_entity).strip()
    variable = str(replicated_variable).strip()
    if not owner or not variable:
        raise ValueError("Reconnect qualification requires an owned entity and replicated variable.")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])
    server_seconds = sum(durations) + 2.0
    common = [
        str(executable), "--headless", "--scene", str(scene),
        "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
        "--network-session-token-file", str(token_file),
        "--replicate-variable", variable,
        "--allow-client-variable-add", variable,
        "--client-owned-entity", owner,
    ]
    server_command = [
        *common, "--soak-seconds", str(server_seconds),
        "--root-motion-server-client-endpoint", "127.0.0.1", str(port), owner,
    ]
    client_base = [
        *common, "--root-motion-bind-address", "127.0.0.1",
        "--root-motion-client-port", str(port),
    ]
    first_command = [*client_base, "--soak-seconds", str(durations[0])]
    restarted_command = [*client_base, "--soak-seconds", str(durations[2])]
    started = time.monotonic()
    server = subprocess.Popen(
        server_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    first: subprocess.Popen[str] | None = None
    restarted: subprocess.Popen[str] | None = None
    server_stdout = server_stderr = ""
    first_stdout = first_stderr = restarted_stdout = restarted_stderr = ""
    try:
        time.sleep(0.1)
        first = subprocess.Popen(
            first_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        first_stdout, first_stderr = first.communicate(timeout=durations[0] + 60.0)
        time.sleep(durations[1])
        restarted = subprocess.Popen(
            restarted_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        restarted_stdout, restarted_stderr = restarted.communicate(timeout=durations[2] + 60.0)
        server_stdout, server_stderr = server.communicate(timeout=server_seconds + 60.0)
    finally:
        for process in (server, first, restarted):
            if process is not None and process.poll() is None:
                process.kill()
    elapsed_seconds = time.monotonic() - started
    server_reconnect = re.search(r"rpc_reconnects_accepted=(\d+)", server_stdout)
    server_hash_match = re.search(r"replicated_state_hash=(\d+)", server_stdout)
    restart_hash_match = re.search(r"replicated_state_hash=(\d+)", restarted_stdout)
    server_auth = re.search(r"auth_rejected=(\d+)", server_stdout)
    first_auth = re.search(r"auth_rejected=(\d+)", first_stdout)
    restart_auth = re.search(r"auth_rejected=(\d+)", restarted_stdout)
    rpc = re.search(
        r"rpc_requests=(\d+) rpc_accepted=(\d+) rpc_duplicate_rejected=(\d+) "
        r"rpc_unauthorized_rejected=(\d+) rpc_unowned_rejected=(\d+)", server_stdout,
    )
    rpc_values = tuple(int(value) for value in rpc.groups()) if rpc else (0, 0, 0, 0, 0)
    server_hash = int(server_hash_match.group(1)) if server_hash_match else 0
    restart_hash = int(restart_hash_match.group(1)) if restart_hash_match else 0
    reconnects = int(server_reconnect.group(1)) if server_reconnect else 0
    auth_rejections = tuple(
        int(match.group(1)) if match else -1 for match in (server_auth, first_auth, restart_auth)
    )
    checks = {
        "initial_client_completed": first is not None and first.returncode == 0 and "TC_SOAK_COMPLETE" in first_stdout,
        "disconnect_interval_observed": durations[1] <= 0.0 or elapsed_seconds >= durations[1],
        "same_endpoint_restarted": restarted is not None and restarted.returncode == 0 and "TC_SOAK_COMPLETE" in restarted_stdout,
        "server_remained_live": server.returncode == 0 and "TC_SOAK_COMPLETE" in server_stdout,
        "new_authenticated_epoch_accepted": reconnects >= 1,
        "duplicate_requests_still_rejected": rpc_values[2] >= 2,
        "connection_authority_preserved": rpc_values[1] >= 2 and rpc_values[3] >= 2 and rpc_values[4] >= 2,
        "restarted_client_converged": server_hash != 0 and restart_hash == server_hash,
        "authentication_clean": auth_rejections == (0, 0, 0),
    }
    result: dict[str, Any] = {
        "schema": "tech_connector.packaged_client_reconnect.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "scope": "local_authenticated_client_restart",
        "production_parity_claimed": False,
        "checks": checks,
        "port": port,
        "elapsed_seconds": elapsed_seconds,
        "requested_disconnect_seconds": durations[1],
        "rpc_reconnects_accepted": reconnects,
        "rpc_requests": rpc_values[0],
        "rpc_accepted": rpc_values[1],
        "rpc_duplicate_rejected": rpc_values[2],
        "rpc_unauthorized_rejected": rpc_values[3],
        "rpc_unowned_rejected": rpc_values[4],
        "authentication_rejected": list(auth_rejections),
        "server_state_hash": server_hash,
        "restarted_client_state_hash": restart_hash,
        "server_command": server_command,
        "initial_client_command": first_command,
        "restarted_client_command": restarted_command,
        "server_exit": server.returncode,
        "initial_client_exit": first.returncode if first is not None else None,
        "restarted_client_exit": restarted.returncode if restarted is not None else None,
        "server_stdout_tail": server_stdout[-2000:], "server_stderr": server_stderr[-1000:],
        "initial_client_stdout_tail": first_stdout[-2000:], "initial_client_stderr": first_stderr[-1000:],
        "restarted_client_stdout_tail": restarted_stdout[-2000:], "restarted_client_stderr": restarted_stderr[-1000:],
        "remaining_external_evidence": [
            "reconnect across separate physical machines",
            "NAT rebinding and internet-path address changes",
            "fleet failover and session migration",
        ],
    }
    if output_directory is not None:
        output = Path(output_directory).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "packaged_client_reconnect_qualification.json"
        result["report"] = str(report)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def qualify_packaged_impaired_transport(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    soak_seconds: float = 15.0, pacing_ms: int = 5, seed: int = 90210,
    minimum_delivery_ratio: float = 0.5,
    profile: NetworkImpairmentProfile | None = None,
    client_owned_entity: str = "Player",
    replicated_variable: str = "Network.impairment_probe",
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify the real packaged UDP transport through adverse path conditions."""

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    token_file = Path(network_session_token_file).expanduser().resolve()
    if not executable.is_file() or not scene.is_file():
        raise FileNotFoundError("Packaged impairment qualification requires TCPlayer.exe and Content/main.tcruntime.")
    if not token_file.is_file():
        raise FileNotFoundError(f"Network session token file does not exist: {token_file}")
    token_size = len(token_file.read_bytes().rstrip())
    if token_size < 16 or token_size > 256:
        raise ValueError("Network session tokens must contain 16 to 256 bytes.")
    duration = float(soak_seconds)
    if not math.isfinite(duration) or duration < 5.0:
        raise ValueError("Packaged impairment qualification requires at least a five-second soak.")
    delivery_ratio = float(minimum_delivery_ratio)
    if not math.isfinite(delivery_ratio) or not 0.1 <= delivery_ratio <= 1.0:
        raise ValueError("Minimum delivery ratio must be between 0.1 and 1.0.")
    selected = profile or NetworkImpairmentProfile(
        latency_ms=60.0, jitter_ms=25.0, packet_loss=0.04,
        duplicate_probability=0.08, reorder_probability=0.15,
        reorder_delay_ms=100.0, retry_ms=70.0, maximum_attempts=8,
        maximum_queued_packets=4096,
    )
    owner = str(client_owned_entity).strip()
    variable = str(replicated_variable).strip()
    if not owner or not variable:
        raise ValueError("Impairment qualification requires an owned entity and replicated variable.")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        client_port = int(reservation.getsockname()[1])
    proxy = UdpImpairmentProxy(
        ("127.0.0.1", client_port), profile=selected, seed=int(seed),
        drop_first_upstream_datagrams=2,
    ).start()
    common = [
        str(executable), "--headless", "--scene", str(scene),
        "--soak-seconds", str(duration),
        "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
        "--network-session-token-file", str(token_file),
        "--replicate-variable", variable,
        "--allow-client-variable-add", variable,
        "--client-owned-entity", owner,
    ]
    client_command = [
        *common, "--network-minimum-delivery-ratio", str(delivery_ratio),
        "--root-motion-bind-address", "127.0.0.1",
        "--root-motion-client-port", str(client_port),
    ]
    server_command = [
        *common, "--root-motion-server-client-endpoint",
        proxy.listen_endpoint[0], str(proxy.listen_endpoint[1]), owner,
    ]
    client = subprocess.Popen(
        client_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    server: subprocess.Popen[str] | None = None
    client_stdout = client_stderr = server_stdout = server_stderr = ""
    started = time.monotonic()
    try:
        time.sleep(0.05)
        server = subprocess.Popen(
            server_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        server_stdout, server_stderr = server.communicate(timeout=duration + 60.0)
        client_stdout, client_stderr = client.communicate(timeout=duration + 60.0)
    finally:
        for process in (server, client):
            if process is not None and process.poll() is None:
                process.kill()
        proxy.stop()
    elapsed_seconds = time.monotonic() - started
    metrics = proxy.metrics()
    server_status = re.search(r"TC_ROOT_MOTION_SERVER_OK packets=(\d+)", server_stdout)
    client_status = re.search(
        r"TC_ROOT_MOTION_CLIENT_OK packets=(\d+) corrections=(\d+) latest_frame=(\d+)",
        client_stdout,
    )
    server_hash_match = re.search(r"replicated_state_hash=(\d+)", server_stdout)
    client_hash_match = re.search(r"replicated_state_hash=(\d+)", client_stdout)
    server_auth = re.search(r"auth_rejected=(\d+)", server_stdout)
    client_auth = re.search(r"auth_rejected=(\d+)", client_stdout)
    client_retries = re.search(r"rpc_retries_sent=(\d+)", client_stdout)
    client_acknowledgements = re.search(r"rpc_acknowledgements=(\d+)", client_stdout)
    server_rpc = re.search(
        r"rpc_requests=(\d+) rpc_accepted=(\d+) rpc_duplicate_rejected=(\d+) "
        r"rpc_unauthorized_rejected=(\d+) rpc_unowned_rejected=(\d+)", server_stdout,
    )
    sent_packets = int(server_status.group(1)) if server_status else 0
    accepted_packets = int(client_status.group(1)) if client_status else 0
    corrections = int(client_status.group(2)) if client_status else 0
    server_hash = int(server_hash_match.group(1)) if server_hash_match else 0
    client_hash = int(client_hash_match.group(1)) if client_hash_match else 0
    auth_rejections = (
        int(server_auth.group(1)) if server_auth else -1,
        int(client_auth.group(1)) if client_auth else -1,
    )
    retries_sent = int(client_retries.group(1)) if client_retries else 0
    acknowledgements = int(client_acknowledgements.group(1)) if client_acknowledgements else 0
    rpc_values = tuple(int(value) for value in server_rpc.groups()) if server_rpc else (0, 0, 0, 0, 0)
    checks = {
        "real_udp_proxy_path_used": metrics["received_downstream"] > 0 and metrics["received_upstream"] > 0,
        "latency_and_jitter_configured": selected.latency_ms > 0.0 and selected.jitter_ms > 0.0,
        "packet_loss_exercised": metrics["dropped_downstream"] > 0,
        "duplication_exercised": metrics["duplicated_downstream"] > 0,
        "reordering_exercised": metrics["reordered_downstream"] > 0,
        "bounded_proxy_queue": metrics["queue_overflows"] == 0 and metrics["pending_datagrams"] == 0,
        "packaged_processes_clean": server is not None and server.returncode == 0 and client.returncode == 0,
        "authenticated_payloads_unchanged": auth_rejections == (0, 0),
        "authority_received_under_impairment": accepted_packets > 0 and accepted_packets < sent_packets,
        "prediction_reconciled": corrections > 0,
        "reliable_rpc_loss_injected": metrics["forced_upstream_drops"] == 2,
        "reliable_rpc_retried": retries_sent > 0,
        "reliable_rpc_acknowledged_once": acknowledgements >= 1 and rpc_values[1] == 1,
        "rpc_security_rejections_preserved": rpc_values[2] >= 1 and rpc_values[3] >= 1 and rpc_values[4] >= 1,
        "replicated_state_converged": server_hash != 0 and client_hash == server_hash,
        "wall_clock_soak_completed": elapsed_seconds >= duration * 0.9,
    }
    result: dict[str, Any] = {
        "schema": "tech_connector.packaged_impaired_transport.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "scope": "local_real_udp_downstream_impairment",
        "production_parity_claimed": False,
        "checks": checks,
        "requested_soak_seconds": duration,
        "minimum_delivery_ratio": delivery_ratio,
        "elapsed_seconds": elapsed_seconds,
        "server_packets_sent": sent_packets,
        "client_packets_accepted": accepted_packets,
        "client_corrections": corrections,
        "rpc_retries_sent": retries_sent,
        "rpc_acknowledgements": acknowledgements,
        "rpc_requests": rpc_values[0],
        "rpc_accepted": rpc_values[1],
        "rpc_duplicate_rejected": rpc_values[2],
        "rpc_unauthorized_rejected": rpc_values[3],
        "rpc_unowned_rejected": rpc_values[4],
        "server_state_hash": server_hash,
        "client_state_hash": client_hash,
        "authentication_rejected": list(auth_rejections),
        "proxy_metrics": metrics,
        "client_command": client_command,
        "server_command": server_command,
        "client_exit": client.returncode,
        "server_exit": server.returncode if server is not None else None,
        "client_stdout_tail": client_stdout[-2000:], "client_stderr": client_stderr[-1000:],
        "server_stdout_tail": server_stdout[-2000:], "server_stderr": server_stderr[-1000:],
        "remaining_external_evidence": [
            "continuous randomized bidirectional RPC impairment soak",
            "internet-path and NAT impairment",
            "multi-machine WAN soak",
        ],
    }
    if output_directory is not None:
        output = Path(output_directory).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "packaged_impaired_transport_qualification.json"
        result["report"] = str(report)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def qualify_packaged_session_travel(
    package_directory: str | Path, *, travel_scene: str | Path,
    network_session_token_file: str | Path, frames: int = 420,
    travel_frame: int = 150, pacing_ms: int = 5,
    client_owned_entity: str = "Player",
    replicated_variable: str = "Network.travel_probe",
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify authoritative packaged scene travel with session state preserved."""

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    initial_scene = package / "Content" / "main.tcruntime"
    destination = Path(travel_scene).expanduser()
    if not destination.is_absolute():
        destination = package / destination
    destination = destination.resolve()
    token_file = Path(network_session_token_file).expanduser().resolve()
    if not executable.is_file() or not initial_scene.is_file() or not destination.is_file():
        raise FileNotFoundError("Packaged session travel requires TCPlayer.exe plus initial and destination scenes.")
    if not destination.is_relative_to(package):
        raise ValueError("Network travel destination must be inside the packaged runtime directory.")
    if not token_file.is_file():
        raise FileNotFoundError(f"Network session token file does not exist: {token_file}")
    token_size = len(token_file.read_bytes().rstrip())
    if token_size < 16 or token_size > 256:
        raise ValueError("Network session tokens must contain 16 to 256 bytes.")
    frame_count = max(240, int(frames))
    transition_frame = int(travel_frame)
    if transition_frame < 90 or transition_frame > frame_count - 90:
        raise ValueError("Travel frame must leave at least 90 frames before and after transition.")
    scene_pattern = re.compile(r"^SCENEID\t([^\r\n]+)$", re.MULTILINE)
    initial_match = scene_pattern.search(initial_scene.read_text(encoding="utf-8"))
    destination_match = scene_pattern.search(destination.read_text(encoding="utf-8"))
    if not initial_match or not destination_match or initial_match.group(1) == destination_match.group(1):
        raise ValueError("Initial and destination manifests require distinct explicit SCENEID values.")
    # Fail before launching either peer when the destination manifest is not a
    # self-contained member of this package. Runtime travel cannot recover from
    # missing or mismatched content-addressed assets once authority has moved.
    validate_packaged_assets(destination, package)
    owner = str(client_owned_entity).strip()
    variable = str(replicated_variable).strip()
    if not owner or not variable:
        raise ValueError("Session travel requires an owned entity and replicated variable.")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])
    common = [
        str(executable), "--headless", "--scene", str(initial_scene),
        "--frames", str(frame_count), "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
        "--network-session-token-file", str(token_file),
        "--network-travel-scene", str(destination),
        "--replicate-variable", variable, "--allow-client-variable-add", variable,
        "--client-owned-entity", owner,
    ]
    client_command = [
        *common, "--root-motion-bind-address", "127.0.0.1",
        "--root-motion-client-port", str(port),
    ]
    server_command = [
        *common, "--network-travel-frame", str(transition_frame),
        "--root-motion-server-client-endpoint", "127.0.0.1", str(port), owner,
    ]
    client = subprocess.Popen(
        client_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    server: subprocess.Popen[str] | None = None
    client_stdout = client_stderr = server_stdout = server_stderr = ""
    try:
        time.sleep(0.05)
        server = subprocess.Popen(
            server_command, cwd=package, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        server_stdout, server_stderr = server.communicate(timeout=120)
        client_stdout, client_stderr = client.communicate(timeout=120)
    finally:
        for process in (server, client):
            if process is not None and process.poll() is None:
                process.kill()
    server_travel = re.search(r'travel_events=(\d+) travel_generation=(\d+) scene_id="([^"]*)"', server_stdout)
    client_travel = re.search(r'travel_events=(\d+) travel_generation=(\d+) scene_id="([^"]*)"', client_stdout)
    server_hash_match = re.search(r"replicated_state_hash=(\d+)", server_stdout)
    client_hash_match = re.search(r"replicated_state_hash=(\d+)", client_stdout)
    server_rpc = re.search(r"rpc_accepted=(\d+)", server_stdout)
    client_ack = re.search(r"rpc_acknowledgements=(\d+)", client_stdout)
    server_auth = re.search(r"auth_rejected=(\d+)", server_stdout)
    client_auth = re.search(r"auth_rejected=(\d+)", client_stdout)
    destination_id = destination_match.group(1)
    server_hash = int(server_hash_match.group(1)) if server_hash_match else 0
    client_hash = int(client_hash_match.group(1)) if client_hash_match else 0
    checks = {
        "both_processes_clean": server is not None and server.returncode == 0 and client.returncode == 0,
        "server_travelled_once": bool(server_travel and server_travel.groups() == ("1", "1", destination_id)),
        "client_followed_authority_once": bool(client_travel and client_travel.groups() == ("1", "1", destination_id)),
        "session_rpc_preserved": bool(server_rpc and int(server_rpc.group(1)) >= 1 and client_ack and int(client_ack.group(1)) >= 1),
        "replicated_state_converged_after_travel": server_hash != 0 and client_hash == server_hash,
        "authentication_clean": bool(
            server_auth and client_auth and server_auth.group(1) == "0" and client_auth.group(1) == "0"
        ),
    }
    result: dict[str, Any] = {
        "schema": "tech_connector.packaged_session_travel.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "scope": "local_authoritative_packaged_scene_travel",
        "production_parity_claimed": False,
        "checks": checks,
        "initial_scene_id": initial_match.group(1),
        "destination_scene_id": destination_id,
        "travel_frame": transition_frame,
        "frames": frame_count,
        "server_state_hash": server_hash,
        "client_state_hash": client_hash,
        "server_command": server_command,
        "client_command": client_command,
        "server_exit": server.returncode if server is not None else None,
        "client_exit": client.returncode,
        "server_stdout_tail": server_stdout[-2500:], "server_stderr": server_stderr[-1000:],
        "client_stdout_tail": client_stdout[-2500:], "client_stderr": client_stderr[-1000:],
        "remaining_external_evidence": [
            "cross-machine travel",
            "asset streaming and load-screen behavior under production content size",
            "party/session migration across dedicated servers",
        ],
    }
    if output_directory is not None:
        output = Path(output_directory).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = output / "packaged_session_travel_qualification.json"
        result["report"] = str(report)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def qualify_packaged_graphical_capture(
    package_directory: str | Path, *, frames: int = 180,
) -> dict[str, Any]:
    """Capture and inspect actual D3D11 gameplay pixels from the package."""

    package = Path(package_directory).expanduser().resolve()
    result = validate_windowed_player(package, frames=frames, timeout=120, scripted_input=True)
    screenshot = package / str(result["screenshot"])
    landmarks = check_visual_landmarks(screenshot)
    pixels = check_ui_image_pixels(screenshot)
    checks = {
        "d3d11_rendered": result.get("status") == "passed" and result.get("renderer") == "d3d11",
        "scripted_gameplay_input": bool(result.get("input_bindings_used")),
        "gameplay_event": bool(result.get("ui_activations")),
        "skinned_geometry": int(result.get("skinned_draws_min", 0)) > 0,
        "visual_landmarks": bool(landmarks.get("passed")),
        "nonblank_ui_pixels": bool(pixels.get("passed")),
        "debug_snapshot": bool(result.get("debug_snapshot_written")),
    }
    return result | {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks, "visual_landmarks": landmarks, "ui_pixels": pixels,
        "screenshot_absolute": str(screenshot),
    }


def qualify_packaged_ragdoll_capture(
    package_directory: str | Path, *, frames: int = 240,
) -> dict[str, Any]:
    """Require visible packaged ragdoll entry, recovery, get-up, and handoff evidence."""

    result = validate_windowed_player(
        package_directory, frames=frames, timeout=150, scripted_input=True,
        scripted_ragdoll=True,
    )
    package = Path(package_directory).expanduser().resolve()
    screenshot = package / str(result["screenshot"])
    events = tuple(str(value) for value in result.get("ragdoll_events") or ())
    required = (
        "RagdollRequested:", "RagdollEntered:", "RagdollRecoveryStarted:",
        "RagdollGetUpStarted:", "RagdollRecovered:",
    )
    positions = [next((index for index, event in enumerate(events) if event.startswith(prefix)), -1)
                 for prefix in required]
    checks = {
        "d3d11_rendered": result.get("status") == "passed" and result.get("renderer") == "d3d11",
        "skinned_character_visible": int(result.get("skinned_draws_min", 0)) > 0,
        "lifecycle_events_complete": all(index >= 0 for index in positions),
        "lifecycle_events_ordered": all(
            first < second for first, second in zip(positions, positions[1:])
        ),
        "graphical_frame_captured": screenshot.is_file() and screenshot.stat().st_size > 54,
        "debug_snapshot_written": bool(result.get("debug_snapshot_written")),
    }
    return result | {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks, "ragdoll_events": list(events),
        "screenshot_absolute": str(screenshot),
    }


def _tc_projectile_world(*, ccd: bool, maximum_substeps: int) -> dict[str, Any]:
    return {
        "entities": [
            {
                "name": "Wall", "transform": {"position": [0.0, 0.0, 0.0]},
                "rigid_body": {"dynamic": False},
                "collider": {"shape": "box", "half_extents": [0.025, 3.0, 3.0]},
            },
            {
                "name": "Player", "transform": {"position": [-5.0, 0.0, 0.0]},
                "rigid_body": {
                    "dynamic": True, "mass": 1.0, "linear_damping": 0.0, "angular_damping": 0.0,
                    "continuous_collision": ccd, "velocity": [600.0, 0.0, 0.0],
                },
                "collider": {"shape": "box", "half_extents": [0.1, 0.1, 0.1]},
            },
        ],
        "simulation": {
            "fixed_timestep_seconds": 1.0 / (480.0 if maximum_substeps > 1 else 60.0),
            "maximum_substeps": maximum_substeps,
            "joint_solver_iterations": 16, "contact_solver_iterations": 6,
            "shock_propagation_factor": 0.45,
        },
    }


def qualify_tc_chaos_ccd_substepping(
    output_directory: str | Path, chaos_receipt: dict[str, Any], *, player_executable: str | Path,
) -> dict[str, Any]:
    """Run equivalent TC scenarios and compare behavioral outcomes with Chaos."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    player = Path(player_executable).expanduser().resolve()
    scenarios = (("discrete", False, 1), ("ccd", True, 1), ("substepped", True, 8))
    tc: dict[str, Any] = {}
    for name, ccd, substeps in scenarios:
        manifest = write_physics_stress_manifest(
            _tc_projectile_world(ccd=ccd, maximum_substeps=substeps), output / f"{name}.tcruntime",
        )
        log = output / f"{name}.jsonl"
        log.unlink(missing_ok=True)
        completed = subprocess.run(
            [str(player), "--headless", "--scene", str(manifest), "--frames", "24", "--log", str(log)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("{")]
        final_x = float(rows[-1]["player_x"]) if rows else math.inf
        contacts = sum(int(row.get("collision_contacts", 0)) for row in rows)
        tc[name] = {
            "ok": completed.returncode == 0 and bool(rows) and math.isfinite(final_x),
            "final_x_meters": final_x, "crossed_wall": final_x > 0.2,
            "contact_frames": contacts, "maximum_substeps": substeps, "ccd": ccd,
        }
    chaos = {name: dict(chaos_receipt.get(name) or {}) for name, _, _ in scenarios}
    checks = {
        "both_discrete_tunnel": tc["discrete"]["crossed_wall"] and chaos["discrete"].get("crossed_wall") is True,
        "both_ccd_stop": not tc["ccd"]["crossed_wall"] and chaos["ccd"].get("crossed_wall") is False,
        "both_substepped_stop": not tc["substepped"]["crossed_wall"] and chaos["substepped"].get("crossed_wall") is False,
        "tc_ccd_contact_observed": tc["ccd"]["contact_frames"] > 0,
        "all_runs_finite": all(row["ok"] for row in tc.values()) and all(row.get("ok") for row in chaos.values()),
    }
    return {
        "status": "passed" if all(checks.values()) else "failed", "checks": checks,
        "shared_initial_conditions": {
            "projectile_start_meters": -5.0, "projectile_speed_meters_per_second": 600.0,
            "projectile_half_extent_meters": 0.1, "wall_half_thickness_meters": 0.025,
            "frames": 24, "frame_rate": 60,
        },
        "tech_connector": tc, "chaos": chaos,
    }


def write_gate_closure_receipt(
    output_directory: str | Path, *, control_rig: dict[str, Any], root_motion: dict[str, Any],
    physics: dict[str, Any], graphical_capture: dict[str, Any],
) -> dict[str, Any]:
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    gates = {
        "production_control_rig": control_rig,
        "packaged_multiplayer_root_motion": root_motion,
        "tc_chaos_ccd_substepping": physics,
        "packaged_graphical_gameplay_capture": graphical_capture,
    }
    receipt = {
        "schema": SCHEMA, "verified_at": datetime.now(timezone.utc).isoformat(),
        "status": "passed" if all(row.get("status") == "passed" for row in gates.values()) else "failed",
        "gates": gates,
    }
    path = output / "animation_physics_gate_closure.json"
    path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt | {"report": str(path)}


def close_animation_physics_parity_gates(
    output_directory: str | Path, package_directory: str | Path, *, unreal_timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Execute all four deep gates and return one fail-honest receipt."""

    output = Path(output_directory).expanduser().resolve()
    package = Path(package_directory).expanduser().resolve()
    unreal_stage = _unreal_check(output, unreal_timeout_seconds)
    unreal_receipt = dict(unreal_stage.get("receipt") or {})
    control = dict(
        unreal_receipt.get("asset_roundtrip", {}).get("fixtures", {}).get("control_rig", {})
    )
    chaos = dict(unreal_receipt.get("chaos_runtime") or {})
    if unreal_stage.get("status") != "passed" or control.get("status") != "passed" or chaos.get("status") != "passed":
        failed = {
            "status": "failed", "unreal_stage": unreal_stage,
            "error": "Unreal Control Rig or Chaos qualification did not pass.",
        }
        return write_gate_closure_receipt(
            output, control_rig=control or failed, root_motion={"status": "not_run"},
            physics={"status": "not_run"}, graphical_capture={"status": "not_run"},
        ) | {"unreal_stage": unreal_stage}
    root_motion = qualify_packaged_root_motion_transport(package)
    graphical = qualify_packaged_graphical_capture(package)
    physics = qualify_tc_chaos_ccd_substepping(
        output / "tc_chaos_compare", chaos, player_executable=package / "TCPlayer.exe",
    )
    return write_gate_closure_receipt(
        output, control_rig=control, root_motion=root_motion,
        physics=physics, graphical_capture=graphical,
    ) | {"unreal_stage": unreal_stage}


__all__ = [
    "SCHEMA", "close_animation_physics_parity_gates",
    "qualify_packaged_graphical_capture", "qualify_packaged_ragdoll_capture",
    "qualify_packaged_ragdoll_transport",
    "qualify_packaged_multi_client_transport",
    "qualify_packaged_network_scale",
    "qualify_packaged_client_reconnect",
    "qualify_packaged_fracture_reconnect",
    "qualify_packaged_impaired_transport",
    "qualify_packaged_session_travel",
    "qualify_packaged_root_motion_transport",
    "qualify_tc_chaos_ccd_substepping", "write_gate_closure_receipt",
]
