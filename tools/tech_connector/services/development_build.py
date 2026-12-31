"""Locally approved project builds. A fresh artifact is build evidence only."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import uuid
from time import monotonic, sleep

from .development_session import DevelopmentBlocked
from .development_workspace import _relative
from .maintenance_service import redact_maintenance_context
from .state_inspection import inspect_project_output

_MAX_LOG = 8 * 1024 * 1024
_SHELLS = {"cmd", "powershell", "pwsh", "sh", "bash", "dash", "zsh", "fish", "ksh", "env"}


def _settings(build):
    if not isinstance(build, dict) or build.keys() - {"commands", "cwd", "artifacts", "timeout"}:
        raise ValueError("Use a fixed build description.")
    rows, outputs = build.get("commands"), build.get("artifacts")
    if not all(isinstance(x, (tuple, list)) and x for x in (rows, outputs)):
        raise ValueError("Specify build commands and expected artifact paths.")
    timeout = build.get("timeout", 120)
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Supply a positive finite build timeout in seconds.")
    commands = []
    for args in rows:
        if (not isinstance(args, (tuple, list)) or not args
                or not all(type(arg) is str and "\0" not in arg for arg in args)):
            raise ValueError("Select an executable and fixed argument strings.")
        tool = Path(args[0])
        if (not tool.is_absolute() or ".." in tool.parts or not tool.is_file()
                or tool.resolve(strict=True) != tool or not os.access(tool, os.X_OK)
                or tool.stem.casefold() in _SHELLS or tool.suffix.casefold() in {".cmd", ".bat", ".ps1", ".sh"}
                or (os.name == "nt" and tool.suffix.casefold() != ".exe")):
            raise ValueError("Choose a trusted absolute executable without shell or path redirection.")
        commands.append((str(tool), *args[1:]))
    artifacts = tuple(_relative(p) for p in outputs)
    if len(set(artifacts)) != len(artifacts):
        raise ValueError("Expected distinct artifact paths.")
    cwd = build.get("cwd", ".")
    return tuple(commands), artifacts, Path(".") if cwd in (".", Path(".")) else _relative(cwd), timeout


def _environment(commands, scratch):
    # No inherited compiler switches, package preloads, credentials or user caches.
    paths = dict.fromkeys(str(Path(args[0]).parent) for args in commands)
    env = {k: str(scratch) for k in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}
    if os.name == "nt":
        # Native SDK loaders may resolve system resources via either variable.
        # Derive them from one root, without inheriting a process-wide PATH.
        system = Path(os.environ["SystemRoot"])
        env.update(SystemRoot=str(system), WINDIR=str(system), SystemDrive=system.drive)
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
    env["PATH"] = os.pathsep.join(paths)
    return env


@contextmanager
def _windows_process(command, cwd, env, log):
    """Contain even the first child and limit inheritance to redirected streams."""
    import _winapi
    import msvcrt
    try:
        import win32con
        import win32job
        import win32process
        import pywintypes
    except ImportError as exc:
        raise DevelopmentBlocked("Windows project builds require Job Object support.") from exc

    job = win32job.CreateJobObject(None, "Local\\TechConnector-Build-" + uuid.uuid4().hex)
    process = None
    try:
        category = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job, category)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, category, limits)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESTDHANDLES
        flags = win32con.CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW
        line = subprocess.list2cmdline(command)
        sys.audit("subprocess.Popen", command[0], line, str(cwd), env)
        with open(os.devnull, "rb") as null:
            startup.hStdInput = msvcrt.get_osfhandle(null.fileno())
            startup.hStdOutput = startup.hStdError = msvcrt.get_osfhandle(log.fileno())
            handles = [startup.hStdInput, startup.hStdOutput]
            startup.lpAttributeList = {"handle_list": handles}
            try:
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                process, thread, _, _ = _winapi.CreateProcess(
                    command[0], line, None, None, True, flags, env, str(cwd), startup,
                )
            finally:
                for handle in handles:
                    os.set_handle_inheritable(handle, False)
        try:
            win32job.AssignProcessToJobObject(job, process)
            win32process.ResumeThread(thread)
        except BaseException:
            _winapi.TerminateProcess(process, 1)
            raise
        finally:
            _winapi.CloseHandle(thread)

        def poll():
            if _winapi.WaitForSingleObject(process, 0) == _winapi.WAIT_OBJECT_0:
                return _winapi.GetExitCodeProcess(process)
            return None

        try:
            yield poll
        finally:
            # Closing the job initiates termination asynchronously. Do not inspect
            # output or release the directory until descendants have stopped.
            accounting = win32job.JobObjectBasicAccountingInformation
            if win32job.QueryInformationJobObject(job, accounting)["ActiveProcesses"]:
                win32job.TerminateJobObject(job, 1)
                until = monotonic() + 3
                while win32job.QueryInformationJobObject(job, accounting)["ActiveProcesses"]:
                    if monotonic() >= until:
                        raise DevelopmentBlocked("Build descendants did not stop.")
                    sleep(0.01)
    except pywintypes.error as exc:
        raise DevelopmentBlocked("Could not contain the build in a Windows Job Object.") from exc
    finally:
        job.Close()
        if process is not None:
            try:
                if _winapi.WaitForSingleObject(process, 3000) != _winapi.WAIT_OBJECT_0:
                    raise DevelopmentBlocked("The build process did not stop.")
            finally:
                _winapi.CloseHandle(process)


@contextmanager
def _posix_process(command, cwd, env, log):
    with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                          stderr=subprocess.STDOUT, shell=False, start_new_session=True) as child:
        try:
            yield child.poll
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=3)


def _stop_reason(deadline, cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        return "cancelled"
    if monotonic() >= deadline:
        return "timeout"
    return ""


def _stage(command, cwd, root, env, deadline, cancel_event):
    start = _windows_process if os.name == "nt" else _posix_process
    with tempfile.TemporaryFile(dir=root.parent) as log:
        code = None
        with start(command, cwd, env, log) as poll:
            while True:
                reason = _stop_reason(deadline, cancel_event)
                if os.fstat(log.fileno()).st_size > _MAX_LOG:
                    reason = "output_limit"
                if reason:
                    break
                code = poll()
                if code is not None:
                    break
                sleep(0.025)
        status = reason or ("passed" if code == 0 else "failed")
        result = {"status": status, "returncode": code}
        if status != "passed":
            # Report diagnostic locations and explanations only. Omit command
            # arguments, source excerpts, full logs and the private temp path.
            log.seek(max(0, os.fstat(log.fileno()).st_size - 32768))
            text = log.read(32768).decode("utf-8", errors="replace")
            text = text.replace(str(root) + os.sep, "").replace(root.as_posix() + "/", "")
            lines = []
            for line in text.splitlines():
                line = line.strip().replace("\\", "/")
                if (not line.isprintable() or re.search(r"(^|[^a-zA-Z0-9_.-])/|\.\./", line)
                        or not re.match(r"(?i)^(?:[\w ./()\-:]+?:\s*)?(?:fatal )?"
                                        r"(?:error|failed|undefined reference|\w+Error)\b", line)):
                    continue
                lines.append(line[:500])
            result["diagnostics"] = redact_maintenance_context("\n".join(lines[-10:]))
        return result


def _file(root, path):
    target = root / path
    result = inspect_project_output(root, str(target))
    if result["revision"] == "absent" or target.lstat().st_nlink != 1:
        raise ValueError("Missing file or unexpected link.")
    return result


def _directory_identity(path):
    if not path.is_dir() or path.resolve(strict=True) != path:
        raise DevelopmentBlocked("A build working directory was removed or redirected.")
    info = path.lstat()
    return info.st_dev, info.st_ino


def _execute(root, commands, cwd, artifacts, files, hashes, tools, timeout, cancel_event, report, directories=()):
    deadline = monotonic() + timeout
    scratch = root.parent / "tmp"
    scratch.mkdir()
    env = _environment(commands, scratch)
    versions = {}
    for folder in directories:
        (root / folder).mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        reason = _stop_reason(deadline, cancel_event)
        if reason:
            return reason
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        staged = _file(root, path)
        if staged["state"]["sha256"] != hashes[path.as_posix()]:
            return "stale_input"
        versions[path] = staged["revision"]
    if not (root / cwd).is_dir():
        raise DevelopmentBlocked("Build working directory is absent from the approved snapshot.")
    for path in artifacts:
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if inspect_project_output(root, str(target))["revision"] != "absent":
            raise DevelopmentBlocked("Build artifacts must start absent.")

    directory_ids = {p: _directory_identity(p) for p in {root, root / cwd, scratch}}
    for command in commands:
        reason = _stop_reason(deadline, cancel_event)
        if reason:
            return reason
        tool = Path(command[0])
        if _file(tool.parent, Path(tool.name))["revision"] != tools[str(tool)]["revision"]:
            raise DevelopmentBlocked("The approved build tool changed.")
        reason = _stop_reason(deadline, cancel_event)
        if reason:
            return reason
        stage = _stage(command, root / cwd, root, env, deadline, cancel_event)
        report["stages"].append(stage)
        if stage["status"] != "passed":
            return stage["status"]
        if any(_directory_identity(p) != identity for p, identity in directory_ids.items()):
            raise DevelopmentBlocked("A build working directory was replaced.")
        for path in files:
            reason = _stop_reason(deadline, cancel_event)
            if reason:
                return reason
            try:
                state = _file(root, path)
            except (OSError, ValueError, RuntimeError):
                return "stale_input"
            if state["revision"] != versions[path] or state["state"]["sha256"] != hashes[path.as_posix()]:
                return "stale_input"
    outputs = {}
    for path in artifacts:
        try:
            state = _file(root, path)["state"]
        except (OSError, ValueError, RuntimeError):
            return "missing_or_unsafe_artifact"
        if not state["size"]:
            return "empty_artifact"
        outputs[path.as_posix()] = state["sha256"]
    reason = _stop_reason(deadline, cancel_event)
    if reason:
        return reason
    report["artifacts"] = outputs
    return "passed"


def approved_project_build(build, approve, *, cancel_event=None, directories=()):
    """Bind controller commands to a reviewable build of one exact draft revision."""
    if not callable(approve):
        raise DevelopmentBlocked("Supply a local build approval handler.")
    commands, artifacts, cwd, timeout = _settings(build)
    if isinstance(directories, (str, bytes, Path)):
        raise ValueError("Supply relative directories as a sequence.")
    folders = sorted({_relative(p) for p in directories})

    def check(snapshot):
        if _stop_reason(math.inf, cancel_event):
            raise DevelopmentBlocked("Build cancelled before approval.")
        files = {_relative(p): data for p, data in snapshot.items()}
        names = set(files).union(artifacts)
        if (not files or len(files) != len(snapshot) or set(files).intersection(artifacts)
                or set(folders).intersection(names)
                or any(parent in names for p in names.union(folders) for parent in p.parents)
                or any(type(data) is not bytes for data in files.values())):
            raise DevelopmentBlocked("Build requires distinct file inputs and fresh output paths.")
        hashes = {p.as_posix(): hashlib.sha256(data).hexdigest() for p, data in files.items()}
        tools = {str(p): _file(p.parent, Path(p.name)) for p in {Path(row[0]) for row in commands}}
        text, binary = {}, {}
        for path, data in files.items():
            name = path.as_posix()
            try:
                if b"\0" not in data:
                    text[name] = data.decode("utf-8")
                    continue
            except UnicodeDecodeError:
                pass
            binary[name] = {"sha256": hashes[name], "size": len(data)}
        proposal = {
            "command": "Build this exact draft in a disposable project directory",
            "warning": "Approve only trusted code and tools. Build scripts run with your OS permissions.",
            "commands": [list(row) for row in commands], "cwd": cwd.as_posix(), "timeout": timeout,
            "directories": [p.as_posix() for p in folders],
            "artifacts": [p.as_posix() for p in artifacts], "files": text, "binary_files": binary,
            "sha256": dict(hashes), "tool_sha256": {p: row["state"]["sha256"] for p, row in tools.items()},
        }
        if approve(proposal) is not True:
            raise DevelopmentBlocked("The build was not approved for these exact files and commands.")
        if files != {_relative(p): data for p, data in snapshot.items()}:
            raise DevelopmentBlocked("The approved snapshot changed before the build.")
        report = {"ok": False, "verified_behavior": False, "stages": [], "artifacts": {},
                  "input_count": len(files), "input_sha256": hashlib.sha256(
                      json.dumps([hashes, [p.as_posix() for p in folders]], sort_keys=True).encode()).hexdigest()}
        try:
            with tempfile.TemporaryDirectory(prefix="tc_build_") as folder:
                root = Path(folder).resolve() / "project"
                root.mkdir()
                status = _execute(root, commands, cwd, artifacts, files, hashes, tools,
                                  timeout, cancel_event, report, folders)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise DevelopmentBlocked("Failed to stage, contain or inspect the build.") from exc
        if files != {_relative(p): data for p, data in snapshot.items()}:
            raise DevelopmentBlocked("The snapshot changed during the build.")
        if status == "cancelled" or _stop_reason(math.inf, cancel_event):
            raise DevelopmentBlocked("Build cancelled.")
        report.update(status=status, ok=status == "passed")
        if not report["ok"]:
            report["error"] = "Project build failed: " + status.replace("_", " ")
        return report

    return check
