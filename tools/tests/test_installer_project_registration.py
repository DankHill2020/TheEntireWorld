import hashlib
import json

import pytest

from tech_connector.installers.project_registration import (
    merge_packaged_tools_into_project,
    register_bundled_tools,
    register_existing_project,
)


def _write_combined_package(root, files):
    entries = []
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        encoded = path.read_bytes()
        entries.append({
            "path": relative,
            "size": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest(),
        })
    (root / "official_tools_bundle.json").write_text("{}", encoding="utf-8")
    manifest_bytes = b"{}"
    entries.append({
        "path": "official_tools_bundle.json",
        "size": len(manifest_bytes),
        "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    })
    (root / "PACKAGE_MANIFEST.json").write_text(json.dumps({
        "schema_version": 1,
        "tier": "combined",
        "files": entries,
    }), encoding="utf-8")


def test_register_existing_project_merges_local_settings_without_writing_project(tmp_path):
    project = tmp_path / "Existing Project"
    project.mkdir()
    marker = project / "user-file.txt"
    marker.write_text("unchanged", encoding="utf-8")
    original = {"recent_projects": [str(tmp_path / "Older")], "theme": "dark"}
    saved = []

    result = register_existing_project(
        str(project),
        load_settings_fn=lambda: dict(original),
        save_settings_fn=lambda settings: saved.append(dict(settings)),
    )

    assert result == project.resolve()
    assert saved[0]["active_project"] == str(project.resolve())
    assert saved[0]["tools_project_dir"] == str(project.resolve())
    assert saved[0]["recent_projects"][0] == str(project.resolve())
    assert saved[0]["theme"] == "dark"
    assert marker.read_text(encoding="utf-8") == "unchanged"
    assert list(project.iterdir()) == [marker]


def test_register_existing_project_rejects_a_missing_directory(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        register_existing_project(
            str(tmp_path / "missing"),
            load_settings_fn=dict,
            save_settings_fn=lambda _settings: None,
        )


def test_register_bundled_tools_keeps_the_bundle_separate_from_projects(tmp_path):
    bundle = tmp_path / "installed" / "tools"
    bundle.mkdir(parents=True)
    (bundle / "official_tools_bundle.json").write_text("{}", encoding="utf-8")
    saved = []

    result = register_bundled_tools(
        str(bundle),
        load_settings_fn=lambda: {"tool_bundle_dirs": ["C:/older"]},
        save_settings_fn=lambda settings: saved.append(dict(settings)),
    )

    assert result == bundle.resolve()
    assert saved == [{"tool_bundle_dirs": [str(bundle.resolve()), "C:/older"]}]


def test_merge_packaged_tools_copies_curated_files_and_keeps_project_separate_from_bundles(tmp_path):
    source = tmp_path / "installed" / "tools"
    source.mkdir(parents=True)
    _write_combined_package(source, {
        "tech_connector/api.py": "API = True\n",
        "maya_tools/menu.py": "MENU = True\n",
    })
    project = tmp_path / "Project"
    project.mkdir()
    marker = project / "user.txt"
    marker.write_text("keep", encoding="utf-8")
    saved = []

    result = merge_packaged_tools_into_project(
        str(project),
        str(source),
        load_settings_fn=lambda: {
            "theme": "dark",
            "tool_bundle_dirs": [str(project), str(source)],
        },
        save_settings_fn=lambda settings: saved.append(dict(settings)),
    )

    assert result["created_files"] == 3
    assert (project / "tech_connector" / "api.py").read_text(encoding="utf-8") == "API = True\n"
    assert (project / "maya_tools" / "menu.py").read_text(encoding="utf-8") == "MENU = True\n"
    assert marker.read_text(encoding="utf-8") == "keep"
    assert saved[0]["tools_project_dir"] == str(project.resolve())
    assert saved[0]["tool_bundle_dirs"] == [str(source)]
    assert (project / ".tech_connector" / "install_receipts" / "combined-package.json").is_file()


def test_merge_packaged_tools_refuses_different_existing_files_before_copy(tmp_path):
    source = tmp_path / "installed" / "tools"
    source.mkdir(parents=True)
    _write_combined_package(source, {
        "tech_connector/api.py": "packaged\n",
        "maya_tools/menu.py": "new file\n",
    })
    project = tmp_path / "Project"
    (project / "tech_connector").mkdir(parents=True)
    existing = project / "tech_connector" / "api.py"
    existing.write_text("user version\n", encoding="utf-8")

    with pytest.raises(FileExistsError, match="Nothing was changed"):
        merge_packaged_tools_into_project(
            str(project),
            str(source),
            load_settings_fn=dict,
            save_settings_fn=lambda _settings: None,
        )

    assert existing.read_text(encoding="utf-8") == "user version\n"
    assert not (project / "maya_tools").exists()
