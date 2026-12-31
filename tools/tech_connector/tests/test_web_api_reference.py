"""The public guide must follow the callable API and keep valid bookmarks."""

import inspect
from pathlib import Path

import pytest

from tech_connector import api, rigging_cmds, viewer_cmds
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog
from tech_connector.scripts import export_web_ui_guide as guide


def test_public_guide_covers_module_exports_and_separates_python_only_methods(tmp_path):
    body, entries = guide._python_reference(Path(guide.__file__).resolve().parents[2])
    rows = {item["title"]: item for item in entries}
    assert len(rows) == len(entries)
    for name, method in inspect.getmembers(api, inspect.isfunction):
        if not name.startswith("_") and (method.__module__ == "tech_connector.api"
                                          or method.__module__.startswith("tech_connector.services._api_")):
            assert "tc." + name in rows
    for module, name in [(viewer_cmds, "viewer_cmds"), (rigging_cmds, "rigging_cmds")]:
        for member in module.__all__:
            if inspect.isfunction(getattr(module, member)):
                assert f"tech_connector.{name}.{member}" in rows
    for name, method in inspect.getmembers(TCEditorAPI, inspect.isfunction):
        if not name.startswith("_"):
            assert "editor." + name in rows
    for key, item in native_editor_operation_catalog().items():
        assert key in rows["editor." + item.method]["detail"]
    for name in TCEditorAPI.capability_contract()["in_process_methods"]:
        assert "Python only" in rows["editor." + name]["detail"]
    assert rows["tc.reason"]["detail"].replace("tc.reason(", "tc.run_reasoning(") == rows["tc.run_reasoning"]["detail"]
    assert "timeline_id" in rows["tc.temporal_debug_rewind"]["detail"]
    assert "timeline_id" in rows["editor.temporal_debug_rewind"]["detail"]
    (tmp_path / "python-api.html").write_text(body, encoding="utf-8")
    guide._check_search_links(tmp_path, entries)


def test_command_and_operation_catalogs_cover_non_wrapper_features(tmp_path):
    markup, entries = guide._garden_command_reference()
    keys = {item["title"] for item in entries}
    assert {item["key"] for item in rigging_cmds.capabilities()} <= keys
    (tmp_path / "garden-commands.html").write_text(markup, encoding="utf-8")
    guide._check_search_links(tmp_path, entries)
    for host in ("desktop", "godot"):
        commands = dcc_operation_registry(host)
        page, records = guide._host_reference(host, [], tmp_path, commands)
        assert commands and all(any(r["title"] == f"{host} · {key}" for r in records) for key in commands)
        (tmp_path / f"api-{host}.html").write_text(page, encoding="utf-8")
        guide._check_search_links(tmp_path, records)


def test_web_export_preserves_deep_links_and_rejects_broken_indexes(tmp_path):
    body = '<head></head><section class="api-operation" id="fn-new"><a href="#fn-new">Test</a></section>'
    prior = [{"host": "demo", "title": "Work", "href": "api-demo.html#fn-old"}]
    current = [dict(prior[0], href="api-demo.html#fn-new")]
    body = guide._retain_catalog_links(body, "demo", current, prior)
    page = guide._website_page(body, "api-demo.html")
    assert 'href="/tech-connector-guide/api-demo/#fn-new"' in page
    assert "<base " not in page
    assert "/api-substance-painter/" in guide._website_page(
        '<a href="api-substance_painter.html">Painter</a>', "api.html"
    )
    path = tmp_path / "api-demo.html"
    path.write_text(page)
    guide._check_search_links(tmp_path, prior + current)
    with pytest.raises(ValueError, match="Missing API reference"):
        guide._check_search_links(tmp_path, [{"href": "api-demo.html#missing"}])
    path.write_text(page + '<p id="fn-new">Duplicate</p>')
    with pytest.raises(ValueError, match="Duplicate"):
        guide._check_search_links(tmp_path, current)
