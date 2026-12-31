"""Offline disposable fixtures. Never build or run the user's project."""

import hashlib
import json
import os
from pathlib import Path
import sys
from time import sleep

import pytest

from tech_connector.services import development_build as builds
from tech_connector.services.development_checks import _system_clang

_SOURCE = Path("src/source.txt")
_DATA = {_SOURCE: b"input"}
_OUTPUT = "src/out/final.bin"


def python(code, *args):
    return [str(Path(sys._base_executable).resolve()), "-I", "-B", "-S", "-c",
            "from pathlib import Path\n" + code, *args]


def recipe(*commands):
    return {"cwd": "src", "commands": list(commands), "artifacts": [_OUTPUT]}


def approve(_proposal):
    return True


def test_review_binds_all_stages_binary_content_and_exact_inputs(monkeypatch):
    captured = []
    snapshot = {**_DATA, Path("src/image.dat"): b"\xff\x00"}
    monkeypatch.setenv("PARENT_TOKEN", "forbidden")
    build = recipe(
        python("import os, sys\nassert 'PARENT_TOKEN' not in os.environ\n"
               "assert sys.argv[1] == ';echo injection'\n"
               "Path('part').write_bytes(Path('source.txt').read_bytes())", ";echo injection"),
        python("Path('out/final.bin').write_bytes(Path('part').read_bytes() + Path('image.dat').read_bytes())"),
    )
    check = builds.approved_project_build(build, lambda request: captured.append(request) is None)
    result = check(snapshot)
    assert result["ok"] and not result["verified_behavior"], result
    assert result["artifacts"] == {_OUTPUT: hashlib.sha256(b"input\xff\x00").hexdigest()}
    assert [row["returncode"] for row in result["stages"]] == [0, 0]
    assert result["input_count"] == 2 and "src/source.txt" not in json.dumps(result)
    receipt, = captured
    assert receipt["commands"] == build["commands"] and receipt["cwd"] == "src"
    assert receipt["artifacts"] == [_OUTPUT] and receipt["files"] == {"src/source.txt": "input"}
    assert receipt["binary_files"]["src/image.dat"]["size"] == 2
    assert receipt["sha256"]["src/image.dat"] == hashlib.sha256(b"\xff\x00").hexdigest()
    assert check({**snapshot, _SOURCE: b"changed"})["input_sha256"] != result["input_sha256"]
    assert len(captured) == 2


def test_real_two_file_compile_and_link_without_running_the_result():
    clang = _system_clang()
    if not clang:
        pytest.skip("No trusted Clang toolchain.")
    linker = clang.with_name("lld-link.exe" if os.name == "nt" else "ld.lld")
    if not linker.is_file() or linker.resolve() != linker:
        pytest.skip("No adjacent trusted linker.")
    commands = [[str(clang), "-c", "-ffreestanding", "-fno-stack-protector", f"{name}.c", "-o", f"{name}.o"]
                for name in ("logic", "main")]
    args = (["/entry:entry", "/subsystem:console", "/nodefaultlib", "/out:out/final.bin"]
            if os.name == "nt" else ["-e", "entry", "-o", "out/final.bin"])
    check = builds.approved_project_build(recipe(*commands, [str(linker), *args, "main.o", "logic.o"]), approve)
    snapshot = {
        Path("src/shared.h"): b"int sum(int,int);",
        Path("src/logic.c"): b'#include "shared.h"\nint sum(int a,int b){return a+b;}',
        Path("src/main.c"): b'#include "shared.h"\nint entry(void){return sum(1,2);}',
    }
    result = check(snapshot)
    assert result["ok"] and len(result["stages"]) == 3 and not result["verified_behavior"], result
    snapshot[Path("src/main.c")] = b"int entry(void){return missing_symbol;}"
    result = check(snapshot)
    assert not result["ok"] and len(result["stages"]) == 2 and not result["artifacts"]
    assert "missing_symbol" in result["stages"][-1]["diagnostics"]


@pytest.mark.parametrize("decision", [None, 1, "yes", False])
def test_approval_requires_literal_true_before_process_start(monkeypatch, decision):
    monkeypatch.setattr(builds, "_stage", lambda *a: pytest.fail("Unapproved build"))
    check = builds.approved_project_build(recipe(python("pass")), lambda req: decision)
    with pytest.raises(builds.DevelopmentBlocked, match="not approved"):
        check(_DATA)


@pytest.mark.parametrize("settings", [
    {"commands": ["execute this"]}, {"commands": [["python", "-c", "pass"]]},
    {"artifacts": []}, {"artifacts": ["../outside"]}, {"cwd": "/tmp"},
    {"timeout": 0}, {"timeout": float("nan")}, {"shell": True},
])
def test_rejects_ambiguous_or_untrusted_settings(settings):
    with pytest.raises(ValueError):
        builds.approved_project_build({**recipe(python("pass")), **settings}, approve)


@pytest.mark.parametrize("script,status", [
    ("print('Build completed')", "missing_or_unsafe_artifact"),
    ("Path('out/final.bin').touch()", "empty_artifact"),
    ("Path('out/final.bin').mkdir()", "missing_or_unsafe_artifact"),
    ("import os; os.link('source.txt','out/final.bin')", "stale_input"),
    ("Path('source.txt').write_text('changed')", "stale_input"),
])
def test_changed_inputs_and_unproven_artifacts_never_pass(script, status):
    result = builds.approved_project_build(recipe(python(script)), approve)(_DATA)
    assert not result["ok"] and result["status"] == status and not result["artifacts"], result


def test_snapshot_mutation_and_existing_artifact_are_blocked():
    snapshot = dict(_DATA)

    def stale(_proposal):
        snapshot[_SOURCE] = b"modified"
        return True

    check = builds.approved_project_build(recipe(python("pass")), stale)
    with pytest.raises(builds.DevelopmentBlocked, match="changed"):
        check(snapshot)
    with pytest.raises(builds.DevelopmentBlocked, match="fresh"):
        check({**snapshot, Path(_OUTPUT): b"old"})


def test_failure_redacts_diagnostics_and_skips_remaining_stages():
    build = recipe(python("print('sensitive line'); print('error: invalid version password=private'); exit_code=1;"
                          "raise SystemExit(exit_code)"), python("raise AssertionError()"))
    result = builds.approved_project_build(build, approve)(_DATA)
    assert not result["ok"] and len(result["stages"]) == 1
    report = json.dumps(result)
    assert "sensitive" not in report and "private" not in report and "invalid version" in report


def test_timeout_and_output_limits_do_not_report_success(monkeypatch):
    check = builds.approved_project_build({**recipe(python("import time; time.sleep(8)")), "timeout": 0.35}, approve)
    assert check(_DATA)["status"] == "timeout"
    monkeypatch.setattr(builds, "_MAX_LOG", 1024)
    check = builds.approved_project_build(recipe(python("print('a'*32768)")), approve)
    assert check(_DATA)["status"] == "output_limit"


def test_cancellation_terminates_descendants_and_cleans_workspace(tmp_path):
    ready = tmp_path / "ready"
    escaped = tmp_path / "escaped"

    class Cancel:
        def is_set(self):
            return ready.exists()

    descendant = python(f"import time; Path({str(ready)!r}).write_text(str(Path.cwd())); "
                        f"time.sleep(0.5); Path({str(escaped)!r}).touch()")
    parent = python(f"import subprocess,time; subprocess.Popen({descendant!r}); time.sleep(5)")
    check = builds.approved_project_build(recipe(parent), approve, cancel_event=Cancel())
    with pytest.raises(builds.DevelopmentBlocked, match="cancelled"):
        check(_DATA)
    assert not Path(ready.read_text()).exists()
    sleep(0.65)
    assert not escaped.exists()


def test_explicit_empty_directories_are_part_of_the_approval():
    receipts = []
    command = python("assert Path('resources').is_dir(); Path('out/final.bin').write_bytes(b'ok')")
    check = builds.approved_project_build(recipe(command), lambda row: receipts.append(row) is None,
                                          directories=(Path("src/resources"),))
    assert check(_DATA)["ok"]
    assert receipts[0]["directories"] == ["src/resources"]
    with pytest.raises(ValueError):
        builds.approved_project_build(recipe(command), approve, directories=("../outside",))


def test_external_paths_and_arbitrary_logs_are_withheld():
    build = recipe(python("print('error: /home/private/user.txt');print('error: C:/Project/root');"
                          "print('full source log');raise SystemExit(1)"))
    result = builds.approved_project_build(build, approve)(_DATA)
    assert not result["ok"] and result["stages"][0]["diagnostics"] == ""


def test_timeout_terminates_the_build_tree(tmp_path):
    ready = tmp_path / "started"
    escaped = tmp_path / "survived"
    child = python(f"import time; Path({str(ready)!r}).touch(); time.sleep(1.7); "
                   f"Path({str(escaped)!r}).touch()")
    parent = python(f"import subprocess,time; subprocess.Popen({child!r}); time.sleep(5)")
    check = builds.approved_project_build({**recipe(parent), "timeout": 1.1}, approve)
    assert check(_DATA)["status"] == "timeout"
    assert ready.exists()
    sleep(1.1)
    assert not escaped.exists()


def test_cancellation_during_review_prevents_start(monkeypatch):
    import threading
    cancel = threading.Event()

    def approve_then_cancel(proposal):
        cancel.set()
        return True

    monkeypatch.setattr(builds, "_stage", lambda *a: pytest.fail("Cancelled before startup"))
    check = builds.approved_project_build(recipe(python("pass")), approve_then_cancel, cancel_event=cancel)
    with pytest.raises(builds.DevelopmentBlocked, match="cancelled"):
        check(_DATA)


def test_controller_commands_are_not_changed_by_the_approval_ui():
    def mutate(row):
        row["commands"][0][-1] = "raise SystemExit(10)"
        row["artifacts"][0] = "../unapproved.bin"
        return True

    checker = builds.approved_project_build(recipe(python("Path('out/final.bin').write_bytes(b'x')")), mutate)
    assert checker(_DATA)["ok"]


def test_native_tool_environment_keeps_system_paths_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("SystemDrive", "wrong-drive")
    monkeypatch.setenv("PYTHONPATH", "unreviewed-module")
    monkeypatch.setenv("CFLAGS", "-include injected.h")
    tool = Path(sys.executable).resolve()
    env = builds._environment([[str(tool)]], tmp_path)
    assert env["PATH"] == str(tool.parent)
    assert env["HOME"] == env["APPDATA"] == str(tmp_path)
    assert not {"CFLAGS", "PYTHONPATH"}.intersection(env)
    if os.name == "nt":
        system = Path(os.environ["SystemRoot"])
        assert env["SystemRoot"] == env["WINDIR"] == str(system)
        assert env["SystemDrive"] == system.drive != "wrong-drive"
    else:
        assert "SystemDrive" not in env
