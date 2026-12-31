"""Readiness and shutdown for isolated benchmark worker processes."""

from __future__ import annotations

from pathlib import Path
import socket
import subprocess
import time


def wait_for_port(port: int, process: subprocess.Popen, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        with socket.socket() as connection:
            connection.settimeout(0.2)
            if connection.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


def stop_worker(process: subprocess.Popen, stop_file: Path | None = None) -> None:
    if stop_file is not None:
        stop_file.write_text("stop", encoding="utf-8")
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
