"""Install and launch Blender Foundation's official Blender Lab MCP."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from tech_connector.models.constants import APP_DIR


BLENDER_MCP_VERSION = "1.0.3"
BLENDER_MCP_COMMIT = "2cea8d566dde07fbac28a61d698909d69724e853"
BLENDER_MCP_REPOSITORY = "https://projects.blender.org/lab/blender_mcp.git"
BLENDER_MCP_PORT = 9876


def _install_root() -> Path:
    return APP_DIR / "vendor_mcp" / "blender_lab" / BLENDER_MCP_VERSION


def _site_packages() -> Path:
    return _install_root() / "site-packages"


def _manifest_path() -> Path:
    return _install_root() / "install.json"


def _addon_archive() -> Path:
    return _install_root() / f"blender_mcp_addon-{BLENDER_MCP_VERSION}.zip"


def blender_lab_mcp_status() -> dict[str, Any]:
    manifest: dict[str, Any] = {}
    try:
        manifest = json.loads(_manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        pass
    site = _site_packages()
    server_ready = (site / "blmcp" / "__init__.py").is_file()
    addon_ready = _addon_archive().is_file()
    return {
        "ok": server_ready and addon_ready,
        "version": BLENDER_MCP_VERSION,
        "commit": BLENDER_MCP_COMMIT,
        "server_ready": server_ready,
        "addon_ready": addon_ready,
        "install_root": str(_install_root()),
        "addon_archive": str(_addon_archive()),
        "installed_blenders": list(manifest.get("installed_blenders") or []),
        "error": str(manifest.get("error") or ""),
    }


def discover_blender_executables() -> list[str]:
    candidates: list[Path] = []
    resolved = shutil.which("blender") or shutil.which("blender.exe")
    if resolved:
        candidates.append(Path(resolved))
    for environment_name in ("PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(environment_name)
        if not base:
            continue
        root = Path(base)
        candidates.extend(root.glob("Blender Foundation/Blender */blender.exe"))
        candidates.extend(root.glob("Programs/Blender Foundation/Blender */blender.exe"))
    seen: set[str] = set()
    result: list[str] = []
    for candidate in candidates:
        try:
            normalized = os.path.normcase(str(candidate.resolve()))
        except OSError:
            continue
        if normalized in seen or not candidate.is_file():
            continue
        seen.add(normalized)
        result.append(str(candidate))
    return result


def _run(command: list[str], *, cwd: Path | None = None, timeout: float = 300.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _build_addon_archive(source: Path, output: Path) -> None:
    addon = source / "addon" / "blender_mcp_addon"
    manifest = addon / "blender_manifest.toml"
    if not manifest.is_file():
        raise RuntimeError("The verified Blender MCP source did not contain its extension manifest.")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(addon.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                archive.write(path, path.relative_to(addon).as_posix())
    temporary.replace(output)


def ensure_blender_lab_mcp_server(*, python_command: str | None = None) -> dict[str, Any]:
    status = blender_lab_mcp_status()
    if status["ok"]:
        return status
    root = _install_root()
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".install.lock"
    deadline = time.monotonic() + 360.0
    while True:
        try:
            descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(descriptor)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise RuntimeError("Timed out waiting for another Blender MCP installation.")
            time.sleep(0.25)
            status = blender_lab_mcp_status()
            if status["ok"]:
                return status
    staging = root / ".site-packages-staging"
    try:
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        with tempfile.TemporaryDirectory(prefix="tc_blender_mcp_") as temporary_text:
            source = Path(temporary_text) / "source"
            clone = _run([
                "git", "clone", "--quiet", "--no-checkout", BLENDER_MCP_REPOSITORY, str(source),
            ])
            if clone.returncode:
                raise RuntimeError("Could not download Blender Lab MCP: " + clone.stdout.strip())
            checkout = _run(["git", "checkout", "--quiet", BLENDER_MCP_COMMIT], cwd=source)
            if checkout.returncode:
                raise RuntimeError("Could not select the verified Blender MCP release: " + checkout.stdout.strip())
            revision = _run(["git", "rev-parse", "HEAD"], cwd=source)
            if revision.returncode or revision.stdout.strip().casefold() != BLENDER_MCP_COMMIT.casefold():
                raise RuntimeError("Blender MCP source revision did not match the pinned vendor release.")
            interpreter = python_command or sys.executable
            install = _run([
                interpreter, "-m", "pip", "install", "--disable-pip-version-check",
                "--no-warn-script-location", "--target", str(staging), str(source / "mcp"),
            ])
            if install.returncode:
                raise RuntimeError("Could not install Blender Lab MCP: " + install.stdout.strip())
            _build_addon_archive(source, _addon_archive())
        site = _site_packages()
        if site.exists():
            shutil.rmtree(site)
        staging.replace(site)
        payload = {
            "version": BLENDER_MCP_VERSION,
            "commit": BLENDER_MCP_COMMIT,
            "repository": BLENDER_MCP_REPOSITORY,
            "installed_blenders": [],
        }
        _manifest_path().write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return blender_lab_mcp_status()
    except Exception as exc:
        _manifest_path().write_text(json.dumps({
            "version": BLENDER_MCP_VERSION,
            "commit": BLENDER_MCP_COMMIT,
            "error": str(exc),
        }, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        lock.unlink(missing_ok=True)


def install_blender_lab_mcp(
    *,
    blender_executable: str | None = None,
    python_command: str | None = None,
) -> dict[str, Any]:
    ensure_blender_lab_mcp_server(python_command=python_command)
    executables = [blender_executable] if blender_executable else discover_blender_executables()
    installed: list[str] = []
    failures: list[dict[str, str]] = []
    for executable in executables:
        result = _run([
            str(executable), "--command", "extension", "install-file",
            "-r", "user_default", "-e", str(_addon_archive()),
        ], timeout=180.0)
        if result.returncode == 0:
            installed.append(str(executable))
        else:
            failures.append({"blender": str(executable), "error": result.stdout.strip()})
    payload = {
        "version": BLENDER_MCP_VERSION,
        "commit": BLENDER_MCP_COMMIT,
        "repository": BLENDER_MCP_REPOSITORY,
        "installed_blenders": installed,
        "failures": failures,
    }
    _manifest_path().write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    status = blender_lab_mcp_status()
    status.update({
        "installed_blenders": installed,
        "failures": failures,
        "needs_blender": not bool(executables),
    })
    return status


def run_blender_lab_mcp() -> int:
    ensure_blender_lab_mcp_server()
    sys.path.insert(0, str(_site_packages()))
    from blmcp import main

    result = main()
    return int(result or 0)
