"""Offline checks for the explicit development file set and staged changes."""

import codecs
import hashlib
import json
import os
from pathlib import Path

import pytest

from tech_connector.services.development_workspace import (
    DevelopmentSourceChanged,
    DevelopmentWorkspace,
    ProjectBuildInputs,
)


@pytest.fixture
def project(tmp_path):
    readable = {Path("ref.txt"): b"do not change\n"}
    writable = {Path("src/data.json"): b'{"mode": "draft"}\n', Path("new/use.py"): None}
    (tmp_path / "src").mkdir()
    (tmp_path / "ref.txt").write_bytes(readable[Path("ref.txt")])
    (tmp_path / "src/data.json").write_bytes(writable[Path("src/data.json")])
    (tmp_path / "other.txt").write_bytes(b"do not change\n")
    return DevelopmentWorkspace(tmp_path, readable=readable, writable=writable)


def test_only_the_reviewed_files_are_visible(project, tmp_path):
    assert [row["path"] for row in project.list_files()["files"]] == [
        "new/use.py", "ref.txt", "src/data.json",
    ]
    assert project.list_files("use")["files"] == [
        {"path": "new/use.py", "writable": True, "exists": False, "changed": False},
    ]
    assert project.search("do not")["matches"] == [
        {"path": "ref.txt", "line": 1, "text": "do not change"},
    ]
    with pytest.raises(ValueError):
        project.read("other.txt")
    with pytest.raises(ValueError):
        project.read("new/use.py")
    with pytest.raises(ValueError):
        project.replace("ref.txt", "change", "overwrite")
    with pytest.raises(ValueError):
        project.read(str(tmp_path / "ref.txt"))
    assert project.changes() == {}


def test_each_edit_sees_the_previous_change_and_never_touches_disk(project, tmp_path):
    assert project.replace(r"src\data.json", "draft", "temporary")["changed"]
    with pytest.raises(ValueError):
        project.replace("src/data.json", "draft", "peer")
    project.replace("src/data.json", "temporary", "published")
    project.replace("new/use.py", "", "raise RuntimeError('never execute me')\n")
    assert project.read("src/data.json")["text"] == '{"mode": "published"}\n'
    assert project.search("temporary")["matches"] == []
    assert project.search("never")["matches"][0]["path"] == "new/use.py"
    assert project.list_files("new/")["files"][0]["exists"]
    assert not (tmp_path / "new").exists()
    assert (tmp_path / "src/data.json").read_bytes() == b'{"mode": "draft"}\n'
    evidence = json.loads(json.dumps(project.verify()))
    assert evidence["ok"] and not evidence["verified_behavior"]
    assert [r["check"] for r in evidence["results"]] == ["python_compile", "json_parse"]
    for row in evidence["results"]:
        assert row["sha256"] == hashlib.sha256(project.changes()[Path(row["path"])]).hexdigest()
    assert not project.replace("src/data.json", "published", "draft")["changed"]
    changes = project.changes()
    assert set(changes) == {Path("new/use.py")}
    changes.clear()
    assert project.changes()


def test_ambiguous_or_nontext_edits_do_not_change_the_candidate(project):
    project.replace("new/use.py", "", "aaaa")
    for before, after in (("aaa", "1"), ("", "2"), ("aaaa", "aaaa"),
                          ("missing", "3"), ("aaaa", "\x00"), (1, "b")):
        with pytest.raises(ValueError):
            project.replace("new/use.py", before, after)
    assert project.read("new/use.py")["text"] == "aaaa"


def test_utf8_newlines_and_non_python_text_are_preserved(tmp_path):
    path = Path("Editor.cpp")
    data = codecs.BOM_UTF8 + 'auto message = "Olá";\r\nreturn 1;'.encode("utf-8")
    (tmp_path / path).write_bytes(data)
    inputs = {path: data}
    workspace = DevelopmentWorkspace(tmp_path, readable={}, writable=inputs)
    inputs.clear()
    workspace.replace("Editor.cpp", "return 1;", "Log(message);\nreturn 2;")
    assert workspace.changes()[path] == data.replace(b"return 1;", b"Log(message);\r\nreturn 2;")
    evidence = workspace.verify()
    assert not evidence["ok"] and not evidence["verified_behavior"]
    assert evidence["results"][0]["status"] == "unchecked"


def test_syntax_checks_cover_every_staged_file_without_claiming_behavior(project):
    assert not project.verify()["ok"]
    project.replace("new/use.py", "", "return 1")
    project.replace("src/data.json", '"draft"', "NaN")
    failed = project.verify()
    assert not failed["ok"] and not failed["verified_behavior"]
    assert [r["status"] for r in failed["results"]] == ["failed", "failed"]
    project.replace("new/use.py", "return 1", "x = 1")
    project.replace("src/data.json", "NaN", "1")
    assert project.verify()["ok"]


def test_pagination_reaches_every_match_and_final_line(tmp_path):
    files = {Path(f"note{i:03d}.txt"): b"first\nline\nlast" for i in range(127)}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    workspace = DevelopmentWorkspace(tmp_path, readable=files, writable={})
    for callback, field in ((workspace.list_files, "files"), (workspace.search, "matches")):
        paths, offset = [], 0
        while offset is not None:
            result = callback("line" if field == "matches" else "note", offset=offset)
            paths.extend(row["path"] for row in result[field])
            offset = result["next_offset"]
        assert paths == [name.as_posix() for name in files]
    first = workspace.read("note003.txt", count=2)
    last = workspace.read("note003.txt", start=first["next_start"])
    assert first["text"] + last["text"] == "first\nline\nlast"
    assert last["next_start"] is None


@pytest.mark.parametrize("value", ["../escape.py", "sub/../ref.txt", "/ref.txt", r"C:\ref.txt",
                                   r"\\server\share\file.py", "ref.txt:other", "", ".", "NUL.txt"])
def test_path_aliases_are_refused_at_approval_and_use(project, tmp_path, value):
    with pytest.raises(ValueError):
        DevelopmentWorkspace(tmp_path, readable={}, writable={value: None})
    with pytest.raises(ValueError):
        project.read(value)


@pytest.mark.parametrize("change", ["new", "deleted", "edit", "replace"])
def test_reject_changed_destination_and_source_even_when_contents_match(project, tmp_path, change):
    project.replace("new/use.py", "", "x = 4\n")
    dependency = tmp_path / "ref.txt"
    if change == "new":
        (tmp_path / "new").mkdir()
        (tmp_path / "new/use.py").write_text("x = 4\n")
    elif change == "deleted":
        dependency.unlink()
    elif change == "edit":
        dependency.write_text("do not change!")
    else:
        peer = tmp_path / "peer"
        peer.write_bytes(dependency.read_bytes())
        stamp = dependency.stat()
        os.utime(peer, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        os.replace(peer, dependency)
    for action in (project.verify, project.changes, project.list_files):
        with pytest.raises(RuntimeError):
            action()


def test_wrong_snapshot_is_not_treated_as_an_unsaved_edit(tmp_path):
    path = Path("code.py")
    (tmp_path / path).write_bytes(b"current")
    with pytest.raises(RuntimeError):
        DevelopmentWorkspace(tmp_path, readable={path: b"earlier"}, writable={})
    with pytest.raises(RuntimeError):
        DevelopmentWorkspace(tmp_path, readable={}, writable={path: None})
    with pytest.raises(ValueError):
        DevelopmentWorkspace(tmp_path, readable={path: b"current"}, writable={path: None})
    with pytest.raises(ValueError):
        DevelopmentWorkspace(tmp_path, readable={}, writable={"new.py": None, "new.py/asset.py": None})


def test_linked_sources_are_not_edit_targets(tmp_path):
    data = b"initial"
    original = tmp_path / "origin.txt"
    original.write_bytes(data)
    os.link(original, tmp_path / "alias.txt")
    with pytest.raises(ValueError):
        DevelopmentWorkspace(tmp_path, readable={}, writable={Path("alias.txt"): data})


def test_load_exact_files_then_copy_a_fresh_snapshot(tmp_path):
    (tmp_path / "readme.md").write_bytes(b"reference")
    (tmp_path / "not-approved.md").write_bytes(b"other")
    (tmp_path / "run.py").write_bytes(b"run()")
    workspace = DevelopmentWorkspace.from_files(
        tmp_path, readable=["readme.md"], writable=[Path("run.py"), "src/new.ts"]
    )
    prior = {Path("readme.md"): b"reference", Path("run.py"): b"run()"}
    assert workspace.snapshot() == prior
    workspace.replace("src/new.ts", "", "run();")
    workspace.replace("run.py", "run()", "play()")
    current = workspace.snapshot()
    assert current == {**prior, Path("run.py"): b"play()", Path("src/new.ts"): b"run();"}
    current.clear()
    assert len(workspace.snapshot()) == 3
    (tmp_path / "readme.md").write_bytes(b"changed")
    with pytest.raises(RuntimeError):
        workspace.snapshot()


@pytest.mark.parametrize("path", [
    ".env", ".env.sample", "auth/.profile.py", ".git/config.py", "app.key", "auth/credentials.json",
    "App/Config/service_account.json", "api-token.txt", "Intermediate/script.py", "_tc_validation/t.py",
    "node_modules/lib/index.js", "build/t.py", "Saved/App.json", "*.py", "clip.fbx", "db.sqlite",
])
def test_sensitive_private_generated_and_non_code_paths_blocked_before_read(tmp_path, monkeypatch, path):
    from tech_connector.services import development_workspace as module

    def unexpected(*args, **kwargs):
        pytest.fail("A rejected manifest triggered a disk read.")

    monkeypatch.setattr(module, "inspect_project_output", unexpected)
    with pytest.raises(ValueError):
        DevelopmentWorkspace.from_files(tmp_path, readable=["other.py"], writable=[path])
    with pytest.raises(ValueError):
        DevelopmentWorkspace(tmp_path, readable={}, writable={path: None})


@pytest.mark.parametrize("data", [
    b'{"api_key":"fixture"}', b"authorization: Bearer example", b"\x00binary",
    b"\xff", b"-----BEGIN " + b"PRIVATE KEY-----",
])
def test_reject_sensitive_or_invalid_source_bytes(tmp_path, data):
    (tmp_path / "settings.json").write_bytes(data)
    with pytest.raises(ValueError):
        DevelopmentWorkspace.from_files(tmp_path, readable=["settings.json"])


def test_loading_manifest_refuses_ambiguous_or_missing_inputs(tmp_path):
    (tmp_path / "owner.py").write_text("hello()")
    with pytest.raises(ValueError):
        DevelopmentWorkspace.from_files(tmp_path, readable=["unknown.py"])
    with pytest.raises(ValueError):
        DevelopmentWorkspace.from_files(tmp_path, readable=["owner.py"], writable=["owner.py"])
    os.link(tmp_path / "owner.py", tmp_path / "alias.py")
    with pytest.raises(ValueError):
        DevelopmentWorkspace.from_files(tmp_path, writable=["owner.py"])


def test_replacement_during_initial_load_requires_a_new_snapshot(tmp_path, monkeypatch):
    from tech_connector.services import development_workspace as module

    target = tmp_path / "entry.py"
    target.write_text("initial")
    original_inspect = module.inspect_project_output

    def swap_after_capture(root, name, **options):
        result = original_inspect(root, name, **options)
        if "capture" in options:
            peer = tmp_path / "other"
            peer.write_bytes(target.read_bytes())
            os.replace(peer, target)
        return result

    monkeypatch.setattr(module, "inspect_project_output", swap_after_capture)
    with pytest.raises(RuntimeError):
        DevelopmentWorkspace.from_files(tmp_path, writable=["entry.py"])


def test_build_inputs_are_private_and_preserve_drafts_references_and_binary_data(tmp_path):
    (tmp_path / "src/empty").mkdir(parents=True)
    (tmp_path / "src/scene.bin").write_bytes(b"\xff\x00\x19")
    (tmp_path / "src/game.py").write_bytes(b"before")
    (tmp_path / "spec.txt").write_bytes(b"reference")
    (tmp_path / "go.mod").write_bytes(b"module demo")
    (tmp_path / "outside.txt").write_bytes(b"unselected")
    workspace = DevelopmentWorkspace.from_files(
        tmp_path, writable=["src/game.py", "new/code.py"], readable=["spec.txt"]
    )
    inputs = ProjectBuildInputs(tmp_path, ["src", Path("go.mod")])
    workspace.replace("src/game.py", "before", "after")
    workspace.replace("new/code.py", "", "new")
    snapshot = workspace.snapshot()
    result = inputs.overlay(snapshot)
    assert result == {**snapshot, Path("src/scene.bin"): b"\xff\x00\x19", Path("go.mod"): b"module demo"}
    assert result[Path("src/game.py")] == b"after"
    assert inputs.directories == (Path("src"), Path("src/empty"))
    result.clear()
    assert inputs.overlay({})[Path("src/game.py")] == b"before"
    assert ProjectBuildInputs(tmp_path, ()).overlay(snapshot) == snapshot
    assert workspace.snapshot() == snapshot and Path("src/scene.bin") not in snapshot
    assert (tmp_path / "src/game.py").read_bytes() == b"before"
    (tmp_path / "outside.txt").write_bytes(b"unrelated")
    inputs.require_current()


@pytest.mark.parametrize("change", ["edit", "replace", "add", "remove", "directory", "link", "hidden"])
def test_build_tree_membership_and_revisions_are_rechecked(tmp_path, change):
    (tmp_path / "data").mkdir()
    target = tmp_path / "data/image.bin"
    target.write_bytes(b"old")
    inputs = ProjectBuildInputs(tmp_path, ["."])
    assert inputs.overlay({}) == {Path("data/image.bin"): b"old"}
    if change in {"edit", "replace"}:
        stamp = target.stat()
        if change == "edit":
            target.write_bytes(b"new")
        else:
            peer = tmp_path / "replacement"
            peer.write_bytes(target.read_bytes())
            os.replace(peer, target)
        os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    elif change == "remove":
        target.unlink()
    elif change == "directory":
        (tmp_path / "empty").mkdir()
    elif change == "link":
        os.link(target, tmp_path / "alias")
    else:
        (tmp_path / ("data/.env" if change == "hidden" else "data/new.bin")).write_bytes(b"new")
    with pytest.raises(DevelopmentSourceChanged):
        inputs.require_current()
    with pytest.raises(DevelopmentSourceChanged):
        inputs.overlay({})


@pytest.mark.parametrize("bad", [
    None, "source", [1], ["../escape"], ["src/../code"], ["/absolute"], [r"C:\workspace"],
    ["src", "src"], ["src", "src/file.py"], ["src:alias"], ["nul.txt"], ["missing"],
])
def test_build_input_manifest_rejects_invalid_scope(tmp_path, bad):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/file.py").write_bytes(b"pass")
    with pytest.raises(ValueError):
        ProjectBuildInputs(tmp_path, bad)


@pytest.mark.parametrize("name", [".env", "api-key.json", "auth.p12", "build", ".git"])
def test_recursive_inputs_fail_closed_on_sensitive_or_generated_descendants(tmp_path, name):
    (tmp_path / "ok.bin").write_bytes(b"\x00")
    (tmp_path / name).write_bytes(b"private")
    with pytest.raises(ValueError):
        ProjectBuildInputs(tmp_path, ["."])


def test_build_inputs_reject_hardlinks_and_sensitive_content_in_binary_files(tmp_path):
    (tmp_path / "input.bin").write_bytes(b'\xff\x00{"api_key":"fixture"}')
    with pytest.raises(ValueError):
        ProjectBuildInputs(tmp_path, ["input.bin"])
    (tmp_path / "input.bin").write_bytes(b"binary")
    os.link(tmp_path / "input.bin", tmp_path / "alias.bin")
    with pytest.raises(ValueError):
        ProjectBuildInputs(tmp_path, ["input.bin"])


def test_build_inputs_reject_redirected_directories(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/lib.cpp").write_bytes(b"source")
    try:
        (tmp_path / "redirect").symlink_to(tmp_path / "src", target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Directory symlinks unavailable: {error}")
    for sel in (["."], ["redirect"], ["redirect/lib.cpp"]):
        with pytest.raises(ValueError):
            ProjectBuildInputs(tmp_path, sel)


def test_build_overlay_rejects_unsafe_or_conflicting_staged_names(tmp_path):
    (tmp_path / "source.py").write_bytes(b"source")
    (tmp_path / "folder.py").mkdir()
    inputs = ProjectBuildInputs(tmp_path, ["."])
    for snapshot in ({Path("../escape.py"): b""}, {Path("SOURCE.py"): b"alias"},
                     {Path("folder.py"): b"file"}, {Path("file.py"): bytearray()},
                     {Path("file.py/x.py"): b"x", Path("file.py"): b"parent"}):
        with pytest.raises(ValueError):
            inputs.overlay(snapshot)


def test_build_capture_detects_concurrent_membership_change_and_cancellation(tmp_path, monkeypatch):
    from threading import Event
    from tech_connector.services import development_workspace as module

    (tmp_path / "main.cpp").write_bytes(b"source")
    cancelled = Event()
    current = ProjectBuildInputs(tmp_path, ["."], cancel_event=cancelled)
    cancelled.set()
    with pytest.raises(DevelopmentSourceChanged, match="cancelled"):
        current.require_current()
    with pytest.raises(DevelopmentSourceChanged, match="cancelled"):
        ProjectBuildInputs(tmp_path, ["."], cancel_event=cancelled)
    inspect = module.inspect_project_output

    def add_during_capture(*args, **kwargs):
        result = inspect(*args, **kwargs)
        (tmp_path / "new.hpp").write_bytes(b"new")
        return result

    monkeypatch.setattr(module, "inspect_project_output", add_during_capture)
    with pytest.raises(DevelopmentSourceChanged):
        ProjectBuildInputs(tmp_path, ["."])
