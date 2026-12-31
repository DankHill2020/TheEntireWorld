"""Syntax diagnostics for staged text. No project commands or module execution."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from xml.parsers import expat

from .development_workspace import _check_syntax, _relative, _text

try:
    import tomllib
except ImportError:  # Embedded Python before 3.11
    tomllib = None

try:
    import yaml
except ImportError:  # Optional in embedded runtimes
    yaml = None


def _system_tool(*locations: str) -> Path | None:
    """Never search PATH, local package binaries or user-managed installations."""
    for location in locations:
        tool = Path(location)
        try:
            if not tool.is_absolute() or not tool.is_file() or tool.resolve(strict=True) != tool:
                continue
            if os.name != "nt":
                if any(info.st_uid or info.st_mode & 0o022
                       for info in (part.stat() for part in (tool, *tool.parents))):
                    continue
            return tool
        except (OSError, RuntimeError):
            continue
    return None


def _system_node() -> Path | None:
    return _system_tool("C:/Program Files/nodejs/node.exe" if os.name == "nt" else "/usr/bin/node")


def _system_gofmt() -> Path | None:
    if os.name == "nt":
        return _system_tool("C:/Program Files/Go/bin/gofmt.exe")
    return _system_tool("/usr/local/go/bin/gofmt", "/usr/bin/gofmt")


def _system_clang() -> Path | None:
    if os.name == "nt":
        vs = "C:/Program Files/Microsoft Visual Studio/2022"
        return _system_tool(
            "C:/Program Files/LLVM/bin/clang.exe",
            *(f"{vs}/{edition}/VC/Tools/Llvm/x64/bin/clang.exe"
              for edition in ("Community", "Professional", "Enterprise", "BuildTools")),
        )
    return _system_tool("/usr/bin/clang", *(f"/usr/lib/llvm-{v}/bin/clang" for v in range(22, 13, -1)))


def _run_parser(tool: Path, flags: list[str], data: bytes) -> subprocess.CompletedProcess | None:
    # No project cwd or path arguments, PATH search, preloads, flags from the user,
    # inherited credentials or executable project configuration.
    env = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" and "SystemRoot" in os.environ else {}
    try:
        return subprocess.run(
            [str(tool), *flags], input=data, cwd=tool.parent, env=env, timeout=10, shell=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _javascript(data: bytes, suffix: str) -> dict:
    node = _system_node()
    if node is None:
        return {"status": "unchecked", "error": "No trusted system Node.js installation."}
    mode = {".mjs": "module", ".cjs": "commonjs"}.get(suffix)
    arguments = ["--check"]
    if mode:
        arguments.append("--input-type=" + mode)
    arguments.append("-")
    result = _run_parser(node, arguments, data)
    if result is None:
        return {"status": "unchecked", "error": "Node.js syntax check unavailable or timed out."}
    if result.returncode == 0:
        return {"status": "passed"}
    # Do not return echoed source lines, absolute paths or a runtime stack trace.
    stderr = result.stderr.decode("utf-8", errors="replace")
    message = re.search(r"^SyntaxError: (.+)", stderr, re.MULTILINE)
    if not message:
        return {"status": "unchecked", "error": "Node.js could not check this input."}
    location = re.search(r"^\[stdin\]:(\d+)", stderr, re.MULTILINE)
    return {"status": "failed", "error": message[0].strip()[:300],
            "line": int(location[1]) if location else None}


def _source_result(result: subprocess.CompletedProcess | None, diagnostic: str, name: str) -> dict:
    if result is None or result.returncode not in {0, 1, 2}:
        return {"status": "unchecked", "error": f"{name} failed to start, crashed or timed out."}
    if result.returncode == 0:
        return {"status": "passed"}
    message = re.search(diagnostic, result.stderr.decode("utf-8", errors="replace"), re.MULTILINE)
    if not message:
        return {"status": "unchecked", "error": f"{name} could not check this input."}
    return {"status": "failed", "line": int(message[1]), "column": int(message[2]),
            "error": message[3].strip()[:240]}


def _go(data: bytes) -> dict:
    text = _text(data)
    tool = _system_gofmt()
    if tool is None:
        return {"status": "unchecked", "error": "No trusted gofmt installation."}
    # gofmt on stdin accepts statement fragments. Require a complete Go file.
    for token in re.finditer(r"//[^\n]*|/\*[\s\S]*?\*/|\S+", text):
        if not token[0].startswith(("//", "/*")):
            if not re.match(r"package\b", token[0]):
                return {"status": "failed", "error": "Expected Go package declaration."}
            break
    else:
        return {"status": "failed", "error": "Expected Go package declaration."}
    return _source_result(_run_parser(tool, [], data),
                          r"^<standard input>:(\d+):(\d+): (.+)", "gofmt")


_C_FAMILY = {".c", ".cc", ".cpp", ".cxx"}
# Deliberately conservative even in comments/literals. A preprocessor directive,
# line splice, intrinsic, pragma or module can introduce a file system dependency.
_EXTERNAL_INPUT = re.compile(
    r"#|%:|\?\?|\\[ \t\v\f]*(?:\r|\n)|__|_Pragma|\b(?:module|import|asm)\b"
)


def _clang(data: bytes, suffix: str) -> dict:
    if _EXTERNAL_INPUT.search(_text(data)):
        return {"status": "unchecked", "error": "Only self-contained C/C++ without directives, "
                "splices, intrinsics, modules or assembly is supported."}
    tool = _system_clang()
    if tool is None:
        return {"status": "unchecked", "error": "No trusted Clang installation."}
    language = "c" if suffix == ".c" else "c++"
    # Direct frontend invocation bypasses the driver, config, linker and build system.
    flags = ["-cc1", "-fsyntax-only", "-x", language, "-std=" + language + "17",
             "-nobuiltininc", "-nostdsysteminc", "-ferror-limit", "4", "-"]
    return _source_result(_run_parser(tool, flags, data),
                          r"^<stdin>:(\d+):(\d+): (?:fatal )?error: (.+)", "Clang")


def _yaml(text: str) -> dict:
    if yaml is None:
        return {"status": "unchecked", "error": "No YAML parser available."}
    try:
        # Compose the node graph only. Never construct objects from YAML tags.
        for _ in yaml.compose_all(text, Loader=yaml.BaseLoader):
            pass
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        return {"status": "failed", "error": "Invalid YAML.",
                "line": mark.line + 1 if mark else None, "column": mark.column + 1 if mark else None}
    return {"status": "passed"}


def _xml(text: str) -> dict:
    def reject_entity(*_):
        raise ValueError("XML entity declarations and external resources are unsupported.")

    def check_doctype(name, system_id, public_id, internal_subset):
        if system_id or public_id or internal_subset:
            reject_entity()

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = check_doctype
    parser.EntityDeclHandler = reject_entity
    parser.ExternalEntityRefHandler = reject_entity
    try:
        parser.Parse(text, True)
    except expat.ExpatError as error:
        return {"status": "failed", "error": str(error), "line": error.lineno}
    except ValueError as error:
        return {"status": "unchecked", "error": str(error)}
    return {"status": "passed"}


def _check_file(path: Path, data: bytes, *, compiler: bool = False) -> dict:
    suffix = path.suffix.casefold()
    if suffix in {".uproject", ".uplugin", ".asmdef", ".asmref"}:
        return {**_check_syntax(path.with_suffix(".json"), data), "path": path.as_posix()}
    row = _check_syntax(path, data)
    try:
        if suffix == ".toml":
            if tomllib is None:
                return {**row, "error": "TOML parser unavailable."}
            row["check"] = "toml_parse"
            tomllib.loads(_text(data))
            row["status"] = "passed"
        elif suffix in {".js", ".mjs", ".cjs"}:
            row["check"] = "node_check"
            _text(data)
            row.update(_javascript(data, suffix))
        elif suffix in {".yaml", ".yml"}:
            row["check"] = "yaml_compose"
            row.update(_yaml(_text(data)))
        elif suffix in {".xml", ".ui", ".xaml", ".csproj", ".vcxproj", ".qrc", ".resx", ".svg"}:
            row["check"] = "xml_parse"
            row.update(_xml(_text(data)))
        elif suffix == ".go":
            row["check"] = "gofmt_parse"
            row.update(_go(data))
        elif suffix in _C_FAMILY:
            if compiler is not True:
                return {**row, "error": "C/C++ requires explicit compiler opt-in."}
            row["check"] = "clang_c17" if suffix == ".c" else "clang_cpp17"
            row.update(_clang(data, suffix))
    except (ValueError, OverflowError, RecursionError) as error:
        row.update(status="failed", error=str(error))
    return row


def syntax_check(files: dict[Path, bytes], *, compiler: bool = False) -> dict:
    """Inspect the exact supplied bytes. Missing validators never confer a pass."""
    rows = [_check_file(_relative(path), data, compiler=compiler) for path, data in sorted(files.items())]
    return {
        "ok": bool(rows) and all(row["status"] == "passed" for row in rows),
        "details": rows,
        "checked": [row["path"] for row in rows if row["status"] != "unchecked"],
        "unchecked": [row["path"] for row in rows if row["status"] == "unchecked"],
        "verified_behavior": False,
    }
