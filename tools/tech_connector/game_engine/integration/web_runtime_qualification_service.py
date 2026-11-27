"""Qualify the packaged WebAssembly player in a real Chromium browser."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
from shutil import which
import socket
import struct
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from PIL import Image, ImageStat


SCHEMA = "tech_connector.web_runtime_qualification.v1"
BROWSER_MATRIX_SCHEMA = "tech_connector.web_browser_matrix_qualification.v1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _read_exact(connection: socket.socket, size: int) -> bytes:
    parts: list[bytes] = []
    remaining = size
    while remaining:
        block = connection.recv(remaining)
        if not block:
            raise ConnectionError("The browser closed the DevTools connection.")
        parts.append(block)
        remaining -= len(block)
    return b"".join(parts)


class _DevTools:
    def __init__(self, websocket_url: str, *, timeout: float = 10.0) -> None:
        parsed = urlparse(websocket_url)
        self._connection = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        self._connection.settimeout(timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        resource = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        request = (
            f"GET {resource} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}:{parsed.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            "Origin: http://127.0.0.1\r\n\r\n"
        )
        self._connection.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            response += self._connection.recv(4096)
        if not response.startswith(b"HTTP/1.1 101"):
            raise ConnectionError(response.decode("utf-8", errors="replace"))
        self._identifier = 0
        self.events: list[dict[str, Any]] = []

    def close(self) -> None:
        self._connection.close()

    def _send(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        mask = secrets.token_bytes(4)
        header = bytearray((0x81,))
        if len(body) < 126:
            header.append(0x80 | len(body))
        elif len(body) < 65536:
            header.append(0x80 | 126); header.extend(struct.pack("!H", len(body)))
        else:
            header.append(0x80 | 127); header.extend(struct.pack("!Q", len(body)))
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(body))
        self._connection.sendall(bytes(header) + mask + masked)

    def _receive(self) -> dict[str, Any]:
        first, second = _read_exact(self._connection, 2)
        opcode = first & 0x0F
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", _read_exact(self._connection, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _read_exact(self._connection, 8))[0]
        mask = _read_exact(self._connection, 4) if second & 0x80 else b""
        body = _read_exact(self._connection, length)
        if mask:
            body = bytes(value ^ mask[index % 4] for index, value in enumerate(body))
        if opcode == 0x8:
            raise ConnectionError("The browser closed the DevTools websocket.")
        if opcode == 0x9:
            self._connection.sendall(bytes((0x8A, len(body))) + body)
            return self._receive()
        return json.loads(body.decode("utf-8"))

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._identifier += 1
        identifier = self._identifier
        payload: dict[str, Any] = {"id": identifier, "method": method}
        if params is not None:
            payload["params"] = params
        self._send(payload)
        while True:
            message = self._receive()
            if message.get("id") == identifier:
                if "error" in message:
                    raise RuntimeError(f"DevTools {method} failed: {message['error']}")
                return dict(message.get("result") or {})
            self.events.append(message)


def _browser_executable(explicit: str | Path | None) -> Path | None:
    candidates = [Path(explicit).expanduser()] if explicit else []
    if os.name == "nt":
        candidates.extend((
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        ))
    else:
        candidates.extend(Path(value) for value in ("/usr/bin/google-chrome", "/usr/bin/chromium"))
    return next((path.resolve() for path in candidates if path.is_file()), None)


def _image_metrics(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        luminance = rgb.resize((160, 120)).convert("L")
        statistics = ImageStat.Stat(luminance)
        histogram = luminance.histogram()
        return {
            "width": rgb.width, "height": rgb.height,
            "luminance_mean": float(statistics.mean[0]),
            "luminance_stddev": float(statistics.stddev[0]),
            "populated_luminance_bins": sum(value > 0 for value in histogram),
        }


def qualify_web_runtime(
    package_directory: str | Path,
    output_directory: str | Path,
    *,
    browser_executable: str | Path | None = None,
    renderer_mode: str = "software",
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Run WebAssembly, WebGL 2, and a real pointer event in Chromium."""

    package = Path(package_directory).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    browser = _browser_executable(browser_executable)
    required = {suffix: package / f"tc_web_app.{suffix}" for suffix in ("html", "js", "wasm", "data")}
    screenshot = output / "web_runtime.png"
    browser_log = output / "browser.stderr.log"
    http_port, debugging_port = _free_port(), _free_port()
    profile = output / f"browser-profile-{time.time_ns()}"; profile.mkdir(parents=True, exist_ok=True)
    server: subprocess.Popen[bytes] | None = None
    browser_process: subprocess.Popen[bytes] | None = None
    devtools: _DevTools | None = None
    result: dict[str, Any] = {}
    error = ""
    stage = "prepare"
    browser_version = ""
    requested_renderer = str(renderer_mode or "software").strip().casefold()
    if requested_renderer not in {"software", "hardware"}:
        raise ValueError("renderer_mode must be 'software' or 'hardware'.")
    try:
        if browser is None:
            raise FileNotFoundError("Chrome or Edge was not found.")
        if not all(path.is_file() for path in required.values()):
            raise FileNotFoundError("The Web package requires html, js, wasm, and data artifacts.")
        version = subprocess.run(
            [str(browser), "--version"], capture_output=True, text=True, timeout=10, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        browser_version = (version.stdout or version.stderr).strip()
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        server = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(http_port), "--bind", "127.0.0.1", "--directory", str(package)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
        )
        with browser_log.open("wb") as log:
            stage = "launch_browser"
            browser_arguments = [
                str(browser), "--headless=new", "--no-first-run", "--disable-default-apps",
                "--no-sandbox", "--disable-gpu-sandbox",
                "--enable-webgl", "--autoplay-policy=no-user-gesture-required",
                "--remote-allow-origins=*",
                f"--remote-debugging-port={debugging_port}", f"--user-data-dir={profile}",
                "--window-size=1100,720", "about:blank",
            ]
            if requested_renderer == "software":
                browser_arguments[5:5] = ["--use-gl=angle", "--use-angle=swiftshader"]
            else:
                browser_arguments[5:5] = ["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=d3d11"]
            browser_process = subprocess.Popen(
                browser_arguments, stdout=subprocess.DEVNULL, stderr=log, creationflags=flags,
            )
            stage = "browser_qualification"
            node = which("node")
            if not node:
                raise FileNotFoundError("Node.js is required for the DevTools qualification bridge.")
            bridge = Path(__file__).with_name("web_runtime_cdp.mjs")
            completed = subprocess.run([
                node, str(bridge), str(debugging_port),
                f"http://127.0.0.1:{http_port}/tc_web_app.html",
                str(screenshot), str(float(timeout_seconds)),
            ], capture_output=True, text=True, timeout=max(10.0, float(timeout_seconds) + 5.0),
                check=False, creationflags=flags)
            if completed.returncode != 0:
                raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
            payload = json.loads(completed.stdout.strip().splitlines()[-1])
            result = dict(payload.get("runtime") or {})
    except Exception as exc:
        error = f"{stage}: {type(exc).__name__}: {exc}"
    finally:
        if devtools is not None:
            try:
                devtools.close()
            except OSError:
                pass
        if browser_process is not None and browser_process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(browser_process.pid), "/T", "/F"],
                    capture_output=True, timeout=10, check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                browser_process.terminate()
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()

    metrics = _image_metrics(screenshot)
    renderer_description = str(result.get("webgl_renderer") or "")
    renderer_folded = renderer_description.casefold()
    software_renderer = any(
        marker in renderer_folded
        for marker in ("swiftshader", "llvmpipe", "software", "microsoft basic render")
    )
    hashes = {name: _sha256(path) for name, path in required.items() if path.is_file()}
    checks = {
        "complete_web_package": len(hashes) == len(required),
        "browser_launched": bool(browser_version),
        "runtime_completed": result.get("status") == "passed" and result.get("frames") == 180,
        "runtime_content_executed": int(result.get("entities") or 0) > 0 and int(result.get("events") or 0) > 0,
        "webgl2_clean": result.get("renderer") == "webgl2" and result.get("gl_error") == 0,
        "requested_renderer_available": requested_renderer != "hardware" or not software_renderer,
        "real_pointer_input": int(result.get("pointer_events") or 0) >= 1,
        "web_audio_processing": (
            result.get("audio_state") == "running"
            and int(result.get("audio_callbacks") or 0) > 0
            and not str(result.get("browser_service_error") or "")
        ),
        "persistent_browser_storage": (
            result.get("local_storage_roundtrip") is True
            and result.get("indexeddb_roundtrip") is True
        ),
        "meaningful_frame": (
            int(metrics.get("width") or 0) >= 960 and int(metrics.get("height") or 0) >= 540
            and float(metrics.get("luminance_stddev") or 0.0) > 1.0
            and int(metrics.get("populated_luminance_bins") or 0) > 8
        ),
        "no_qualification_error": not error,
    }
    passed = all(checks.values())
    report_path = output / "web_runtime_qualification.json"
    report = {
        "schema": SCHEMA,
        "status": (
            "passed_chromium_hardware" if passed and not software_renderer
            else "passed_chromium_software" if passed else "failed"
        ),
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "error": error,
        "browser": {
            "path": str(browser) if browser else "", "version": browser_version,
            "requested_renderer": requested_renderer,
            "software_renderer": software_renderer,
            "webgl_vendor": str(result.get("webgl_vendor") or ""),
            "webgl_renderer": renderer_description,
        },
        "package": {"path": str(package), "sha256": hashes},
        "runtime": result,
        "screenshot": {"path": str(screenshot), **metrics},
        "claims": {
            "webassembly_package_qualified": passed,
            "browser_runtime_qualified": passed,
            "webgl2_renderer_qualified": passed,
            "pointer_input_qualified": passed,
            "chromium_software_renderer_qualified": passed and software_renderer,
            "graphics_hardware_qualified": passed and not software_renderer,
            "web_audio_qualified": passed,
            "browser_storage_qualified": passed,
            "browser_matrix_qualified": False,
        },
        "artifacts": [str(path) for path in required.values()] + [str(screenshot), str(browser_log)],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def qualify_web_browser_matrix(
    qualification_reports: list[str | Path] | tuple[str | Path, ...],
    output_directory: str | Path,
) -> dict[str, Any]:
    """Combine executed browser receipts without treating Chromium variants as cross-engine coverage."""
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for value in qualification_reports:
        path = Path(value).expanduser().resolve()
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = {}
        browser = dict(report.get("browser") or {}) if isinstance(report, dict) else {}
        version = str(browser.get("version") or "")
        identity = (
            "chrome" if version.casefold().startswith("google chrome")
            else "edge" if version.casefold().startswith("microsoft edge")
            else "unknown"
        )
        claims = dict(report.get("claims") or {}) if isinstance(report, dict) else {}
        rows.append({
            "browser": identity, "version": version, "path": str(path),
            "status": str(report.get("status") or "missing") if isinstance(report, dict) else "missing",
            "hardware_renderer": claims.get("graphics_hardware_qualified") is True,
            "web_audio": claims.get("web_audio_qualified") is True,
            "browser_storage": claims.get("browser_storage_qualified") is True,
            "pointer_input": claims.get("pointer_input_qualified") is True,
            "renderer": str(browser.get("webgl_renderer") or ""),
        })
    by_browser = {row["browser"]: row for row in rows}
    checks = {
        "chrome_executed": str(by_browser.get("chrome", {}).get("status") or "").startswith("passed_"),
        "edge_executed": str(by_browser.get("edge", {}).get("status") or "").startswith("passed_"),
        "hardware_webgl2_across_windows_chromium": all(
            by_browser.get(name, {}).get("hardware_renderer") is True for name in ("chrome", "edge")
        ),
        "audio_storage_input_across_windows_chromium": all(
            all(by_browser.get(name, {}).get(field) is True for field in ("web_audio", "browser_storage", "pointer_input"))
            for name in ("chrome", "edge")
        ),
    }
    passed = all(checks.values())
    report_path = output / "web_browser_matrix_qualification.json"
    report = {
        "schema": BROWSER_MATRIX_SCHEMA,
        "status": "passed_windows_chromium" if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "browsers": rows,
        "missing_cross_engine_targets": ["firefox", "safari"],
        "claims": {
            "windows_chromium_matrix_qualified": passed,
            "cross_engine_browser_matrix_qualified": False,
            "browser_matrix_qualified": False,
        },
        "artifacts": [row["path"] for row in rows],
        "report_path": str(report_path),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


__all__ = ["BROWSER_MATRIX_SCHEMA", "SCHEMA", "qualify_web_browser_matrix", "qualify_web_runtime"]
