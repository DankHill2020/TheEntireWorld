"""Executable Windows-to-Android packaged-network qualification.

This gate intentionally records emulator evidence separately from physical-host
distributed qualification.  It proves protocol and binary portability without
claiming production network scale.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import secrets
import shlex
import subprocess
import time
from typing import Any

from tech_connector.game_engine.integration.playable_project_qualification_service import (
    native_player_binary_provenance,
)


SCHEMA = "tech_connector.cross_platform_network_qualification.v1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _marker(text: str, prefix: str) -> dict[str, Any]:
    line = next((row.strip() for row in text.splitlines() if row.strip().startswith(prefix)), "")
    if not line:
        return {}
    values: dict[str, Any] = {}
    for token in shlex.split(line)[1:]:
        if "=" not in token:
            continue
        name, raw = token.split("=", 1)
        try:
            values[name] = int(raw)
            continue
        except ValueError:
            pass
        try:
            values[name] = float(raw)
            continue
        except ValueError:
            values[name] = raw
    return values


def _run(command: list[str], *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=timeout)
    if completed.returncode:
        diagnostic = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
        raise RuntimeError(f"Command failed ({completed.returncode}): {' '.join(command[:3])}\n{diagnostic[-6000:]}")
    return completed


def qualify_windows_android_network(
    *,
    source_root: str | Path,
    windows_player: str | Path,
    android_player: str | Path,
    android_runtime_library: str | Path,
    content_directory: str | Path,
    adb_executable: str | Path,
    output_directory: str | Path,
    device_serial: str = "emulator-5554",
    frames: int = 300,
    pacing_ms: int = 10,
    minimum_delivery_ratio: float = 0.7,
    forwarded_host_port: int = 48000,
    android_client_port: int = 48001,
) -> dict[str, Any]:
    """Run authenticated replication between Windows and an Android emulator."""

    source = Path(source_root).expanduser().resolve()
    windows = Path(windows_player).expanduser().resolve()
    android = Path(android_player).expanduser().resolve()
    runtime_library = Path(android_runtime_library).expanduser().resolve()
    content = Path(content_directory).expanduser().resolve()
    scene = content / "main.tcruntime"
    adb = Path(adb_executable).expanduser().resolve()
    required = (windows, android, runtime_library, scene, adb)
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Cross-platform network qualification is missing: " + ", ".join(missing))
    provenance = native_player_binary_provenance(source, windows)
    if not provenance.get("valid"):
        raise ValueError(
            "Cross-platform network qualification requires a current-source Windows player: "
            + ", ".join(str(value) for value in provenance.get("gates") or ())
        )
    selected_frames = max(120, int(frames))
    delivery_ratio = float(minimum_delivery_ratio)
    if not 0.1 <= delivery_ratio <= 1.0:
        raise ValueError("minimum_delivery_ratio must be between 0.1 and 1.0")
    for port in (forwarded_host_port, android_client_port):
        if not 1024 <= int(port) <= 65535:
            raise ValueError("Network qualification ports must be between 1024 and 65535")

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    token = output / "session.token"
    token.write_text(secrets.token_hex(24), encoding="ascii")
    adb_base = [str(adb), "-s", str(device_serial)]
    devices = _run([str(adb), "devices", "-l"]).stdout
    if not any(row.startswith(f"{device_serial} ") and " device " in f" {row} " for row in devices.splitlines()):
        raise RuntimeError(f"Android device is not ready: {device_serial}")
    emulator = _run([*adb_base, "shell", "getprop", "ro.kernel.qemu"]).stdout.strip() == "1"
    if not emulator:
        raise RuntimeError("This supplemental gate requires an Android emulator; physical devices use the device gate.")

    remote = "/data/local/tmp/tc_cross_platform_network"
    _run([*adb_base, "shell", f"rm -rf {remote}; mkdir -p {remote}/Assets"])
    for source, target in (
        (android, f"{remote}/tc_player"),
        (runtime_library, f"{remote}/libtc_graph_runtime.so"),
        (scene, f"{remote}/main.tcruntime"),
        (token, f"{remote}/session.token"),
    ):
        _run([*adb_base, "push", str(source), target], timeout=120.0)
    assets = content / "Assets"
    if assets.is_dir():
        _run([*adb_base, "push", str(assets) + "/.", f"{remote}/Assets/"], timeout=180.0)
    _run([*adb_base, "shell", "chmod", "700", f"{remote}/tc_player"])
    subprocess.run(
        [*adb_base, "emu", "redir", "del", f"udp:{forwarded_host_port}"],
        capture_output=True, text=True, check=False, timeout=10.0,
    )
    redirection = _run([*adb_base, "emu", "redir", "add", f"udp:{forwarded_host_port}:{android_client_port}"])
    if "OK" not in redirection.stdout:
        raise RuntimeError("Android emulator did not accept the UDP forwarding rule.")

    common = [
        "--headless", "--frames", str(selected_frames),
        "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
        "--replicate-variable", "Network.probe_value",
        "--allow-client-variable-add", "Network.probe_value",
        "--client-owned-entity", "Player",
    ]
    remote_command = " ".join((
        f"cd {remote}; export LD_LIBRARY_PATH=.; ./tc_player",
        *(shlex.quote(value) for value in common),
        "--scene main.tcruntime",
        "--network-session-token-file session.token",
        "--network-minimum-delivery-ratio", str(delivery_ratio),
        "--root-motion-bind-address 0.0.0.0",
        "--root-motion-client-port", str(android_client_port),
    ))
    client = subprocess.Popen(
        [*adb_base, "shell", remote_command], stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
    )
    time.sleep(0.2)
    server_command = [
        str(windows), *common, "--scene", str(scene),
        "--network-session-token-file", str(token),
        "--root-motion-server-client-endpoint",
        "127.0.0.1", str(forwarded_host_port), "Player",
    ]
    server = subprocess.Popen(
        server_command, cwd=windows.parent, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
    )
    timeout = max(30.0, selected_frames * max(1, int(pacing_ms)) / 1000.0 + 20.0)
    try:
        server_stdout, server_stderr = server.communicate(timeout=timeout)
        client_stdout, client_stderr = client.communicate(timeout=timeout)
    finally:
        for process in (server, client):
            if process.poll() is None:
                process.kill()
    server_summary = _marker(server_stdout, "TC_ROOT_MOTION_SERVER_OK")
    client_summary = _marker(client_stdout, "TC_ROOT_MOTION_CLIENT_OK")
    minimum_packets = int(selected_frames * delivery_ratio)
    checks = {
        "windows_process_clean": server.returncode == 0 and not server_stderr.strip(),
        "android_process_clean": client.returncode == 0 and not client_stderr.strip(),
        "authenticated_transport": server_summary.get("authenticated") == 1 and client_summary.get("authenticated") == 1,
        "authentication_clean": server_summary.get("auth_rejected") == 0 and client_summary.get("auth_rejected") == 0,
        "delivery_threshold_met": int(client_summary.get("packets", 0)) >= minimum_packets,
        "prediction_reconciled": int(client_summary.get("corrections", 0)) > 0,
        "reliable_rpc_acknowledged": int(client_summary.get("rpc_acknowledgements", 0)) >= 1,
        "authorized_rpc_applied_once": int(server_summary.get("rpc_accepted", 0)) == 1,
        "duplicate_rpc_rejected": int(server_summary.get("rpc_duplicate_rejected", 0)) >= 1,
        "unauthorized_rpc_rejected": int(server_summary.get("rpc_unauthorized_rejected", 0)) >= 1,
        "unowned_rpc_rejected": int(server_summary.get("rpc_unowned_rejected", 0)) >= 1,
        "replicated_state_converged": bool(server_summary.get("replicated_state_hash")) and
            server_summary.get("replicated_state_hash") == client_summary.get("replicated_state_hash"),
    }
    passed = all(checks.values())
    report_path = output / "cross_platform_network_qualification.json"
    report = {
        "schema": SCHEMA,
        "status": "passed_emulator" if passed else "failed",
        "scope": "windows_host_to_android_emulator_udp",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(source),
        "native_source_sha256": str(provenance.get("native_source_sha256") or ""),
        "checks": checks,
        "configuration": {
            "device_serial": device_serial, "frames": selected_frames,
            "pacing_ms": max(1, int(pacing_ms)),
            "minimum_delivery_ratio": delivery_ratio,
            "forwarded_host_port": int(forwarded_host_port),
            "android_client_port": int(android_client_port),
        },
        "artifacts": {
            "windows_player": str(windows), "windows_player_sha256": _sha256(windows),
            "android_player": str(android), "android_player_sha256": _sha256(android),
            "android_runtime_library": str(runtime_library),
            "android_runtime_library_sha256": _sha256(runtime_library),
            "scene": str(scene), "scene_sha256": _sha256(scene),
        },
        "server": {"returncode": server.returncode, "summary": server_summary,
                   "stdout": server_stdout, "stderr": server_stderr},
        "client": {"returncode": client.returncode, "summary": client_summary,
                   "stdout": client_stdout, "stderr": client_stderr},
        "production_parity_claimed": False,
        "remaining_external_evidence": [
            "two or more physical machines", "internet and NAT paths",
            "production dedicated-server fleet scale",
        ],
        "report": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def validate_cross_platform_network_qualification(
    report_path: str | Path, *, source_root: str | Path,
    max_age_seconds: float = 7 * 24 * 60 * 60,
) -> dict[str, Any]:
    """Reject stale, edited, incomplete, or source-mismatched emulator evidence."""

    path = Path(report_path).expanduser().resolve()
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"valid": False, "gates": ["report"]}
    gates: list[str] = []
    if report.get("schema") != SCHEMA:
        gates.append("schema")
    if report.get("status") != "passed_emulator":
        gates.append("status")
    checks = dict(report.get("checks") or {})
    if not checks or not all(value is True for value in checks.values()):
        gates.append("checks")
    try:
        verified = datetime.fromisoformat(str(report.get("verified_at") or "").replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - verified.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        age = float("inf")
    if age < 0.0 or age > max(0.0, float(max_age_seconds)):
        gates.append("freshness")
    artifacts = dict(report.get("artifacts") or {})
    for name in ("windows_player", "android_player", "android_runtime_library", "scene"):
        artifact = Path(str(artifacts.get(name) or ""))
        expected = str(artifacts.get(f"{name}_sha256") or "")
        if not artifact.is_file() or not expected or _sha256(artifact) != expected:
            gates.append(f"artifact:{name}")
    source = Path(source_root).expanduser().resolve()
    windows = Path(str(artifacts.get("windows_player") or ""))
    provenance = native_player_binary_provenance(source, windows)
    if not provenance.get("valid") or (
        str(report.get("native_source_sha256") or "") !=
        str(provenance.get("native_source_sha256") or "")
    ):
        gates.append("source_provenance")
    return {"valid": not gates, "gates": sorted(set(gates)), "age_seconds": age}


__all__ = [
    "SCHEMA", "qualify_windows_android_network",
    "validate_cross_platform_network_qualification",
]
