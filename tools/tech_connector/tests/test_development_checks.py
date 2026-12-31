"""Offline checks for the controller's staged syntax diagnostics."""

import hashlib
from pathlib import Path
import subprocess

import pytest

from tech_connector.services import development_checks as checks


def test_python_json_checks_use_exact_bytes_without_running_sources(tmp_path):
    marker = tmp_path / "ran"
    data = f"from pathlib import Path\nPath({str(marker)!r}).touch()\n".encode()
    report = checks.syntax_check({Path("src/change.py"): data, Path("config.json"): b'{"x": 1}'})
    assert report["ok"] and not report["verified_behavior"] and not marker.exists()
    assert report["checked"] == ["config.json", "src/change.py"]
    assert report["details"][1]["sha256"] == hashlib.sha256(data).hexdigest()
    assert not report["unchecked"] and not checks.syntax_check({})["ok"]


def test_invalid_and_unsupported_are_distinct():
    result = checks.syntax_check({Path("invalid.py"): b"break", Path("invalid.json"): b"Infinity",
                                  Path("shader.usf"): b"unknown"})
    assert not result["ok"] and not result["verified_behavior"]
    assert result["checked"] == ["invalid.json", "invalid.py"]
    assert result["unchecked"] == ["shader.usf"]
    assert [row["status"] for row in result["details"]] == ["failed", "failed", "unchecked"]


def test_toml_parser_is_optional(monkeypatch):
    path = Path("data.toml")
    if checks.tomllib:
        assert checks.syntax_check({path: b'[app]\ntitle="Test"'})["ok"]
        assert checks.syntax_check({path: b"[app"})["details"][0]["status"] == "failed"
    monkeypatch.setattr(checks, "tomllib", None)
    result = checks.syntax_check({path: b"answer=42"})
    assert not result["ok"] and result["unchecked"] == ["data.toml"]


@pytest.mark.parametrize("path", ["C:/outside.py", "../escape.js", "/tmp/other.json"])
def test_paths_must_be_relative(path):
    with pytest.raises(ValueError):
        checks.syntax_check({Path(path): b"1"})


def test_javascript_uses_only_pinned_check_command(monkeypatch, tmp_path):
    node = tmp_path / "system" / "node"
    monkeypatch.setattr(checks, "_system_node", lambda: node)
    monkeypatch.setenv("NODE_OPTIONS", "--require=malicious")
    monkeypatch.setenv("NODE_PATH", str(tmp_path))
    data = b"export function () {}"

    def invoke(args, **options):
        assert args == [str(node), "--check", "--input-type=module", "-"]
        assert options["shell"] is False and options["input"] == data
        assert options["cwd"] == node.parent and set(options["env"]) <= {"SystemRoot"}
        assert options["timeout"] > 0
        return subprocess.CompletedProcess(args, 1, stderr=b"[stdin]:2\nsensitive\nSyntaxError: missing name\n")

    monkeypatch.setattr(checks.subprocess, "run", invoke)
    result = checks.syntax_check({Path("blueprints/--require.mjs"): data})
    row = result["details"][0]
    assert not result["ok"] and row["status"] == "failed" and row["line"] == 2
    assert "missing name" in row["error"] and "sensitive" not in str(result)


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("node", 10), None])
def test_missing_or_failed_node_never_confers_success(monkeypatch, error):
    monkeypatch.setattr(checks, "_system_node", lambda: Path("node") if error else None)

    def fail(*args, **kwargs):
        if error is None:
            pytest.fail("No system node was available.")
        raise error

    monkeypatch.setattr(checks.subprocess, "run", fail)
    result = checks.syntax_check({Path("entry.js"): b"true"})
    assert not result["ok"] and result["unchecked"] == ["entry.js"]


def test_installed_node_never_executes_code_or_preloads_project_files(monkeypatch, tmp_path):
    if checks._system_node() is None:
        pytest.skip("No trusted Node.js installation.")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NODE_OPTIONS", "--require=./forbidden.cjs")
    (tmp_path / "forbidden.cjs").write_text("throw Error('preloaded')")
    for ext, source in [("mjs", b"export const n = 1;"), ("cjs", b"module.exports = 2;"), ("js", b"")]:
        path = Path("sample." + ext)
        result = checks.syntax_check({path: source + b"throw Error('executed')"})
        assert result["ok"] and not result["verified_behavior"], result
        invalid = checks.syntax_check({path: b"const n = ;"})
        assert not invalid["ok"] and invalid["details"][0]["status"] == "failed", invalid


@pytest.mark.parametrize("suffix", [".uproject", ".uplugin", ".asmdef", ".asmref"])
def test_json_descriptors_keep_the_real_filename_and_hash(suffix):
    path = Path("project/Descriptor" + suffix)
    data = b'{"Version": 1}'
    report = checks.syntax_check({path: data})
    assert report["ok"] and report["checked"] == [path.as_posix()]
    row, = report["details"]
    assert row["check"] == "json_parse" and row["sha256"] == hashlib.sha256(data).hexdigest()
    assert not checks.syntax_check({path: b'{"Version": NaN}'})["ok"]


def test_yaml_compose_only_and_parser_absence(monkeypatch):
    path = Path("meta.yml")
    if checks.yaml:
        data = b"---\nx: !custom-type [1, 2]\n---\n!!python/object:forbidden.Test {}"
        assert checks.syntax_check({path: data})["ok"]
        row, = checks.syntax_check({path: data + b"\n---\nprivate: ["})["details"]
        assert row["status"] == "failed" and "private" not in row["error"] and row["line"] > 3
    monkeypatch.setattr(checks, "yaml", None)
    assert checks.syntax_check({path: b"foo: bar"})["unchecked"] == ["meta.yml"]


def test_xml_never_expands_external_or_internal_entities():
    assert checks.syntax_check({Path("form.ui"): b"<!DOCTYPE UI><ui/>",
                                Path("app.csproj"): b"<Project/>"})["ok"]
    path = Path("rig.xml")
    for data in (b'<!DOCTYPE x [<!ENTITY e "data">]><x>&e;</x>',
                 b'<!DOCTYPE x SYSTEM "file:///external"><x/>'):
        report = checks.syntax_check({path: data})
        assert not report["ok"] and report["unchecked"] == ["rig.xml"]
    assert checks.syntax_check({path: b"<x>"})["details"][0]["status"] == "failed"


def test_go_requires_a_package_and_does_not_accept_fragments(monkeypatch):
    monkeypatch.setattr(checks, "_system_gofmt", lambda: Path("gofmt"))
    monkeypatch.setattr(checks.subprocess, "run", lambda *args, **kwargs: pytest.fail("No package."))
    for data in (b"", b"// package x\nx := 2", b"/* package z */\nfunc main() {}"):
        assert checks.syntax_check({Path("foo.go"): data})["details"][0]["status"] == "failed"


def test_installed_gofmt_checks_exact_staged_file_without_project_access(monkeypatch, tmp_path):
    if checks._system_gofmt() is None:
        pytest.skip("No trusted gofmt installation.")
    monkeypatch.chdir(tmp_path)
    path = Path("code.go")
    path.write_bytes(b"package broken\nfunc (")
    source = b'// header\n/* license */ package main\nimport "not/a/real/module"\nfunc main(){panic(0)}'
    result = checks.syntax_check({path: source})
    assert result["ok"] and not result["verified_behavior"], result
    row, = checks.syntax_check({path: b"package test\nfunc bad( {"})["details"]
    assert row["status"] == "failed" and row["line"] == 2, row
    assert path.read_bytes() == b"package broken\nfunc ("


def test_compiler_requires_real_boolean_opt_in_and_self_contained_input(monkeypatch):
    def forbidden():
        pytest.fail("Must refuse before invoking any compiler.")

    monkeypatch.setattr(checks, "_system_clang", forbidden)
    path = Path("logic.cpp")
    files = {path: b"int value = 3;"}
    for value in (False, "true", 1):
        assert checks.syntax_check(files, compiler=value)["unchecked"] == ["logic.cpp"]
    for data in (b'#include "local.h"', b'%:include "other.h"', b'??=pragma once',
                 b'__has_include("x")', b'_Pragma("bad")', b'__pragma(message("bad"))',
                 b'export module game;', b'import "x";', b'im\\\nport "x";',
                 b'asm(".incbin path");', b'#embed "other"'):
        report = checks.syntax_check({path: data}, compiler=True)
        assert not report["ok"] and report["unchecked"] == ["logic.cpp"]


def test_compiler_never_uses_source_paths_or_build_configuration(monkeypatch, tmp_path):
    compiler = tmp_path / "tools" / "clang"
    monkeypatch.setattr(checks, "_system_clang", lambda: compiler)
    monkeypatch.setenv("CPATH", str(tmp_path))
    data = b"int main(void) { return 1; }"

    def invoke(args, **options):
        assert args[:4] == [str(compiler), "-cc1", "-fsyntax-only", "-x"]
        assert args[-1] == "-" and "-nostdsysteminc" in args and "-nobuiltininc" in args
        assert all("plugin" not in arg for arg in args)
        assert options["shell"] is False and options["input"] == data
        assert options["cwd"] == compiler.parent and set(options["env"]) <= {"SystemRoot"}
        return subprocess.CompletedProcess(args, 1, stderr=b"error: bad option")

    monkeypatch.setattr(checks.subprocess, "run", invoke)
    report = checks.syntax_check({Path("plugin/-load.c"): data}, compiler=True)
    assert report["unchecked"] == ["plugin/-load.c"]


@pytest.mark.parametrize("suffix", [".c", ".cpp"])
def test_installed_clang_frontend_without_linking_or_running(monkeypatch, tmp_path, suffix):
    if checks._system_clang() is None:
        pytest.skip("No trusted Clang installation.")
    monkeypatch.chdir(tmp_path)
    path = Path("unit" + suffix)
    source = b"int increment(int n) { return n + 1; }"
    result = checks.syntax_check({path: source}, compiler=True)
    assert result["ok"] and not result["verified_behavior"], result
    assert result["details"][0]["sha256"] == hashlib.sha256(source).hexdigest()
    row, = checks.syntax_check({path: b"int x = missing_name;"}, compiler=True)["details"]
    assert row["status"] == "failed" and row["line"] == 1, row
    assert not list(tmp_path.iterdir())
