import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.ui.operation_runner_panel import (
    OperationRunnerPanel,
    UnifiedOperationEntry,
    contextual_operation_arguments,
    unified_operation_catalog,
    validate_operation_arguments,
)


def _app():
    return QApplication.instance() or QApplication([])


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _app().processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _entry(key, *, domain="native", mutates=False, required=()):
    return UnifiedOperationEntry(
        key=key,
        label=key.replace(".", " ").title(),
        domain=domain,
        description=f"Description for {key}",
        required=tuple(required),
        optional=(),
        defaults={},
        mutates_project=mutates,
        target=f"tools.{key}",
    )


def test_unified_catalog_exposes_both_real_tool_surfaces_and_sequence_render():
    catalog = unified_operation_catalog()
    keys = {entry.key for entry in catalog}

    assert "sequencer.render" in keys
    assert "native.render_level_sequence" in keys
    assert any(entry.domain == "unreal" for entry in catalog)
    assert any(entry.domain == "native" for entry in catalog)
    assert len(keys) == len(catalog)
    unreal_render = next(entry for entry in catalog if entry.key == "sequencer.render")
    native_render = next(entry for entry in catalog if entry.key == "native.render_level_sequence")
    assert unreal_render.equivalents == ("native.render_level_sequence",)
    assert "sequencer.render" in native_render.equivalents


def test_argument_validation_rejects_non_objects_invalid_json_and_missing_targets():
    entry = _entry("unreal.compile", domain="unreal", required=("asset_path",))

    assert "Invalid JSON" in validate_operation_arguments(entry, "{")[1]
    assert "JSON object" in validate_operation_arguments(entry, "[]")[1]
    assert "asset_path" in validate_operation_arguments(entry, "{}")[1]
    arguments, error = validate_operation_arguments(
        entry, '{"asset_path":"/Game/BP_Hero"}'
    )
    assert error == ""
    assert arguments == {"asset_path": "/Game/BP_Hero"}


def test_generated_parameter_fields_are_primary_and_keep_advanced_json_in_sync():
    _app()
    entry = UnifiedOperationEntry(
        key="sequencer.render",
        label="Render Sequence",
        domain="unreal",
        description="Render a sequence.",
        required=("sequence_path", "output_directory"),
        optional=("start_frame",),
        defaults={"start_frame": 0},
        mutates_project=True,
        target="unreal_tools.sequence.render",
    )
    panel = OperationRunnerPanel(
        lambda *_args: None,
        lambda *_args: None,
        catalog_loader=lambda: (entry,),
    )
    panel.load_catalog()

    assert panel.parameter_table.rowCount() == 3
    assert panel.arguments_edit.isHidden()
    assert "Prompt phrase: In Unreal, Render Sequence" in panel.contract_label.text()
    values = {
        panel.parameter_table.item(row, 0).data(0x0100): row
        for row in range(panel.parameter_table.rowCount())
    }
    panel.parameter_table.item(values["sequence_path"], 1).setText("/Game/Cinematics/LS_Demo")
    panel.parameter_table.item(values["output_directory"], 1).setText("Renders/Demo")
    arguments = json.loads(panel.arguments_edit.toPlainText())
    assert arguments["sequence_path"] == "/Game/Cinematics/LS_Demo"
    assert arguments["output_directory"] == "Renders/Demo"
    assert arguments["start_frame"] == 0
    assert panel.validation_label.text() == "Arguments valid"

    panel.advanced_arguments_button.setChecked(True)
    assert not panel.arguments_edit.isHidden()
    panel.arguments_edit.setPlainText(
        '{"sequence_path":"/Game/Cinematics/LS_Other","output_directory":"Renders/Other","start_frame":12}'
    )
    assert panel.parameter_table.item(values["sequence_path"], 1).text() == "/Game/Cinematics/LS_Other"
    assert panel.parameter_table.item(values["start_frame"], 1).text() == "12"
    panel.deleteLater()


def test_context_attachment_fills_one_target_but_refuses_multi_role_guessing():
    single = _entry(
        "blueprint.compile", domain="unreal", required=("blueprint_path",)
    )
    arguments, attached = contextual_operation_arguments(
        single, {}, {"unreal_asset_paths": ["/Game/Characters/BP_Hero"]}
    )
    assert arguments["blueprint_path"] == "/Game/Characters/BP_Hero"
    assert attached == ("selected Unreal asset → blueprint_path",)

    multi_role = _entry(
        "retarget.create",
        domain="unreal",
        required=("asset_path", "target_path"),
    )
    arguments, attached = contextual_operation_arguments(
        multi_role, {}, {"unreal_asset_paths": ["/Game/Rigs/IK_Hero"]}
    )
    assert arguments == {}
    assert attached == ()


def test_context_attachment_uses_editor_cursor_selection_and_symbols():
    entry = _entry(
        "native.inspect_code_context",
        required=("file_path", "function_name", "class_name", "line_number", "selected_text"),
    )
    arguments, attached = contextual_operation_arguments(
        entry,
        {},
        {
            "current_file_path": "C:/project/player.py",
            "current_function": "update_player",
            "current_class": "PlayerController",
            "cursor_line": 42,
            "cursor_column": 7,
            "selection_text": "self.velocity += acceleration",
        },
    )

    assert arguments == {
        "file_path": "C:/project/player.py",
        "function_name": "update_player",
        "class_name": "PlayerController",
        "line_number": 42,
        "selected_text": "self.velocity += acceleration",
    }
    assert any("highlighted code" in item for item in attached)


def test_context_attachment_maps_ordered_graph_selection_to_roles():
    entry = _entry(
        "blueprint.connect_node_pins",
        domain="unreal",
        required=("graph_name", "source_node", "source_pin", "target_node", "target_pin"),
    )
    arguments, attached = contextual_operation_arguments(
        entry,
        {},
        {
            "active_graph_name": "EventGraph",
            "ordered_selected_nodes": ["Node_A", "Node_B"],
            "ordered_selected_pins": ["Then", "Execute"],
        },
    )

    assert arguments == {
        "graph_name": "EventGraph",
        "source_node": "Node_A",
        "target_node": "Node_B",
        "source_pin": "Then",
        "target_pin": "Execute",
    }
    assert "ordered selected nodes → source_node, target_node" in attached
    assert "ordered selected pins → source_pin, target_pin" in attached


def test_panel_automatically_attaches_unique_local_native_selection():
    _app()
    entry = _entry("native.validate_material", required=("asset_id",))
    panel = OperationRunnerPanel(
        lambda *_args: None,
        lambda *_args: None,
        catalog_loader=lambda: (entry,),
        local_context_provider=lambda: {"native_asset_ids": ["tc.asset.material"]},
    )
    panel.load_catalog()
    assert json.loads(panel.arguments_edit.toPlainText()) == {
        "asset_id": "tc.asset.material"
    }
    assert "selected native asset" in panel.context_label.text()
    assert panel.validation_label.text() == "Arguments valid"
    panel.deleteLater()


def test_main_window_user_tools_reuses_canonical_editor_context(monkeypatch):
    from tech_connector.app.main_window_ui import MainWindowUiMixin
    import tech_connector.services.editor_action_context_service as editor_context_service

    monkeypatch.setattr(
        editor_context_service,
        "capture_editor_action_context",
        lambda _window: {
            "path": "C:/project/hero.py",
            "cursor_line": 18,
            "cursor_column": 9,
            "selection_text": "apply_damage(target)",
            "current_function": "attack",
            "current_class": "Hero",
        },
    )

    class AssetBrowser:
        @staticmethod
        def _selected_asset_ids():
            return ["tc.asset.hero"]

    class Window(MainWindowUiMixin):
        current_file_path = "C:/stale.py"
        code_editor = None
        asset_browser = AssetBrowser()

    context = Window()._user_tool_local_context()

    assert context["current_file_path"] == "C:/project/hero.py"
    assert context["cursor_line"] == 18
    assert context["selection_text"] == "apply_damage(target)"
    assert context["current_function"] == "attack"
    assert context["current_class"] == "Hero"
    assert context["native_asset_ids"] == ["tc.asset.hero"]


def test_live_unreal_selection_is_read_off_thread_and_attached_when_unique():
    _app()
    release = threading.Event()
    entry = _entry("blueprint.compile", domain="unreal", required=("blueprint_path",))

    def remote_context():
        release.wait(2.0)
        return {"unreal_asset_paths": ["/Game/Characters/BP_Hero"]}

    panel = OperationRunnerPanel(
        lambda *_args: None,
        lambda *_args: None,
        catalog_loader=lambda: (entry,),
        remote_context_provider=remote_context,
    )
    panel.load_catalog()
    started = time.monotonic()
    panel.use_current_context()
    assert time.monotonic() - started < 0.2
    assert panel.attach_context_button.text() == "Reading selection…"

    release.set()
    assert _wait_until(
        lambda: json.loads(panel.arguments_edit.toPlainText()).get("blueprint_path")
        == "/Game/Characters/BP_Hero"
    )
    assert _wait_until(lambda: panel._context_worker is None)
    assert "selected Unreal asset" in panel.context_label.text()
    panel.deleteLater()


def test_panel_loads_lazily_and_filters_unreal_and_native_tools():
    _app()
    loads = []
    catalog = (
        _entry("blueprint.compile", domain="unreal"),
        _entry("native.create_material", mutates=True),
    )
    panel = OperationRunnerPanel(
        lambda *_args: None,
        lambda *_args: None,
        catalog_loader=lambda: loads.append(True) or catalog,
    )

    assert loads == []
    panel.load_catalog()
    assert loads == [True]
    assert panel.operation_list.count() == 2

    panel.domain_combo.setCurrentIndex(panel.domain_combo.findData("unreal"))
    assert panel.operation_list.count() == 1
    assert panel.current_operation_key() == "blueprint.compile"

    panel.domain_combo.setCurrentIndex(panel.domain_combo.findData("all"))
    panel.search_edit.setText("material")
    assert _wait_until(lambda: panel.operation_list.count() == 1)
    assert panel.operation_list.count() == 1
    assert panel.current_operation_key() == "native.create_material"
    panel.deleteLater()


def test_visible_panel_loads_slow_catalog_without_blocking_ui_thread():
    _app()
    release = threading.Event()

    def slow_catalog():
        release.wait(2.0)
        return (_entry("project.snapshot", domain="unreal"),)

    panel = OperationRunnerPanel(
        lambda *_args: None,
        lambda *_args: None,
        catalog_loader=slow_catalog,
    )
    started = time.monotonic()
    panel._start_catalog_load()
    assert time.monotonic() - started < 0.2
    assert panel.count_label.text() == "Loading tools…"

    release.set()
    assert _wait_until(lambda: panel._loaded)
    assert panel.operation_list.count() == 1
    assert _wait_until(lambda: not panel._catalog_loading)
    panel.deleteLater()


def test_mutating_tool_requires_preview_and_confirmation_before_worker_runs():
    _app()
    calls = []
    entry = _entry("native.create_material", mutates=True, required=("name",))
    panel = OperationRunnerPanel(
        lambda *_args: None,
        lambda key, arguments: calls.append((key, dict(arguments))) or {"ok": True},
        catalog_loader=lambda: (entry,),
    )
    panel.load_catalog()
    panel.arguments_edit.setPlainText(json.dumps({"name": "M_Safe"}))
    panel._confirm_mutation = lambda _entry: True

    panel.request_execution()
    assert calls == []
    assert "REVIEW BEFORE APPLYING" in panel.preview_edit.toPlainText()
    assert panel.run_button.text() == "Apply reviewed change"

    panel.request_execution()
    assert _wait_until(lambda: bool(calls))
    assert calls == [("native.create_material", {"name": "M_Safe"})]
    assert _wait_until(lambda: not panel._workers)
    assert "Completed" in panel.preview_edit.toPlainText()
    panel.deleteLater()


def test_read_only_tool_runs_without_confirmation_and_does_not_block_ui_thread():
    _app()
    release = threading.Event()
    calls = []
    entry = _entry("project.snapshot", domain="unreal")

    def execute(key, arguments):
        calls.append((key, dict(arguments)))
        release.wait(2.0)
        return "Snapshot", True, {"assets": 12}

    panel = OperationRunnerPanel(
        execute,
        lambda *_args: None,
        catalog_loader=lambda: (entry,),
    )
    panel.load_catalog()
    panel._confirm_mutation = lambda _entry: (_ for _ in ()).throw(
        AssertionError("read-only tools must not ask for mutation confirmation")
    )

    started = time.monotonic()
    panel.request_execution()
    elapsed = time.monotonic() - started
    assert elapsed < 0.2
    assert panel.run_button.text() == "Running…"
    assert _wait_until(lambda: bool(calls))

    release.set()
    assert _wait_until(lambda: not panel._workers)
    assert "Completed" in panel.preview_edit.toPlainText()
    assert '"assets": 12' in panel.preview_edit.toPlainText()
    panel.deleteLater()
