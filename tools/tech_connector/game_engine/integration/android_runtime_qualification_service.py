"""Execute an adb-pushable Tech Connector runtime and preserve truthful device evidence."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from time import time_ns
from typing import Any, Mapping, Sequence

from PIL import Image, ImageStat


SCHEMA = "tech_connector.android_runtime_qualification.v1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(
    command: Sequence[str], *, timeout: float, cwd: Path | None = None,
) -> dict[str, Any]:
    completed = subprocess.run(
        [str(value) for value in command], cwd=cwd, capture_output=True, text=True,
        timeout=max(1.0, float(timeout)), check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    return {
        "command": [str(value) for value in command], "returncode": completed.returncode,
        "stdout": completed.stdout, "stderr": completed.stderr,
    }


def _adb(adb: Path, serial: str, *arguments: str) -> list[str]:
    command = [str(adb)]
    if serial:
        command.extend(("-s", serial))
    command.extend(arguments)
    return command


def _property(adb: Path, serial: str, name: str, *, timeout: float) -> str:
    result = _run(_adb(adb, serial, "shell", "getprop", name), timeout=timeout)
    return result["stdout"].strip() if result["returncode"] == 0 else ""


def _screenshot_metrics(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with Image.open(path) as image:
            width, height = image.size
            luminance = image.convert("RGB").resize((160, 160)).convert("L")
            statistics = ImageStat.Stat(luminance)
            histogram = luminance.histogram()
    except (OSError, ValueError):
        return {}
    return {
        "width": width, "height": height,
        "luminance_mean": float(statistics.mean[0]),
        "luminance_stddev": float(statistics.stddev[0]),
        "populated_luminance_bins": sum(value > 0 for value in histogram),
    }


def qualify_android_headless_runtime(
    package_directory: str | Path,
    output_directory: str | Path,
    *,
    adb_executable: str | Path = "adb",
    serial: str = "",
    frames: int = 120,
    timeout_seconds: float = 180.0,
    clean_remote: bool = True,
) -> dict[str, Any]:
    """Run a content-bound native bundle in Android without implying APK or hardware parity."""

    package = Path(package_directory).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    adb = Path(adb_executable).expanduser()
    if not adb.is_absolute():
        from shutil import which
        resolved = which(str(adb))
        if resolved:
            adb = Path(resolved)
    player = package / "TCPlayer"
    manifest = package / "Content" / "main.tcruntime"
    library = package / "libtc_graph_runtime.so"
    build_path = package / "TC_PLAYER_BUILD.json"
    try:
        build = json.loads(build_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        build = {}
    build_validation = dict(build.get("validation") or {}) if isinstance(build, Mapping) else {}
    requested_serial = str(serial or "").strip()
    discovered = _run(_adb(adb, requested_serial, "get-state"), timeout=30.0)
    effective_serial = requested_serial
    if not effective_serial:
        devices = _run([str(adb), "devices"], timeout=30.0)
        rows = [line.split()[0] for line in devices["stdout"].splitlines()[1:] if line.strip().endswith("device")]
        if len(rows) == 1:
            effective_serial = rows[0]
            discovered = _run(_adb(adb, effective_serial, "get-state"), timeout=30.0)

    properties = {
        name: _property(adb, effective_serial, name, timeout=30.0)
        for name in (
            "sys.boot_completed", "ro.product.cpu.abi", "ro.product.cpu.abilist",
            "ro.build.version.release", "ro.build.version.sdk", "ro.product.manufacturer",
            "ro.product.model", "ro.product.device", "ro.kernel.qemu",
        )
    } if discovered["returncode"] == 0 else {}
    is_emulator = (
        properties.get("ro.kernel.qemu") == "1"
        or effective_serial.startswith("emulator-")
        or "sdk_gphone" in properties.get("ro.product.model", "").casefold()
    )
    remote = f"/data/local/tmp/tech_connector_qualification_{time_ns()}"
    launch: dict[str, Any] = {"returncode": -1, "stdout": "", "stderr": "not_run"}
    remote_hashes: dict[str, str] = {}
    transport: list[dict[str, Any]] = []
    if discovered["returncode"] == 0 and all(path.is_file() for path in (player, manifest, library)):
        transport.append(_run(_adb(adb, effective_serial, "shell", "mkdir", "-p", remote), timeout=30.0))
        transport.append(_run(_adb(adb, effective_serial, "push", str(package) + os.sep + ".", remote + "/"), timeout=timeout_seconds))
        transport.append(_run(_adb(
            adb, effective_serial, "shell", "chmod", "755",
            remote + "/TCPlayer", remote + "/PlayAndroid.sh",
        ), timeout=30.0))
        for name, local in (("player", player), ("manifest", manifest), ("runtime_library", library)):
            result = _run(_adb(adb, effective_serial, "shell", "sha256sum", remote + "/" + (
                "Content/main.tcruntime" if name == "manifest" else local.name
            )), timeout=30.0)
            remote_hashes[name] = result["stdout"].split()[0] if result["returncode"] == 0 and result["stdout"].split() else ""
        launch = _run(_adb(
            adb, effective_serial, "shell",
            f"cd {remote} && ./PlayAndroid.sh --frames {max(2, int(frames))} --trace-graph",
        ), timeout=timeout_seconds)
        if clean_remote:
            transport.append(_run(_adb(adb, effective_serial, "shell", "rm", "-rf", remote), timeout=30.0))

    local_hashes = {
        "player": _sha256(player) if player.is_file() else "",
        "manifest": _sha256(manifest) if manifest.is_file() else "",
        "runtime_library": _sha256(library) if library.is_file() else "",
    }
    runtime_match = re.search(r"TC_PLAYER_OK frames=(\d+) entities=(\d+) events=(\d+)", launch["stdout"])
    traced_graph_operations = {
        (match.group(1), match.group(2))
        for line in launch["stdout"].splitlines()
        if (match := re.fullmatch(r"OK\s+(\S+)\s+(\S+)", line.strip()))
    }
    expected_graph_operations = int(build.get("graph_operations") or 0) if isinstance(build, Mapping) else 0
    abi = str(build.get("abi") or "") if isinstance(build, Mapping) else ""
    device_abis = {value.strip() for value in properties.get("ro.product.cpu.abilist", "").split(",") if value.strip()}
    if properties.get("ro.product.cpu.abi"):
        device_abis.add(properties["ro.product.cpu.abi"])
    checks = {
        "adb_connected": discovered["returncode"] == 0 and discovered["stdout"].strip() == "device",
        "android_boot_completed": properties.get("sys.boot_completed") == "1",
        "android_bundle_metadata": build.get("schema") == "tech_connector.android_headless_player_build.v1",
        "build_only_validation_passed": build_validation.get("status") == "passed_build_only",
        "headless_limit_preserved": build.get("headless_only") is True and build.get("installable_package") is False,
        "abi_compatible": bool(abi and abi in device_abis),
        "transport_completed": len(transport) >= 3 and all(row["returncode"] == 0 for row in transport[:3]),
        "content_hashes_match": bool(local_hashes) and local_hashes == remote_hashes,
        "runtime_clean_exit": launch["returncode"] == 0,
        "runtime_completed_requested_frames": bool(runtime_match and int(runtime_match.group(1)) == max(2, int(frames))),
        "gameplay_graph_executed": (
            expected_graph_operations > 0
            and len(traced_graph_operations) >= expected_graph_operations
        ),
        "clean_runtime_stderr": not launch["stderr"].strip(),
    }
    passed = all(checks.values())
    report_path = output / "android_runtime_qualification.json"
    log_path = output / "android_runtime.stdout.log"
    error_path = output / "android_runtime.stderr.log"
    log_path.write_text(launch["stdout"], encoding="utf-8")
    error_path.write_text(launch["stderr"], encoding="utf-8")
    report = {
        "schema": SCHEMA,
        "status": ("passed_emulator" if is_emulator else "passed_hardware_headless") if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks, "failed_checks": [name for name, value in checks.items() if not value],
        "device": {"serial": effective_serial, "kind": "emulator" if is_emulator else "hardware", **properties},
        "package": {"path": str(package), "abi": abi, "api_level": build.get("api_level"), "hashes": local_hashes},
        "remote_hashes": remote_hashes,
        "runtime": {
            "returncode": launch["returncode"],
            "frames": int(runtime_match.group(1)) if runtime_match else 0,
            "entities": int(runtime_match.group(2)) if runtime_match else 0,
            "events": int(runtime_match.group(3)) if runtime_match else 0,
            "expected_graph_operations": expected_graph_operations,
            "traced_graph_operations": len(traced_graph_operations),
            "stdout_log": str(log_path), "stderr_log": str(error_path),
        },
        "claims": {
            "executed_in_android": passed,
            "headless_runtime_qualified": passed,
            "emulator_qualified": passed and is_emulator,
            "physical_device_qualified": passed and not is_emulator,
            "apk_or_aab_qualified": False,
            "application_lifecycle_qualified": False,
            "renderer_qualified": False,
            "store_qualified": False,
        },
        "artifacts": [str(build_path), str(log_path), str(error_path)],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


APK_SCHEMA = "tech_connector.android_apk_lifecycle_qualification.v1"
AAB_SCHEMA = "tech_connector.android_aab_deployment_qualification.v1"


def qualify_android_apk_lifecycle(
    apk_build_report: str | Path,
    output_directory: str | Path,
    *,
    adb_executable: str | Path = "adb",
    serial: str = "",
    timeout_seconds: float = 120.0,
) -> dict[str, Any]:
    """Install a debug APK and prove cold start, runtime work, pause/stop, and hot resume."""

    build_path = Path(apk_build_report).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    try:
        build = json.loads(build_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        build = {}
    apk = Path(str(build.get("apk") or "")).expanduser().resolve()
    adb = Path(adb_executable).expanduser()
    if not adb.is_absolute():
        from shutil import which
        resolved = which(str(adb))
        if resolved:
            adb = Path(resolved)
    package_name = str(build.get("package_name") or "")
    effective_serial = str(serial or "").strip()
    if not effective_serial:
        devices = _run([str(adb), "devices"], timeout=30.0)
        rows = [line.split()[0] for line in devices["stdout"].splitlines()[1:] if line.strip().endswith("device")]
        if len(rows) == 1:
            effective_serial = rows[0]
    discovered = _run(_adb(adb, effective_serial, "get-state"), timeout=30.0)
    properties = {
        name: _property(adb, effective_serial, name, timeout=30.0)
        for name in (
            "sys.boot_completed", "ro.product.cpu.abi", "ro.build.version.release",
            "ro.build.version.sdk", "ro.product.manufacturer", "ro.product.model",
            "ro.product.device", "ro.kernel.qemu",
        )
    } if discovered["returncode"] == 0 else {}
    is_emulator = (
        properties.get("ro.kernel.qemu") == "1"
        or effective_serial.startswith("emulator-")
        or "sdk_gphone" in properties.get("ro.product.model", "").casefold()
    )
    empty = {"command": [], "returncode": -1, "stdout": "", "stderr": "not_run"}
    uninstall = install = clear = cold = touch = home = hot = stopped = dict(empty)
    runtime_result: dict[str, Any] = {}
    logs = ""
    focus_observed = False
    screenshot_path = output / "android_renderer.png"
    screenshot_capture = screenshot_pull = dict(empty)
    if (
        discovered["returncode"] == 0 and apk.is_file() and package_name
        and build.get("schema") == "tech_connector.android_debug_apk_build.v1"
    ):
        # Qualification must start from the APK under test. A stale debug build
        # may have the same package name but a different generated debug key,
        # which makes `install -r` fail before any runtime checks can execute.
        uninstall = _run(
            _adb(adb, effective_serial, "uninstall", package_name), timeout=30.0,
        )
        install = _run(_adb(adb, effective_serial, "install", "-r", str(apk)), timeout=timeout_seconds)
        if install["returncode"] == 0:
            clear = _run(_adb(adb, effective_serial, "shell", "pm", "clear", package_name), timeout=30.0)
            _run(_adb(adb, effective_serial, "logcat", "-c"), timeout=30.0)
            component = package_name + "/android.app.NativeActivity"
            cold = _run(_adb(adb, effective_serial, "shell", "am", "start", "-n", component), timeout=timeout_seconds)
            focus_deadline = time.monotonic() + min(15.0, max(3.0, float(timeout_seconds)))
            while time.monotonic() < focus_deadline:
                focus_probe = _run(_adb(
                    adb, effective_serial, "logcat", "-d", "-s", "TechConnector:I", "*:S",
                ), timeout=30.0)
                if "TC_ANDROID_LIFECYCLE event=window_focus_gained" in focus_probe["stdout"]:
                    focus_observed = True
                    break
                time.sleep(0.1)
            if focus_observed:
                time.sleep(0.75)
            touch = _run(_adb(
                adb, effective_serial, "shell", "input", "tap", "540", "1200",
            ), timeout=30.0)
            deadline = time.monotonic() + max(3.0, float(timeout_seconds))
            while time.monotonic() < deadline:
                result = _run(_adb(
                    adb, effective_serial, "shell", "run-as", package_name,
                    "cat", "files/android-runtime-result.json",
                ), timeout=30.0)
                if result["returncode"] == 0 and result["stdout"].strip().startswith("{"):
                    try:
                        runtime_result = json.loads(result["stdout"])
                    except json.JSONDecodeError:
                        runtime_result = {}
                    if runtime_result:
                        break
                time.sleep(0.25)
            remote_screenshot = "/sdcard/tech_connector_renderer_qualification.png"
            screenshot_capture = _run(_adb(
                adb, effective_serial, "shell", "screencap", "-p", remote_screenshot,
            ), timeout=30.0)
            screenshot_pull = _run(_adb(
                adb, effective_serial, "pull", remote_screenshot, str(screenshot_path),
            ), timeout=30.0)
            home = _run(_adb(adb, effective_serial, "shell", "input", "keyevent", "KEYCODE_HOME"), timeout=30.0)
            stop_deadline = time.monotonic() + min(10.0, max(2.0, float(timeout_seconds)))
            while time.monotonic() < stop_deadline:
                stop_probe = _run(_adb(
                    adb, effective_serial, "logcat", "-d", "-s", "TechConnector:I", "*:S",
                ), timeout=30.0)
                if "TC_ANDROID_LIFECYCLE event=stop" in stop_probe["stdout"]:
                    break
                time.sleep(0.25)
            hot = _run(_adb(adb, effective_serial, "shell", "am", "start", "-W", "-n", component), timeout=timeout_seconds)
            time.sleep(1.0)
            stopped = _run(_adb(adb, effective_serial, "shell", "am", "force-stop", package_name), timeout=30.0)
            log_result = _run(_adb(adb, effective_serial, "logcat", "-d", "-s", "TechConnector:I", "*:S"), timeout=30.0)
            logs = log_result["stdout"]

    lifecycle_events = re.findall(r"TC_ANDROID_LIFECYCLE event=([a-z_]+)", logs)
    local_hash = _sha256(apk) if apk.is_file() else ""
    screenshot = _screenshot_metrics(screenshot_path)
    renderer_completed = (
        runtime_result.get("renderer") == "gles3"
        and int(runtime_result.get("rendered_frames") or 0) >= 120
        and int(runtime_result.get("surface_width") or 0) > 0
        and int(runtime_result.get("surface_height") or 0) > 0
    )
    meaningful_screenshot = bool(
        int(screenshot.get("width") or 0) >= 320
        and int(screenshot.get("height") or 0) >= 480
        and float(screenshot.get("luminance_stddev") or 0.0) >= 5.0
        and int(screenshot.get("populated_luminance_bins") or 0) >= 8
    )
    checks = {
        "adb_connected": discovered["returncode"] == 0 and discovered["stdout"].strip() == "device",
        "android_boot_completed": properties.get("sys.boot_completed") == "1",
        "debug_apk_build_valid": build.get("schema") == "tech_connector.android_debug_apk_build.v1"
            and build.get("status") == "passed_debug_apk_build",
        "apk_hash_matches_build": bool(local_hash) and local_hash == build.get("apk_sha256"),
        "debug_signature_not_production": dict(build.get("signature") or {}).get("kind") == "debug"
            and dict(build.get("signature") or {}).get("production_trusted") is False,
        "apk_installed": install["returncode"] == 0 and "Success" in install["stdout"],
        "application_data_cleared": clear["returncode"] == 0 and "Success" in clear["stdout"],
        "cold_start_completed": cold["returncode"] == 0 and "Starting: Intent" in cold["stdout"]
            and "create" in lifecycle_events,
        "input_surface_focused_before_injection": focus_observed,
        "native_runtime_completed": runtime_result.get("schema") == "tech_connector.android_app_runtime.v1"
            and runtime_result.get("status") == "passed" and int(runtime_result.get("frames") or 0) >= 120
            and int(runtime_result.get("entities") or 0) > 0,
        "touch_event_injected": touch["returncode"] == 0,
        "touch_input_reached_runtime": int(runtime_result.get("touch_events") or 0) >= 1,
        "app_scoped_storage_roundtrip": runtime_result.get("storage_roundtrip") is True,
        "mobile_audio_output_callbacks": int(runtime_result.get("audio_callbacks") or 0) >= 3
            and int(runtime_result.get("audio_frames") or 0) > 0,
        "gles3_renderer_completed": renderer_completed,
        "renderer_screenshot_captured": screenshot_capture["returncode"] == 0
            and screenshot_pull["returncode"] == 0 and screenshot_path.is_file(),
        "renderer_frame_is_meaningful": meaningful_screenshot,
        "create_start_resume_observed": all(name in lifecycle_events for name in ("create", "start", "resume")),
        "pause_and_stop_observed": "pause" in lifecycle_events and "stop" in lifecycle_events,
        "hot_resume_observed": hot["returncode"] == 0 and lifecycle_events.count("resume") >= 2,
        "clean_force_stop": stopped["returncode"] == 0,
        "runtime_success_logged": "TC_ANDROID_APP_OK" in logs and "TC_ANDROID_APP_FAILED" not in logs,
    }
    passed = all(checks.values())
    log_path = output / "android_apk_lifecycle.log"
    runtime_path = output / "android_app_runtime_result.json"
    log_path.write_text(logs, encoding="utf-8")
    runtime_path.write_text(json.dumps(runtime_result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report_path = output / "android_apk_lifecycle_qualification.json"
    report = {
        "schema": APK_SCHEMA,
        "status": ("passed_emulator" if is_emulator else "passed_hardware") if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks, "failed_checks": [name for name, value in checks.items() if not value],
        "device": {"serial": effective_serial, "kind": "emulator" if is_emulator else "hardware", **properties},
        "apk": {"path": str(apk), "sha256": local_hash, "package_name": package_name,
                "build_report": str(build_path)},
        "runtime": runtime_result, "lifecycle_events": lifecycle_events,
        "renderer_screenshot": {"path": str(screenshot_path), "metrics": screenshot},
        "claims": {
            "executed_in_android": passed, "runtime_qualified": passed,
            "installable_apk_qualified": passed, "application_lifecycle_qualified": passed,
            "emulator_qualified": passed and is_emulator,
            "physical_device_qualified": passed and not is_emulator,
            "renderer_qualified": passed and renderer_completed and meaningful_screenshot,
            "touch_input_qualified": passed and int(runtime_result.get("touch_events") or 0) >= 1,
            "scoped_storage_qualified": passed and runtime_result.get("storage_roundtrip") is True,
            "mobile_audio_qualified": passed and int(runtime_result.get("audio_callbacks") or 0) >= 3,
            "production_signed": False, "store_qualified": False,
        },
        "artifacts": [str(build_path), str(apk), str(log_path), str(runtime_path), str(screenshot_path)],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def qualify_android_app_bundle(
    aab_build_report: str | Path,
    output_directory: str | Path,
    *,
    bundletool_jar: str | Path,
    adb_executable: str | Path = "adb",
    serial: str = "",
    timeout_seconds: float = 120.0,
) -> dict[str, Any]:
    """Install an AAB-derived APK set and prove the resulting mobile runtime executes."""

    build_path = Path(aab_build_report).expanduser().resolve()
    bundletool = Path(bundletool_jar).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    try:
        build = json.loads(build_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        build = {}
    aab = Path(str(build.get("aab") or "")).expanduser().resolve()
    apk_set = Path(str(build.get("universal_apk_set") or "")).expanduser().resolve()
    package_name = str(build.get("package_name") or "")
    java = __import__("shutil").which("java") or "java"
    adb = Path(adb_executable).expanduser()
    if not adb.is_absolute():
        resolved = __import__("shutil").which(str(adb))
        if resolved:
            adb = Path(resolved)
    effective_serial = str(serial or "").strip()
    discovered = _run(_adb(adb, effective_serial, "get-state"), timeout=30.0)
    properties = {
        name: _property(adb, effective_serial, name, timeout=30.0)
        for name in ("sys.boot_completed", "ro.product.model", "ro.product.device", "ro.kernel.qemu")
    } if discovered["returncode"] == 0 else {}
    is_emulator = properties.get("ro.kernel.qemu") == "1" or effective_serial.startswith("emulator-")
    empty = {"command": [], "returncode": -1, "stdout": "", "stderr": "not_run"}
    uninstall = absence = install = start = touch = dict(empty)
    runtime_result: dict[str, Any] = {}
    logs = ""
    focus_observed = False
    if (
        discovered["returncode"] == 0 and bundletool.is_file() and aab.is_file()
        and apk_set.is_file() and package_name
    ):
        uninstall = _run(_adb(adb, effective_serial, "uninstall", package_name), timeout=30.0)
        absence = _run(_adb(adb, effective_serial, "shell", "pm", "path", package_name), timeout=30.0)
        install = _run([
            java, "-jar", str(bundletool), "install-apks", f"--apks={apk_set}",
            f"--device-id={effective_serial}",
        ], timeout=timeout_seconds)
        if install["returncode"] == 0:
            _run(_adb(adb, effective_serial, "shell", "pm", "clear", package_name), timeout=30.0)
            _run(_adb(adb, effective_serial, "logcat", "-c"), timeout=30.0)
            component = package_name + "/android.app.NativeActivity"
            start = _run(_adb(adb, effective_serial, "shell", "am", "start", "-n", component), timeout=30.0)
            focus_deadline = time.monotonic() + 15.0
            while time.monotonic() < focus_deadline:
                probe = _run(_adb(
                    adb, effective_serial, "logcat", "-d", "-s", "TechConnector:I", "*:S",
                ), timeout=30.0)
                if "TC_ANDROID_LIFECYCLE event=window_focus_gained" in probe["stdout"]:
                    focus_observed = True
                    break
                time.sleep(0.1)
            if focus_observed:
                time.sleep(0.75)
            touch = _run(_adb(adb, effective_serial, "shell", "input", "tap", "540", "1200"), timeout=30.0)
            result_deadline = time.monotonic() + max(10.0, float(timeout_seconds))
            while time.monotonic() < result_deadline:
                result = _run(_adb(
                    adb, effective_serial, "shell", "run-as", package_name,
                    "cat", "files/android-runtime-result.json",
                ), timeout=30.0)
                if result["returncode"] == 0 and result["stdout"].strip().startswith("{"):
                    try:
                        runtime_result = json.loads(result["stdout"])
                    except json.JSONDecodeError:
                        runtime_result = {}
                    if runtime_result:
                        break
                time.sleep(0.25)
            logs = _run(_adb(
                adb, effective_serial, "logcat", "-d", "-s", "TechConnector:I", "*:S",
            ), timeout=30.0)["stdout"]
            _run(_adb(adb, effective_serial, "shell", "am", "force-stop", package_name), timeout=30.0)
    checks = {
        "aab_build_valid": build.get("schema") == "tech_connector.android_debug_aab_build.v1"
            and build.get("status") == "passed_debug_aab_build",
        "aab_hash_matches": aab.is_file() and _sha256(aab) == build.get("aab_sha256"),
        "apk_set_hash_matches": apk_set.is_file()
            and _sha256(apk_set) == build.get("universal_apk_set_sha256"),
        "bundletool_content_bound": bundletool.is_file()
            and _sha256(bundletool) == dict(build.get("bundletool") or {}).get("sha256"),
        "debug_signature_not_production": dict(build.get("signature") or {}).get("production_trusted") is False,
        "adb_connected": discovered["returncode"] == 0 and discovered["stdout"].strip() == "device",
        "previous_package_absent_before_install": not absence["stdout"].strip(),
        "aab_derived_apks_installed": install["returncode"] == 0,
        "application_started": start["returncode"] == 0 and "Starting: Intent" in start["stdout"],
        "focused_before_touch": focus_observed,
        "touch_injected": touch["returncode"] == 0,
        "runtime_completed": runtime_result.get("status") == "passed"
            and int(runtime_result.get("frames") or 0) >= 120,
        "renderer_touch_storage_audio": runtime_result.get("renderer") == "gles3"
            and int(runtime_result.get("rendered_frames") or 0) >= 120
            and int(runtime_result.get("touch_events") or 0) >= 1
            and runtime_result.get("storage_roundtrip") is True
            and int(runtime_result.get("audio_callbacks") or 0) >= 3,
        "clean_runtime_log": "TC_ANDROID_APP_OK" in logs and "TC_ANDROID_APP_FAILED" not in logs,
    }
    passed = all(checks.values())
    log_path = output / "android_aab_runtime.log"
    runtime_path = output / "android_aab_runtime_result.json"
    log_path.write_text(logs, encoding="utf-8")
    runtime_path.write_text(json.dumps(runtime_result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report_path = output / "android_aab_deployment_qualification.json"
    report = {
        "schema": AAB_SCHEMA,
        "status": ("passed_emulator" if is_emulator else "passed_hardware") if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks, "failed_checks": [name for name, value in checks.items() if not value],
        "device": {"serial": effective_serial, "kind": "emulator" if is_emulator else "hardware", **properties},
        "runtime": runtime_result,
        "claims": {
            "android_app_bundle_qualified": passed,
            "aab_deployment_qualified": passed,
            "emulator_qualified": passed and is_emulator,
            "physical_device_qualified": passed and not is_emulator,
            "production_signed": False, "play_store_qualified": False,
        },
        "artifacts": [str(build_path), str(aab), str(apk_set), str(log_path), str(runtime_path)],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


__all__ = [
    "AAB_SCHEMA", "APK_SCHEMA", "SCHEMA", "qualify_android_apk_lifecycle",
    "qualify_android_app_bundle", "qualify_android_headless_runtime",
]
