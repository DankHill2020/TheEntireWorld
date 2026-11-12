"""Background knowledge-index orchestration for Tech Connector.

This service keeps the UI responsive while building the searchable index and the
heavier dependency graph. It runs the build script as a subprocess so long AST /
SQLite work cannot freeze Qt.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from tech_connector.services.frozen_worker_service import module_worker_command


UPDATED_RE = re.compile(r"Indexed/updated\s+(\d+)\s+files", re.IGNORECASE)
SUMMARY_RE = re.compile(
    r"^(Scanned files|Updated files|Indexed files|Chunks|Symbols|Calls|Imports|File dependencies):\s*(\d+)",
    re.IGNORECASE,
)

PHASE_TIMEOUT_SECONDS = {
    "bootstrap_symbols": 300.0,
    "quick_index": 900.0,
    "dependency_graph": 1200.0,
    "full_rebuild": 3600.0,
}


class KnowledgeBuildPhase:
    BOOTSTRAP_SYMBOLS = "bootstrap_symbols"
    QUICK_INDEX = "quick_index"
    DEPENDENCY_GRAPH = "dependency_graph"
    FULL_REBUILD = "full_rebuild"


class KnowledgeBuildWorker(QThread):
    """Run index/graph builds without blocking the UI."""

    output = Signal(str)
    status = Signal(str)
    progress = Signal(int, int, str)  # current, total/0 unknown, phase label
    finished_ok = Signal(bool, str)

    def __init__(
        self,
        project_root: str | None = None,
        project_roots: list[str] | tuple[str, ...] | None = None,
        phase: str = KnowledgeBuildPhase.QUICK_INDEX,
        python_exe: str | None = None,
        verbose_output: bool = False,
        max_runtime_seconds: float | None = None,
        parent=None,
    ):
        super().__init__(parent)
        roots = [str(value or "").strip() for value in (project_roots or ())]
        if project_root and str(project_root).strip() not in roots:
            roots.insert(0, str(project_root).strip())
        self.project_roots = list(dict.fromkeys(value for value in roots if value))
        self.project_root = self.project_roots[0] if self.project_roots else ""
        self.phase = phase
        self.python_exe = python_exe or sys.executable
        self.verbose_output = bool(verbose_output)
        configured_timeout = (
            PHASE_TIMEOUT_SECONDS.get(str(phase), 900.0)
            if max_runtime_seconds is None
            else float(max_runtime_seconds)
        )
        self.max_runtime_seconds = max(0.1, min(86400.0, configured_timeout))
        self._stop_requested = False
        self._timed_out = False
        self._proc: subprocess.Popen | None = None
        self.last_output_tail: list[str] = []
        self.summary_metrics: dict[str, int] = {}

    def stop(self):
        self._stop_requested = True
        self._terminate_process()

    def _terminate_process(self, process: subprocess.Popen | None = None):
        """Request child shutdown and escalate without blocking the Qt thread."""

        process = process or self._proc
        if process and process.poll() is None:
            try:
                process.terminate()
            except Exception:
                return

            def force_kill() -> None:
                if process.poll() is None:
                    try:
                        process.kill()
                    except Exception:
                        pass

            killer = threading.Timer(2.0, force_kill)
            killer.daemon = True
            killer.start()

    def _timeout_process(self, process: subprocess.Popen) -> None:
        if self._proc is not process or process.poll() is not None:
            return
        self._timed_out = True
        self._terminate_process(process)

    def _creationflags(self):
        if os.name != "nt":
            return 0
        # Indexing is intentionally background work.  Running its CPU-heavy
        # AST/SQLite process at normal priority can still starve Qt paints even
        # though the work is outside the UI process, which makes tab clicks
        # appear frozen while a large project is being indexed.
        return (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        )

    def _base_cmd(self) -> list[str]:
        arguments: list[str] = []
        for root in self.project_roots:
            arguments.extend(["--root", root])
        if self.project_roots:
            arguments.append("--prune-detached-roots")
        return module_worker_command(
            "tech_connector.knowledge.build_knowledge_index_v2",
            arguments,
            executable=self.python_exe,
        )

    def _subprocess_context(self) -> tuple[Path, dict[str, str]]:
        """Return an import-safe cwd and environment for module workers."""
        package_parent = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        python_paths = [str(package_parent)]
        existing_pythonpath = env.get("PYTHONPATH", "").strip()
        if existing_pythonpath:
            python_paths.append(existing_pythonpath)
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(python_paths))
        if self.project_root:
            env["TECH_CONNECTOR_PROJECT_ROOT"] = self.project_root
        if self.project_roots:
            env["AI_KNOWLEDGE_ROOTS"] = os.pathsep.join(self.project_roots)
        return package_parent, env

    def _phase_cmds(self) -> list[tuple[str, list[str]]]:
        base = self._base_cmd()
        if self.phase == KnowledgeBuildPhase.BOOTSTRAP_SYMBOLS:
            return [("Bootstrap files / symbols", base + ["--symbols-only", "--no-graph"])]
        if self.phase == KnowledgeBuildPhase.QUICK_INDEX:
            # Fast foreground/background task: stale files, symbols, chunks, and FTS only.
            # The graph is launched separately by the UI after this succeeds.
            return [("Files / symbols / search tables", base + ["--no-graph"])]
        if self.phase == KnowledgeBuildPhase.DEPENDENCY_GRAPH:
            return [("Dependency graph", base + ["--graph-only", "--no-fts"])]
        return [("Full index rebuild", base + ["--full"])]

    def _record_output(self, line: str) -> None:
        self.last_output_tail.append(line.rstrip())
        if len(self.last_output_tail) > 80:
            self.last_output_tail = self.last_output_tail[-80:]

    def _failure_message(self, label: str, code: int) -> str:
        tail = "\n".join(self.last_output_tail[-40:]).strip()
        cmd = " ".join(self._proc.args) if self._proc is not None else ""
        msg = f"{label} failed with exit code {code}."
        if cmd:
            msg += f"\n\nCommand:\n{cmd}"
        if tail:
            msg += f"\n\nLast output:\n{tail}"
        return msg

    def run(self):
        try:
            for label, cmd in self._phase_cmds():
                if self._stop_requested:
                    self.finished_ok.emit(False, "Knowledge build cancelled.")
                    return

                self.status.emit(label)
                if self.verbose_output:
                    self.output.emit(f"\n[Knowledge] Starting {label}...\n")
                    self.output.emit(f"[Knowledge] Command: {' '.join(cmd)}\n")
                self.progress.emit(0, 0, label)

                package_parent, env = self._subprocess_context()
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(package_parent),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=self._creationflags(),
                )
                self._timed_out = False
                timeout_timer = threading.Timer(
                    self.max_runtime_seconds,
                    self._timeout_process,
                    args=(self._proc,),
                )
                timeout_timer.daemon = True
                timeout_timer.start()

                try:
                    assert self._proc.stdout is not None
                    for line in self._proc.stdout:
                        if self._stop_requested:
                            self.stop()
                            self.finished_ok.emit(False, "Knowledge build cancelled.")
                            return

                        self._record_output(line)
                        clean = line.strip()

                        m = UPDATED_RE.search(clean)
                        if m:
                            self.progress.emit(int(m.group(1)), 0, label)

                        if "Rebuilding dependency graph" in clean:
                            self.status.emit("Dependency graph")
                            self.progress.emit(0, 0, "Dependency graph")
                        elif "Rebuilding FTS tables" in clean:
                            self.status.emit("Search tables")
                            self.progress.emit(0, 0, "Search tables")
                        elif "FTS rebuild complete" in clean:
                            self.progress.emit(1, 1, "Search tables")

                        sm = SUMMARY_RE.search(clean)
                        if sm:
                            key = sm.group(1)
                            value = int(sm.group(2))
                            self.summary_metrics[key] = value

                    code = self._proc.wait()
                finally:
                    timeout_timer.cancel()
                if self._timed_out:
                    tail = "\n".join(self.last_output_tail[-40:]).strip()
                    message = (
                        f"{label} exceeded the {self.max_runtime_seconds:g}s safety limit and was stopped. "
                        "Retry the phase or inspect the last output below."
                    )
                    if tail:
                        message += f"\n\nLast output:\n{tail}"
                    self.finished_ok.emit(
                        False,
                        message,
                    )
                    return
                if code != 0:
                    self.finished_ok.emit(False, self._failure_message(label, code))
                    return

                self.progress.emit(1, 1, label)
                if self.verbose_output:
                    self.output.emit(f"[Knowledge] Finished {label}.\n")

            if self.phase == KnowledgeBuildPhase.BOOTSTRAP_SYMBOLS:
                self.status.emit("Symbols ready")
                indexed = int(self.summary_metrics.get("Indexed files", 0))
                updated = int(self.summary_metrics.get("Updated files", 0))
                self.finished_ok.emit(True, f"Knowledge bootstrap ready: {indexed} files known, {updated} files updated for symbol search. Rich search tables can build in the background.")
            elif self.phase == KnowledgeBuildPhase.QUICK_INDEX:
                self.status.emit("Index ready")
                updated = int(self.summary_metrics.get("Updated files", 0))
                if updated:
                    self.finished_ok.emit(True, f"Knowledge quick index updated {updated} file(s). Dependency graph can build in the background.")
                else:
                    self.finished_ok.emit(True, "Knowledge quick index found no stale files. Dependency graph rebuild skipped.")
            elif self.phase == KnowledgeBuildPhase.DEPENDENCY_GRAPH:
                self.status.emit("Graph ready")
                self.finished_ok.emit(True, "Knowledge dependency graph is ready. Project health analysis is now available.")
            else:
                self.status.emit("Ready")
                self.finished_ok.emit(True, "Knowledge index, dependency graph, and project health analysis are ready.")

        except Exception as exc:
            tail = "\n".join(self.last_output_tail[-40:]).strip()
            msg = f"Knowledge build failed: {exc}"
            if tail:
                msg += f"\n\nLast output:\n{tail}"
            self.finished_ok.emit(False, msg)
