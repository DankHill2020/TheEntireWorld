"""Signed, fail-closed cross-machine packaged-network qualification."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import uuid
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


PLAN_SCHEMA = "tech_connector.distributed_network_plan.v3"
HOST_RECEIPT_SCHEMA = "tech_connector.distributed_network_host_receipt.v2"
REPORT_SCHEMA = "tech_connector.distributed_network_qualification.v2"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _load(path: str | Path) -> dict[str, Any]:
    candidate = Path(path).expanduser().resolve()
    try:
        value = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _plan_integrity(plan: Mapping[str, Any], secret: bytes) -> bool:
    core = {
        str(key): value for key, value in plan.items()
        if key not in {"plan_id", "plan_signature", "created_at", "plan_path"}
    }
    expected = hashlib.sha256(_canonical(core)).hexdigest()
    plan_id = str(plan.get("plan_id") or "")
    signature = str(plan.get("plan_signature") or "")
    signed_core = {**core, "plan_id": plan_id}
    expected_signature = hmac.new(secret, _canonical(signed_core), hashlib.sha256).hexdigest()
    return (
        bool(plan_id and signature)
        and hmac.compare_digest(plan_id, expected)
        and hmac.compare_digest(signature, expected_signature)
    )


def _token(path: str | Path) -> bytes:
    candidate = Path(path).expanduser().resolve()
    if not candidate.is_file():
        raise FileNotFoundError(f"Network session token file does not exist: {candidate}")
    value = candidate.read_bytes().rstrip()
    if not 16 <= len(value) <= 256:
        raise ValueError("Network session tokens must contain 16 to 256 bytes.")
    return value


def _machine_fingerprint() -> str:
    identity = f"{platform.system()}|{platform.node()}|{platform.machine()}|{uuid.getnode():012x}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _platform_name(value: Any) -> str:
    selected = str(value or "").strip().casefold().replace("-", "_")
    aliases = {"win32": "windows", "windows_pc": "windows", "osx": "macos", "darwin": "macos"}
    selected = aliases.get(selected, selected)
    if selected not in {"windows", "android", "linux", "macos"}:
        raise ValueError("Distributed host platform must be windows, android, linux, or macos.")
    return selected


def _local_platform_name() -> str:
    if hasattr(sys, "getandroidapilevel") or os.environ.get("ANDROID_ROOT"):
        return "android"
    return _platform_name(platform.system())


def _host_kind(value: Any) -> str:
    selected = str(value or "").strip().casefold().replace("-", "_")
    aliases = {"vm": "virtual_machine", "virtual": "virtual_machine", "physical_machine": "physical"}
    selected = aliases.get(selected, selected)
    if selected not in {"physical", "virtual_machine", "emulator", "cloud_instance"}:
        raise ValueError(
            "Distributed host kind must be physical, virtual_machine, emulator, or cloud_instance."
        )
    return selected


def _address(value: Any, *, allow_unspecified: bool = False) -> str:
    text = str(value or "").strip()
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError as exc:
        raise ValueError(f"Expected an IPv4 address, got: {text}") from exc
    if parsed.version != 4 or parsed.is_loopback or (parsed.is_unspecified and not allow_unspecified):
        raise ValueError(f"Distributed qualification requires a non-loopback IPv4 address: {text}")
    return text


def _entity_names(scene: Path) -> tuple[str, ...]:
    names: list[str] = []
    for line in scene.read_text(encoding="utf-8").splitlines():
        if not line.startswith("ENTITY\t"):
            continue
        value = line.split("\t", 2)[1]
        for escaped, plain in (("%0A", "\n"), ("%0D", "\r"), ("%09", "\t"), ("%25", "%")):
            value = value.replace(escaped, plain)
        if value and value not in names:
            names.append(value)
    return tuple(names)


def create_distributed_network_plan(
    package_directory: str | Path,
    output_directory: str | Path,
    *,
    network_session_token_file: str | Path,
    server_host_id: str,
    server_address: str,
    clients: Sequence[Mapping[str, Any]],
    server_platform: str = "windows",
    server_host_kind: str = "physical",
    server_player_command: str = "",
    soak_seconds: float = 60.0,
    pacing_ms: int = 5,
    replicated_variables: Sequence[str] = ("Network.probe_value",),
) -> dict[str, Any]:
    """Create portable commands for one authenticated server and remote clients."""
    package = Path(package_directory).expanduser().resolve()
    windows_player = package / "TCPlayer.exe"
    portable_player = package / "TCPlayer"
    player = windows_player if windows_player.is_file() else portable_player
    scene = package / "Content" / "main.tcruntime"
    if not player.is_file() or not scene.is_file():
        raise FileNotFoundError("Distributed qualification requires TCPlayer/TCPlayer.exe and Content/main.tcruntime.")
    secret = _token(network_session_token_file)
    server_id = str(server_host_id or "").strip()
    if not server_id:
        raise ValueError("server_host_id is required")
    selected_server_platform = _platform_name(server_platform)
    selected_server_kind = _host_kind(server_host_kind)
    selected_server_command = str(server_player_command or (
        "TCPlayer.exe" if selected_server_platform == "windows" else "./TCPlayer"
    )).strip()
    if not selected_server_command or any(character in selected_server_command for character in "\r\n\0"):
        raise ValueError("The distributed server requires a safe player command.")
    server_ip = _address(server_address)
    duration = float(soak_seconds)
    if duration < 10.0:
        raise ValueError("Distributed network qualification requires at least a 10-second soak.")
    available_entities = set(_entity_names(scene))
    rows: list[dict[str, Any]] = []
    for index, raw in enumerate(clients or ()):
        row = dict(raw)
        host_id = str(row.get("host_id") or "").strip()
        owner = str(row.get("owned_entity") or "").strip()
        address = _address(row.get("address"))
        bind_address = _address(row.get("bind_address") or "0.0.0.0", allow_unspecified=True)
        port = int(row.get("port") or (41000 + index))
        client_platform = _platform_name(row.get("platform") or "windows")
        client_host_kind = _host_kind(row.get("host_kind") or "physical")
        player_command = str(row.get("player_command") or (
            "TCPlayer.exe" if client_platform == "windows" else "./TCPlayer"
        )).strip()
        if not host_id or not owner:
            raise ValueError("Every distributed client requires host_id and owned_entity.")
        if not player_command or any(character in player_command for character in "\r\n\0"):
            raise ValueError("Every distributed client requires a safe player_command.")
        if owner not in available_entities:
            raise ValueError(f"Client-owned entity is absent from the packaged runtime: {owner}")
        if not 1024 <= port <= 65535:
            raise ValueError(f"Client port is outside 1024-65535: {port}")
        rows.append({
            "client_id": str(row.get("client_id") or f"client_{index + 1}"),
            "host_id": host_id, "address": address, "bind_address": bind_address,
            "port": port, "owned_entity": owner, "platform": client_platform,
            "host_kind": client_host_kind, "player_command": player_command,
        })
    if len(rows) < 2:
        raise ValueError("Distributed qualification requires at least two clients.")
    if len({row["client_id"] for row in rows}) != len(rows):
        raise ValueError("Distributed client IDs must be unique.")
    if len({row["owned_entity"] for row in rows}) != len(rows):
        raise ValueError("Distributed clients require distinct owned entities.")
    if len({(row["address"], row["port"]) for row in rows}) != len(rows):
        raise ValueError("Distributed client endpoints must be unique.")
    if len({server_id, *(row["host_id"] for row in rows)}) < 2:
        raise ValueError("Distributed qualification requires at least two declared hosts.")
    variables = [str(value).strip() for value in replicated_variables if str(value).strip()]
    common_arguments = [
        "--headless", "--scene", "Content/main.tcruntime",
        "--soak-seconds", str(duration), "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
        "--network-session-token-file", "network-session.token",
    ]
    for variable in variables:
        common_arguments.extend(("--replicate-variable", variable, "--allow-client-variable-add", variable))
    client_commands = []
    for row in rows:
        client_commands.append({
            **row,
            "command": [
                row["player_command"], *common_arguments,
                "--client-owned-entity", row["owned_entity"],
                "--root-motion-bind-address", row["bind_address"],
                "--root-motion-client-port", str(row["port"]),
            ],
            "stdout_file": f"{row['client_id']}.stdout.log",
        })
    server_command = [selected_server_command, *common_arguments]
    for row in rows:
        server_command.extend((
            "--client-owned-entity", row["owned_entity"],
            "--root-motion-server-client-endpoint", row["address"], str(row["port"]), row["owned_entity"],
        ))
    plan_core = {
        "schema": PLAN_SCHEMA, "network_protocol": "TCRN5+hmac-sha256",
        "server": {"host_id": server_id, "address": server_ip,
                   "platform": selected_server_platform, "host_kind": selected_server_kind,
                   "player_command": selected_server_command},
        "clients": client_commands, "server_command": server_command,
        "server_stdout_file": "server.stdout.log", "soak_seconds": duration,
        "pacing_ms": max(1, int(pacing_ms)), "replicated_variables": variables,
        "player_sha256": _sha256(player), "scene_sha256": _sha256(scene),
        "token_sha256": hashlib.sha256(secret).hexdigest(),
    }
    plan_id = hashlib.sha256(_canonical(plan_core)).hexdigest()
    plan_signature = hmac.new(
        secret, _canonical({**plan_core, "plan_id": plan_id}), hashlib.sha256,
    ).hexdigest()
    plan = {
        **plan_core, "plan_id": plan_id, "plan_signature": plan_signature,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    path = output / "distributed_network_plan.json"
    path.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**plan, "plan_path": str(path)}


def create_distributed_network_host_receipt(
    plan_path: str | Path,
    package_directory: str | Path,
    log_path: str | Path,
    output_path: str | Path,
    *,
    network_session_token_file: str | Path,
    host_id: str,
    role: str,
    exit_code: int,
    client_id: str = "",
    player_executable: str | Path | None = None,
    scene_path: str | Path | None = None,
    platform_name: str = "",
    host_kind: str = "",
) -> dict[str, Any]:
    """Bind one host's immutable log and binaries to a signed lab receipt."""
    plan = _load(plan_path); secret = _token(network_session_token_file)
    if plan.get("schema") != PLAN_SCHEMA or not _plan_integrity(plan, secret):
        raise ValueError("Distributed network plan is missing or invalid.")
    if hashlib.sha256(secret).hexdigest() != plan.get("token_sha256"):
        raise ValueError("Network session token does not match the plan.")
    package = Path(package_directory).expanduser().resolve()
    default_windows_player = package / "TCPlayer.exe"
    default_portable_player = package / "TCPlayer"
    player = (
        Path(player_executable).expanduser().resolve() if player_executable is not None
        else default_windows_player if default_windows_player.is_file() else default_portable_player
    )
    scene = (
        Path(scene_path).expanduser().resolve() if scene_path is not None
        else package / "Content" / "main.tcruntime"
    )
    log = Path(log_path).expanduser().resolve()
    if not player.is_file() or not scene.is_file() or not log.is_file():
        raise FileNotFoundError("Host receipt requires the player, scene, and captured stdout log.")
    selected_role = str(role).strip().casefold(); selected_host = str(host_id).strip()
    if selected_role == "server":
        expected = dict(plan.get("server") or {})
        expected_host = str(expected.get("host_id") or "")
        expected_client = ""
    elif selected_role == "client":
        match = next((dict(row) for row in plan.get("clients") or () if str(row.get("client_id") or "") == str(client_id)), None)
        if match is None:
            raise ValueError(f"Client ID is absent from the distributed plan: {client_id}")
        expected = match
        expected_host, expected_client = str(match.get("host_id") or ""), str(match.get("client_id") or "")
    else:
        raise ValueError("Host receipt role must be server or client.")
    if selected_host != expected_host:
        raise ValueError(f"Host ID does not match the plan for {selected_role}: {selected_host}")
    selected_platform = _platform_name(platform_name or expected.get("platform") or "windows")
    selected_kind = _host_kind(host_kind or expected.get("host_kind") or "physical")
    if selected_platform != _platform_name(expected.get("platform") or "windows"):
        raise ValueError("Host platform does not match the distributed plan.")
    if selected_kind != _host_kind(expected.get("host_kind") or "physical"):
        raise ValueError("Host kind does not match the distributed plan.")
    if selected_platform != _local_platform_name():
        raise ValueError(
            "Host receipts must be generated on the platform they attest; "
            f"selected {selected_platform}, collector {_local_platform_name()}."
        )
    fingerprint = _machine_fingerprint().strip().casefold()
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ValueError("machine_fingerprint must be a 64-character hexadecimal digest.")
    output = Path(output_path).expanduser().resolve(); output.parent.mkdir(parents=True, exist_ok=True)
    captured_log = output.with_suffix(".stdout.log")
    if log != captured_log:
        captured_log.write_bytes(log.read_bytes())
    core = {
        "schema": HOST_RECEIPT_SCHEMA, "plan_id": str(plan.get("plan_id") or ""),
        "host_id": selected_host, "machine_fingerprint": fingerprint,
        "platform": selected_platform, "host_kind": selected_kind,
        "network_protocol": str(plan.get("network_protocol") or "TCRN5+hmac-sha256"),
        "role": selected_role, "client_id": expected_client, "exit_code": int(exit_code),
        "player_file": player.name, "player_sha256": _sha256(player),
        "scene_sha256": _sha256(scene),
        "log_file": captured_log.name, "log_sha256": _sha256(captured_log),
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }
    signed = {**core, "signature": hmac.new(secret, _canonical(core), hashlib.sha256).hexdigest()}
    output.write_text(json.dumps(signed, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**signed, "receipt_path": str(output)}


def execute_distributed_network_host_plan(
    plan_path: str | Path,
    package_directory: str | Path,
    output_directory: str | Path,
    *,
    network_session_token_file: str | Path,
    host_id: str,
    role: str,
    client_id: str = "",
    player_executable: str | Path | None = None,
    scene_path: str | Path | None = None,
    platform_name: str = "",
    host_kind: str = "",
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Run this host's signed plan entry and capture a machine-bound receipt."""
    plan = _load(plan_path)
    secret = _token(network_session_token_file)
    if plan.get("schema") != PLAN_SCHEMA or not _plan_integrity(plan, secret):
        raise ValueError("Distributed network plan is missing, unsigned, or invalid.")
    if hashlib.sha256(secret).hexdigest() != plan.get("token_sha256"):
        raise ValueError("Network session token does not match the plan.")

    selected_role = str(role or "").strip().casefold()
    selected_host = str(host_id or "").strip()
    if selected_role == "server":
        expected = dict(plan.get("server") or {})
        planned_command = list(plan.get("server_command") or ())
        expected_client = ""
        stdout_name = str(plan.get("server_stdout_file") or "server.stdout.log")
    elif selected_role == "client":
        expected = next(
            (dict(row) for row in plan.get("clients") or ()
             if str(row.get("client_id") or "") == str(client_id or "")),
            {},
        )
        if not expected:
            raise ValueError(f"Client ID is absent from the distributed plan: {client_id}")
        planned_command = list(expected.get("command") or ())
        expected_client = str(expected.get("client_id") or "")
        stdout_name = str(expected.get("stdout_file") or f"{expected_client}.stdout.log")
    else:
        raise ValueError("Host execution role must be server or client.")
    if selected_host != str(expected.get("host_id") or ""):
        raise ValueError(f"Host ID does not match the plan for {selected_role}: {selected_host}")

    selected_platform = _platform_name(platform_name or expected.get("platform") or "windows")
    selected_kind = _host_kind(host_kind or expected.get("host_kind") or "physical")
    if selected_platform != _platform_name(expected.get("platform") or "windows"):
        raise ValueError("Host platform does not match the distributed plan.")
    if selected_kind != _host_kind(expected.get("host_kind") or "physical"):
        raise ValueError("Host kind does not match the distributed plan.")
    if selected_platform != _local_platform_name():
        raise ValueError(
            "Host plans must run on the platform they attest; "
            f"selected {selected_platform}, runner {_local_platform_name()}."
        )

    package = Path(package_directory).expanduser().resolve()
    default_player = package / ("TCPlayer.exe" if selected_platform == "windows" else "TCPlayer")
    player = (
        Path(player_executable).expanduser().resolve()
        if player_executable is not None else default_player
    )
    scene = (
        Path(scene_path).expanduser().resolve()
        if scene_path is not None else package / "Content" / "main.tcruntime"
    )
    if not player.is_file() or not scene.is_file():
        raise FileNotFoundError("Host execution requires the packaged player and runtime scene.")
    if _sha256(scene) != str(plan.get("scene_sha256") or ""):
        raise ValueError("The local runtime scene does not match the signed distributed plan.")
    if selected_role == "server" and _sha256(player) != str(plan.get("player_sha256") or ""):
        raise ValueError("The server player executable does not match the signed distributed plan.")
    if len(planned_command) < 2 or any(
        not isinstance(value, str) or "\0" in value for value in planned_command
    ):
        raise ValueError("The signed host command is missing or invalid.")

    # Never execute the command path supplied as plan display metadata. The
    # runner selects the explicitly resolved package binary and passes an argv
    # list directly, so shell syntax in a plan cannot select another program.
    command = [str(player), *planned_command[1:]]
    for flag, replacement in (
        ("--scene", str(scene)),
        ("--network-session-token-file", str(Path(network_session_token_file).expanduser().resolve())),
    ):
        try:
            index = command.index(flag)
        except ValueError as exc:
            raise ValueError(f"The signed host command is missing required flag: {flag}") from exc
        if index + 1 >= len(command):
            raise ValueError(f"The signed host command has no value for: {flag}")
        command[index + 1] = replacement

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", expected_client or selected_role).strip("._") or "host"
    log_path = output / Path(stdout_name).name
    stderr_path = output / f"{safe_stem}.stderr.log"
    receipt_path = output / f"{safe_stem}.receipt.json"
    duration = max(10.0, float(plan.get("soak_seconds") or 10.0))
    timeout = max(duration + 30.0, float(timeout_seconds)) if timeout_seconds is not None else duration + 30.0
    timed_out = False
    try:
        completed = subprocess.run(
            command, cwd=package, capture_output=True, text=True,
            timeout=timeout, check=False,
        )
        stdout, stderr, exit_code = completed.stdout or "", completed.stderr or "", int(completed.returncode)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
        exit_code = -1
    log_path.write_text(stdout, encoding="utf-8")
    stderr_path.write_text(stderr, encoding="utf-8")
    receipt = create_distributed_network_host_receipt(
        plan_path, package, log_path, receipt_path,
        network_session_token_file=network_session_token_file,
        host_id=selected_host, role=selected_role, client_id=expected_client,
        exit_code=exit_code, player_executable=player, scene_path=scene,
        platform_name=selected_platform, host_kind=selected_kind,
    )
    return {
        "schema": "tech_connector.distributed_network_host_execution.v1",
        "status": "passed" if exit_code == 0 and not timed_out else "failed",
        "host_id": selected_host, "role": selected_role, "client_id": expected_client,
        "platform": selected_platform, "host_kind": selected_kind,
        "exit_code": exit_code, "timed_out": timed_out,
        "command": command, "stdout_path": str(log_path), "stderr_path": str(stderr_path),
        "receipt": receipt, "receipt_path": receipt["receipt_path"],
    }


def _passed_artifact(path: str | Path, schema: str) -> bool:
    row = _load(path)
    return row.get("schema") == schema and row.get("status") == "passed"


def qualify_distributed_network_receipts(
    plan_path: str | Path,
    host_receipt_paths: Sequence[str | Path],
    output_directory: str | Path,
    *,
    network_session_token_file: str | Path,
    impaired_transport_qualification: str | Path,
    reconnect_qualification: str | Path,
    session_travel_qualification: str | Path,
    session_continuity_qualification: str | Path,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Verify signed multi-host logs and emit runtime/production parity receipts."""
    plan = _load(plan_path); secret = _token(network_session_token_file)
    if (plan.get("schema") != PLAN_SCHEMA or not _plan_integrity(plan, secret)
            or hashlib.sha256(secret).hexdigest() != plan.get("token_sha256")):
        raise ValueError("Distributed plan or network session token is invalid.")
    receipts: list[dict[str, Any]] = []
    signatures_valid = logs_valid = scenes_match = True
    server_binary_match = binaries_identified = topology_metadata_valid = True
    expected_server = dict(plan.get("server") or {})
    expected_clients_by_id = {
        str(row.get("client_id") or ""): dict(row) for row in plan.get("clients") or ()
    }
    for path in host_receipt_paths:
        receipt_file = Path(path).expanduser().resolve()
        row = _load(receipt_file); signature = str(row.pop("signature", ""))
        signatures_valid &= row.get("schema") == HOST_RECEIPT_SCHEMA and hmac.compare_digest(
            signature, hmac.new(secret, _canonical(row), hashlib.sha256).hexdigest(),
        )
        log_name = str(row.get("log_file") or "")
        log = receipt_file.parent / log_name if Path(log_name).name == log_name else Path()
        logs_valid &= log.is_file() and _sha256(log) == row.get("log_sha256")
        scenes_match &= row.get("scene_sha256") == plan.get("scene_sha256")
        binaries_identified &= bool(re.fullmatch(r"[0-9a-f]{64}", str(row.get("player_sha256") or "")))
        if row.get("role") == "server":
            server_binary_match &= row.get("player_sha256") == plan.get("player_sha256")
            expected = expected_server
        else:
            expected = expected_clients_by_id.get(str(row.get("client_id") or ""), {})
        try:
            topology_metadata_valid &= (
                str(row.get("host_id") or "") == str(expected.get("host_id") or "")
                and _platform_name(row.get("platform")) == _platform_name(expected.get("platform") or "windows")
                and _host_kind(row.get("host_kind")) == _host_kind(expected.get("host_kind") or "physical")
                and str(row.get("network_protocol") or "") == str(plan.get("network_protocol") or "")
            )
        except ValueError:
            topology_metadata_valid = False
        row["signature"] = signature; row["receipt_path"] = str(receipt_file)
        row["_resolved_log_path"] = str(log)
        receipts.append(row)
    expected_clients = {str(row.get("client_id") or "") for row in plan.get("clients") or ()}
    server_rows = [row for row in receipts if row.get("role") == "server"]
    client_rows = [row for row in receipts if row.get("role") == "client"]
    observed_clients = {str(row.get("client_id") or "") for row in client_rows}
    machine_ids = {str(row.get("machine_fingerprint") or "") for row in receipts if row.get("machine_fingerprint")}
    physical_machine_ids = {
        str(row.get("machine_fingerprint") or "") for row in receipts
        if row.get("machine_fingerprint") and row.get("host_kind") == "physical"
    }
    platforms = {str(row.get("platform") or "") for row in receipts if row.get("platform")}
    all_hosts_physical = bool(receipts) and all(row.get("host_kind") == "physical" for row in receipts)
    log_text = {
        str(row.get("client_id") or row.get("role")): Path(str(row["_resolved_log_path"])).read_text(encoding="utf-8", errors="replace")
        if Path(str(row.get("_resolved_log_path") or "")).is_file() else ""
        for row in receipts
    }
    server_text = log_text.get("server", "")
    server_hash = int((re.search(r"replicated_state_hash=(\d+)", server_text) or [None, "0"])[1])
    rpc = re.search(
        r"rpc_requests=(\d+) rpc_accepted=(\d+) rpc_duplicate_rejected=(\d+) "
        r"rpc_unauthorized_rejected=(\d+) rpc_unowned_rejected=(\d+)", server_text,
    )
    rpc_values = tuple(int(value) for value in rpc.groups()) if rpc else (0, 0, 0, 0, 0)
    client_observations = []
    for row in client_rows:
        text = log_text.get(str(row.get("client_id") or ""), "")
        status = re.search(r"TC_ROOT_MOTION_CLIENT_OK packets=(\d+) corrections=(\d+) latest_frame=(\d+)", text)
        state = re.search(r"replicated_state_hash=(\d+)", text)
        client_observations.append({
            "client_id": row.get("client_id"), "packets": int(status.group(1)) if status else 0,
            "corrections": int(status.group(2)) if status else 0,
            "latest_frame": int(status.group(3)) if status else -1,
            "state_hash": int(state.group(1)) if state else 0,
            "authenticated": "authenticated=1" in text and "auth_rejected=0" in text,
            "soak_complete": "TC_SOAK_COMPLETE" in text,
        })
    supplement_checks = {
        "adverse_network": _passed_artifact(impaired_transport_qualification, "tech_connector.packaged_impaired_transport.v1"),
        "reconnect": _passed_artifact(reconnect_qualification, "tech_connector.packaged_client_reconnect.v1"),
        "session_travel": _passed_artifact(session_travel_qualification, "tech_connector.packaged_session_travel.v1"),
        "session_continuity": _passed_artifact(
            session_continuity_qualification,
            "tech_connector.multiplayer_session_continuity_qualification.v1",
        ),
    }
    base_checks = {
        "signed_receipts": bool(receipts) and signatures_valid,
        "complete_topology": len(server_rows) == 1 and observed_clients == expected_clients,
        "topology_metadata_matches_plan": topology_metadata_valid,
        "cross_machine_physical": all_hosts_physical and len(physical_machine_ids) >= 2,
        "logs_content_bound": logs_valid,
        "platform_binaries_identified": binaries_identified,
        "server_binary_matches_plan": server_binary_match,
        "identical_scene_across_platforms": scenes_match,
        "protocol_compatible_across_platforms": bool(receipts) and all(
            row.get("network_protocol") == "TCRN5+hmac-sha256" for row in receipts
        ),
        "clean_exits": bool(receipts) and all(int(row.get("exit_code", -1)) == 0 for row in receipts),
        "authenticated": "authenticated=1" in server_text and "auth_rejected=0" in server_text and all(row["authenticated"] for row in client_observations),
        "authority_and_reconciliation": bool(client_observations) and all(row["packets"] > 0 and row["corrections"] > 0 for row in client_observations),
        "state_convergence": server_hash != 0 and all(row["state_hash"] == server_hash for row in client_observations),
        "ownership_replay_and_auth_rejection": rpc_values[1] >= len(client_rows) and all(value >= len(client_rows) for value in rpc_values[2:5]),
        "wall_clock_soak": "TC_SOAK_COMPLETE" in server_text and all(row["soak_complete"] for row in client_observations),
    }
    runtime_checks = {**base_checks, **supplement_checks}
    production_checks = {
        **base_checks,
        "eight_clients": len(client_rows) >= 8,
        "long_running_soak": float(plan.get("soak_seconds") or 0.0) >= 60.0,
        **supplement_checks,
    }
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    captured_root = output / "inputs"
    captured_artifacts: list[str] = []
    captured_hashes: dict[str, str] = {}

    def capture(source: str | Path, relative: str) -> None:
        unresolved = Path(source).expanduser()
        if unresolved.is_symlink():
            return
        candidate = unresolved.resolve()
        if not candidate.is_file():
            return
        destination = captured_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if candidate != destination:
            shutil.copy2(candidate, destination)
        captured_artifacts.append(str(destination))
        captured_hashes[str(destination)] = _sha256(destination)

    capture(plan_path, "plan/distributed_network_plan.json")
    for index, row in enumerate(receipts, start=1):
        stem = re.sub(
            r"[^A-Za-z0-9_.-]+", "_",
            str(row.get("client_id") or row.get("role") or f"host-{index}"),
        ).strip("._") or f"host-{index}"
        host_folder = f"hosts/{index:02d}-{stem}"
        capture(row["receipt_path"], f"{host_folder}/{Path(row['receipt_path']).name}")
        capture(row["_resolved_log_path"], f"{host_folder}/{Path(row['_resolved_log_path']).name}")
    for label, source in (
        ("impaired_transport", impaired_transport_qualification),
        ("client_reconnect", reconnect_qualification),
        ("session_travel", session_travel_qualification),
        ("session_continuity", session_continuity_qualification),
    ):
        capture(source, f"supplements/{label}.json")

    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "distributed_network_qualification.json"
    report = {
        "schema": REPORT_SCHEMA, "status": "passed" if all(runtime_checks.values()) else "failed",
        "verified_at": verified_at, "plan_id": plan.get("plan_id"),
        "runtime_checks": runtime_checks, "production_checks": production_checks,
        "machine_count": len(machine_ids), "physical_machine_count": len(physical_machine_ids),
        "platform_count": len(platforms), "platforms": sorted(platforms),
        "client_count": len(client_rows),
        "client_observations": client_observations, "rpc": {
            "requests": rpc_values[0], "accepted": rpc_values[1], "duplicate_rejected": rpc_values[2],
            "unauthorized_rejected": rpc_values[3], "unowned_rejected": rpc_values[4],
        },
        "artifacts": captured_artifacts,
        "artifact_sha256": captured_hashes,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    evidence = {}
    for gate_id, checks, benchmark in (
        ("runtime.networking", runtime_checks, "unreal-5.8-cross-machine-network-runtime-v1"),
        ("production.network_scale", production_checks, "unreal-5.8-cross-machine-network-scale-v1"),
    ):
        gate_report_path = output / f"{gate_id}.qualification.json"
        metrics = {"machine_count": len(machine_ids),
                   "physical_machine_count": len(physical_machine_ids),
                   "platform_count": len(platforms), "client_count": len(client_rows),
                   "soak_seconds": plan.get("soak_seconds")}
        gate_report = {
            "schema": "tech_connector.distributed_network_gate_qualification.v1",
            "gate_id": gate_id, "status": "passed" if all(checks.values()) else "failed",
            "unreal_reference": str(unreal_reference), "benchmark_id": benchmark,
            "verified_at": verified_at, "checks": checks,
            "failed_checks": [name for name, value in checks.items() if not value],
            "metrics": metrics, "distributed_report": str(report_path),
            "artifacts": captured_artifacts, "artifact_sha256": captured_hashes,
        }
        gate_report_path.write_text(
            json.dumps(gate_report, indent=2, sort_keys=True) + "\n", encoding="utf-8",
        )
        receipt = {
            "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": gate_id,
            "status": gate_report["status"],
            "unreal_reference": str(unreal_reference), "benchmark_id": benchmark,
            "verified_at": verified_at,
            "metrics": metrics,
            "artifacts": [str(gate_report_path), str(report_path), *captured_artifacts],
        }
        path = output / f"{gate_id}.json"
        path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        evidence[gate_id] = {**receipt, "receipt_path": str(path)}
    return {**report, "report_path": str(report_path), "evidence": evidence}


__all__ = [
    "HOST_RECEIPT_SCHEMA", "PLAN_SCHEMA", "REPORT_SCHEMA",
    "create_distributed_network_host_receipt", "create_distributed_network_plan",
    "execute_distributed_network_host_plan", "qualify_distributed_network_receipts",
]
