"""Material authoring, graph handoff, snapshots and native level publication."""
import os
from types import SimpleNamespace
from pathlib import Path
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QPushButton, QWidget

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.material_asset_service import material_preset
from tech_connector.game_engine.rendering.surface_authoring import SURFACE_PRESETS
from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
from tech_connector.ui.game_engine.asset_editors.material_actions import (
    MaterialOutputDialog, MaterialTargetsDialog, _saved_material, apply_material,
)
from tech_connector.ui.game_engine.asset_editors.materials import (
    MaterialInstanceEditorWidget, MaterialPreviewEditorWidget, ShaderGeneratedCodeWidget,
)
from tech_connector.ui.game_engine.asset_editors.node_graph import AssetNodeGraphWidget


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def editor(app):
    window = MaterialPreviewEditorWidget()
    yield window
    window.close()
    window.deleteLater()


def test_artist_library_preserves_values_and_renders_distinct_patterns(editor):
    images = []
    for name in SURFACE_PRESETS:
        editor.preset.setCurrentText(name)
        editor._apply_preset()
        for key, value in material_preset(name).items():
            if key in editor.settings():
                assert editor.settings()[key] == value, (name, key)
        assert editor.validation_issues() == []
        assert editor.canvas.remember(), editor.canvas._error
        image = editor.canvas._image
        assert all(image != earlier for earlier in images), name
        images.append(image)


def test_channels_comparisons_and_independent_styling(editor):
    editor.load_settings(material_preset("saddle_leather"))
    editor.detail_controls["toon"].setValue(.77)
    data = editor.settings()["surface_detail"]
    assert data["toon"] == .77 and data["family"] == "leather"
    editor.pin.click()
    pinned = editor.canvas._previous
    assert editor.compare.isEnabled()
    editor.environment.setCurrentText("Grazing")
    editor.canvas._draw_swatch()
    assert not editor.canvas._error and pinned != editor.canvas._image
    editor.canvas.compare(True)
    assert editor.canvas._previous == pinned
    editor.canvas.compare(False)
    editor.channel.setCurrentText("Normal")
    editor.canvas._draw_swatch()
    normal = editor.canvas._image
    assert normal != pinned
    editor.environment.setCurrentText("Night")
    editor.canvas._draw_swatch()
    assert normal == editor.canvas._image
    assert editor.settings()["surface_detail"] == data


def test_layout_and_forward_data_survive_mode_changes(editor, app):
    editor.resize(356, 422)
    editor.show()
    editor.load_settings({"surface_detail": {"schema": "future.rev", "custom": 4}})
    for i in range(editor.section.count()):
        editor.section.setCurrentIndex(i)
        app.processEvents()
        assert editor.pages[i].isVisible()
        assert editor.scroll.horizontalScrollBar().maximum() == 0
    assert editor.settings()["surface_detail"] == {"schema": "future.rev", "custom": 4}
    assert editor.validation_issues()
    assert editor.canvas._error
    editor.load_settings({"surface_detail": {"family": "weave", "seed": .123456781}})
    editor.detail_controls["wear"].setValue(.15)
    assert editor.settings()["surface_detail"]["seed"] == .123456781


def test_editor_undo_redo_save_and_reopen(tmp_path, app):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Panel", preset="default_lit")
    api.materials.update_properties(asset.asset_id, {
        "parameters": {"Unrelated": {"default": .33, "custom": "keep"}},
        "graph": {"nodes": [], "connections": [], "metadata": {"revision": 4}},
        "custom_data": 779,
    })
    original = api.properties(asset.asset_id)
    window = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert window.open_asset(asset.asset_id)
        page = next(x for _, x in window._specialized_widgets if isinstance(x, MaterialPreviewEditorWidget))
        assert "surface_detail" not in page.settings()
        page.preset.setCurrentText("Wool Carpet")
        page._apply_preset()
        page.detail_controls["compression"].setValue(.35)
        with pytest.raises(ValueError, match="Save the material"):
            _saved_material(window, asset.asset_id)
        assert window.undo()
        assert "surface_detail" not in window._collect_editor_values()
        assert window.redo()
        assert window._collect_editor_values()["surface_detail"]["compression"] == .35
        assert window.save(), window.diagnostics.text()
        assert _saved_material(window, asset.asset_id).asset_id == asset.asset_id
        assert window.open_asset(asset.asset_id)
        saved = window._collect_editor_values()
        for key in ("graph", "parameters", "custom_data"):
            assert saved[key] == original[key]
        assert saved["surface_detail"]["family"] == "carpet"
        assert saved["surface_detail"]["compression"] == .35
    finally:
        window.close()


def test_material_pins_skip_incompatible_and_occupied_inputs(app, editor):
    graph = AssetNodeGraphWidget("material")
    scalar = graph.add_node("Scalar Parameter")
    output = graph.add_node("Surface Output")
    choices = graph._available_connections({output, scalar})
    assert {choice[-1] for choice in choices} == {"roughness", "metallic"}
    assert graph.connect(scalar, output, source_pin="value", target_pin="metallic")
    assert "metallic" not in [choice[-1] for choice in graph._available_connections({output, scalar})]
    editor.load_settings(material_preset("brushed_steel"))
    editor.pin.click()
    editor.update_inputs({"graph": graph.graph()})
    editor.canvas._draw_swatch()
    assert not editor.canvas._error
    assert editor.canvas._image != editor.canvas._previous
    code = ShaderGeneratedCodeWidget()
    code.load_settings({"graph": graph.graph()})
    assert scalar in code.code.toPlainText()
    assert "TC_ShaderMain" not in code.code.toPlainText()
    graph.close()
    code.close()


def test_actor_picker_locks_and_filtered_selection(app):
    asset = SimpleNamespace(source_path=SimpleNamespace(name="Sample"))
    rows = [{"name": key, "entity_id": key, "render": {"roughness": .4}, "editor_locked": key == "B"}
            for key in ("A", "B", "C")]
    dialog = MaterialTargetsDialog(None, asset, asset, rows, {"A", "B"})
    assert dialog.checked_ids() == ["A"]
    assert dialog.keep_maps.isChecked()
    dialog.search.setText("C")
    assert not dialog.buttons.button(QDialogButtonBox.Save).isEnabled()
    dialog.search.clear()
    assert dialog.buttons.button(QDialogButtonBox.Save).isEnabled()
    dialog.close()


def test_saved_actor_action_uses_actual_level(tmp_path, app, monkeypatch):
    from tech_connector.game_engine.authoring.game_template_service import GameTemplateService

    api = TCEditorAPI(tmp_path)
    level_id = GameTemplateService(tmp_path, api.database).create_project(
        template_id="third_person", variant_id="none", project_name="Look",
    ).level_asset_id
    asset = api.create_material("Leather", preset="saddle_leather")
    host = QWidget()
    host.project_root, host.registry, host.database = tmp_path, api.registry, api.database
    host.asset_editor = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    assert host.asset_editor.open_asset(asset.asset_id)
    host.current_level_path = api.database.asset(level_id).source_path
    host._check_saved_level = lambda path, action: None
    applied = []
    host._status = applied.append
    host._reload_bound_level = lambda path, warning, material_actors: applied.append((path, material_actors))
    actor = next(row for row in api.level_actors(level_id)
                 if row.get("render") and not row.get("editor_locked") and not row["render"].get("skin_binding"))
    host.viewport = SimpleNamespace(selected_level_actor_proxies=lambda: [actor])
    monkeypatch.setattr(MaterialTargetsDialog, "exec", lambda self: QDialog.Accepted)
    monkeypatch.setattr("tech_connector.ui.game_engine.asset_editors.material_actions.QMessageBox.warning",
                        lambda _, title, message: pytest.fail(message))
    try:
        apply_material(host, asset.asset_id)
        assert applied[-1] == (str(host.current_level_path), [actor["entity_id"]])
        saved = next(row for row in api.level_actors(level_id) if row["entity_id"] == actor["entity_id"])
        assert saved["render"]["surface_detail"]["family"] == "leather"
    finally:
        host.asset_editor.close()
        host.close()


def test_saved_asset_bakes_on_a_worker(tmp_path, app):
    api = TCEditorAPI(tmp_path)
    material = api.create_material("Wall", preset="granite")
    editor = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    assert editor.open_asset(material.asset_id)
    dialog = MaterialOutputDialog(editor, editor._require_current_asset(), "bake")
    try:
        dialog.size_choice.setCurrentText("256")
        dialog.start.click()
        assert not dialog.start.isEnabled()
        deadline = time.monotonic() + 40
        while not dialog.start.isEnabled() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.02)
        assert dialog.start.isEnabled()
        assert dialog.output_path.text(), dialog.message.text()
        folder = Path(dialog.output_path.text())
        assert len(list(folder.glob("*.png"))) == 6
        assert (folder / "material.json").is_file()
    finally:
        dialog.close()
        editor.close()


@pytest.fixture
def level_editor(tmp_path, app, monkeypatch):
    from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import MayaViewportCamera
    from tech_connector.ui.dcc_viewer.scene_document_lifecycle import SceneDocumentLifecycle
    from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow

    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Study", folder="Assets/Levels").asset_id
    actor = api.create_level_actor(level, "cube", name="Exhibit")["actor_ids"][0]
    path = api.database.asset(level).source_path

    def build(parent):
        view = QWidget(parent)
        view._federated_scene_path = str(path)
        view._scene_lifecycle = SceneDocumentLifecycle()
        view._runtime_world_state = {"entities": list(api.level_actors(level))}
        view.selected_level_actor_proxies = lambda: [{"entity_id": actor}]
        view.set_selected_level_actor_ids = lambda ids, primary_id: setattr(view, "selection", (ids, primary_id))
        view.viewport_camera = MayaViewportCamera(eye=(4., 5., -11.))
        view.viewport_camera.left_handed = True
        view.load_federated_scene_file_async = lambda target: target == str(path.resolve())
        return view

    monkeypatch.setattr("tech_connector.ui.game_engine.asset_editors.material_actions.QMessageBox.warning",
                        lambda _, title, message: pytest.fail(message))
    host = EngineWorkspaceWindow(tmp_path, database=api.database, viewport_factory=build)
    try:
        yield api, host, level, actor
    finally:
        host.stop()
        host.viewport._scene_lifecycle.mark_clean()
        host.close()
        host.deleteLater()
        app.processEvents()


def test_save_and_apply_returns_to_lit_view_with_editor_camera_and_selected_actors(level_editor, monkeypatch):
    api, host, level, actor = level_editor
    material = api.create_material("Textile", preset="denim")
    assert host.open_asset_id(material.asset_id)
    page = next(w for _, w in host.asset_editor._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
    page.detail_controls["toon"].setValue(.79)
    buttons = {button.text(): button for button in page.findChildren(QPushButton)}
    assert "Render in Garden…" not in buttons
    assert [item.text() for item in buttons["More"].menu().actions()] == ["Compare samples…", "Bake maps…"]
    host.view_mode.setCurrentIndex(host.view_mode.findData("unlit"))
    monkeypatch.setattr(MaterialTargetsDialog, "exec", lambda dialog: QDialog.Rejected)
    buttons["Apply to level…"].click()
    assert host.asset_editor.has_unsaved_changes()
    assert "surface_source" not in api.level_actors(level)[0]
    labels = []

    def accept(dialog):
        labels.append(dialog.buttons.button(QDialogButtonBox.Save).text())
        return QDialog.Accepted

    monkeypatch.setattr(MaterialTargetsDialog, "exec", accept)
    buttons["Apply to level…"].click()
    assert labels == ["Save material and apply"]
    assert not host.asset_editor.has_unsaved_changes()
    assert host._pending_level_load_path
    host.viewport.viewport_camera.eye = (0., 2., -5.)
    host.viewport._runtime_world_state = {"entities": list(api.level_actors(level))}
    host._on_async_level_loaded(True, host._pending_level_load_path, "", 0.)
    assert host.viewport._runtime_world_state["entities"][0]["render"]["surface_detail"]["toon"] == .79
    assert host.viewport.viewport_camera.eye == (4., 5., -11.)
    assert host.viewport.selection == ((actor,), actor)
    assert host.central_pages.currentWidget() is host.viewport
    assert host.view_mode.currentData() == "lit"
    host.view_mode.setCurrentIndex(host.view_mode.findData("wireframe"))
    buttons["Lit view"].click()
    assert host.view_mode.currentData() == "lit"


def test_linked_material_and_parent_saves_refresh_lit_camera_and_pie_only_when_used(level_editor, monkeypatch):
    from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene

    api, host, level, actor = level_editor
    parent = api.create_material("Paint", preset="brushed_steel")
    instance = api.create_material_instance("Brushed", parent.asset_id)
    unrelated = api.create_material("Plastic")
    api.apply_material_to_level_actors(level, [actor], instance.asset_id)
    scene = api.database.asset(level).source_path
    original = scene.read_bytes()
    document, _ = load_federated_scene(scene)
    host.viewport._runtime_world_state = document.metadata["runtime_world"]
    host.viewport.build_play_in_editor_document = lambda: document
    host.viewport._scene_lifecycle.mark_dirty()
    generation = host.live_view._generation
    calls, play = [], []
    host.playRequested.connect(play.append)
    monkeypatch.setattr(host.camera_preview, "invalidate_still", lambda: calls.append("camera"))
    assert host.set_mode("play")
    host.stop()
    host.asset_editor.assetSaved.emit("", "tc.material", unrelated.asset_id)
    assert not calls and host.live_view._generation == generation
    assert host.open_asset_id(parent.asset_id)
    page = next(w for _, w in host.asset_editor._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
    page.detail_controls["toon"].setValue(.51)
    assert host.asset_editor.save()
    assert calls == ["camera"] and host.live_view._generation == generation + 1
    assert host.set_mode("play")
    assert play[0]["snapshot_key"] != play[1]["snapshot_key"]
    host.asset_editor.assetSaved.emit("", "tc.material_instance", instance.asset_id)
    assert host._mode == "play"
    assert calls == ["camera", "camera"] and host.live_view._generation == generation + 2
    assert scene.read_bytes() == original and host.viewport._scene_lifecycle.dirty


def test_portable_only_graph_saves_without_claiming_runtime_shader_support(tmp_path, app):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Angle")
    editor = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    notices = []
    editor.statusMessage.connect(notices.append)
    try:
        assert editor.open_asset(asset.asset_id)
        graph = next(w for _, w in editor._specialized_widgets if isinstance(w, AssetNodeGraphWidget))
        fresnel, surface = graph.add_node("Fresnel"), graph.add_node("Surface Output")
        assert graph.connect(fresnel, surface, source_pin="factor", target_pin="roughness")
        notices.clear()
        assert editor.save(), editor.diagnostics.text()
        assert "GRAPH ONLY" in editor.diagnostics.text()
        assert "fresnel" in editor.diagnostics.text().lower()
        assert not any("ready" in notice.lower() for notice in notices)
        assert editor.open_asset(asset.asset_id)
        assert len(api.properties(asset.asset_id)["graph"]["connections"]) == 1
    finally:
        editor.close()


def test_direct_instance_cell_edit_survives_save_and_clear_restores_inheritance(tmp_path, app):
    api = TCEditorAPI(tmp_path)
    parent = api.create_material("Linen", preset="denim").asset_id
    instance = api.create_material_instance("Tint", parent).asset_id
    editor = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert editor.open_asset(instance)
        page = next(w for _, w in editor._specialized_widgets if isinstance(w, MaterialInstanceEditorWidget))
        table = page.parameters
        row = next(i for i in range(table.rowCount()) if table.item(i, 0).text() == "roughness")
        table.item(row, 3).setText("0")
        assert table.item(row, 4).text() == "Overridden"
        assert editor.save(), editor.diagnostics.text()
        assert api.materials.resolve(instance).properties["roughness"] == 0
        table.item(row, 3).setText("")
        assert table.item(row, 4).text() == "Inherited"
        assert editor.save(), editor.diagnostics.text()
        assert api.materials.resolve(instance).properties["roughness"] == api.properties(parent)["roughness"]
    finally:
        editor.close()



def test_element_switch_updates_optics_without_replacing_work(editor, app):
    from tech_connector.game_engine.rendering.surface_authoring import (
        ANIMATED_FAMILIES, ELEMENT_FAMILIES, TRANSMISSIVE_FAMILIES,
    )
    original = material_preset("denim")
    editor.load_settings(original)
    editor.section.setCurrentIndex(1)
    editor.show()
    for family in ELEMENT_FAMILIES:
        editor.family.setCurrentText(family)
        app.processEvents()
        current = editor.settings()
        translucent = family in TRANSMISSIVE_FAMILIES
        assert current["shading_model"] == ("thin_translucent" if translucent else "pbr")
        assert current["blend_mode"] == ("translucent" if translucent else "opaque")
        assert current["base_color"] == original["base_color"]
        assert editor.detail_controls["speed"].isVisible() == (family in ANIMATED_FAMILIES)
        assert editor.detail_controls["width"].isVisible()
        assert not editor.validation_issues()
    editor.family.setCurrentText("water")
    editor.detail_controls["speed"].setValue(-1.6)
    editor.family.setCurrentText("lava")
    editor.family.setCurrentText("water")
    assert editor.settings()["surface_detail"]["speed"] == -1.6
    editor.family.setCurrentText("weave")
    assert editor.settings()["surface_detail"]["scale"] == original["surface_detail"]["scale"]
    for key in ("shading_model", "blend_mode", "ior", "transmission", "two_sided", "opacity"):
        assert editor.settings()[key] == original[key]
    assert "speed" not in editor.settings()["surface_detail"]
    assert not editor.validation_issues()


@pytest.mark.parametrize(("family", "shape"), [("fire", "Plane"), ("laser", "Plane"), ("water", "Pool")])
def test_element_swatch_and_sample_shape_for_instances(tmp_path, app, editor, family, shape):
    editor.load_settings(material_preset(family))
    editor.preview_mesh.setCurrentText("Plane")
    assert editor.canvas.remember(), editor.canvas._error
    initial = editor.canvas._image
    editor.animation.time.setValue(.7)
    assert editor.canvas.remember() and editor.canvas._image != initial
    if family in ("laser", "fire"):
        assert initial.pixelColor(15, 15).alpha() < initial.pixelColor(96, 102).alpha()
    api = TCEditorAPI(tmp_path)
    parent = api.create_material("Glass", preset=family).asset_id
    instance = api.create_material_instance("Surface", parent).asset_id
    window = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert window.open_asset(instance)
        dialog = MaterialOutputDialog(window, window._require_current_asset(), "render")
        assert dialog.mesh.currentText() == shape
        dialog.close()
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialInstanceEditorWidget))
        table = page.parameters
        row = next(i for i in range(table.rowCount()) if table.item(i, 0).text() == "surface_detail.speed")
        for speed in (-.25, 0, None):
            table.item(row, 3).setText("" if speed is None else str(speed))
            assert window.save(), window.diagnostics.text()
            expected = speed if speed is not None else api.properties(parent)["surface_detail"]["speed"]
            assert api.materials.resolve(instance).properties["surface_detail"]["speed"] == expected
    finally:
        window.close()


def test_animation_controls_round_trip_and_pause_on_hide(tmp_path, app):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Beacon", preset="laser")
    window = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert window.open_asset(asset.asset_id)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        anim = page.animation
        anim.duration.setValue(4.)
        anim.loop.setChecked(False)
        anim.interpolation.setCurrentText("Smooth")
        anim.channel.setCurrentIndex(anim.channel.findData("surface_detail.intensity"))
        for t, value in ((2., 4.), (0., .1), (2., 3.)):
            anim.time.setValue(t)
            anim.value.setValue(value)
            anim.add.click()
        assert anim.payload["tracks"] == {"surface_detail.intensity": [[0., .1], [2., 3.]]}
        anim.channel.setCurrentIndex(anim.channel.findData("base_color"))
        anim.color.setText("broken")
        anim.add.click()
        assert "base_color" not in anim.payload["tracks"]
        for t, color in ((0., "#44bbcc"), (4., "#fb8562")):
            anim.time.setValue(t)
            anim.color.setText(color)
            anim.add.click()
        assert anim.payload["tracks"]["base_color"] == [[0., "#44bbcc"], [4., "#fb8562"]]
        anim.duration.setValue(1.)
        assert anim.duration.value() == 4.
        clip = anim.payload
        assert window.save(), window.diagnostics.text()
        assert api.properties(asset.asset_id)["material_animation"] == clip
        assert window.open_asset(asset.asset_id)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        anim = page.animation
        assert anim.payload == clip
        anim.time.setValue(1.)
        assert not window.has_unsaved_changes()
        window.show()
        page.section.setCurrentText("Animation")
        app.processEvents()
        anim.play.click()
        assert anim._timer.isActive() and not anim.add.isEnabled()
        page.section.setCurrentIndex(0)
        assert not anim._timer.isActive() and anim.payload == clip
        for channel in list(clip["tracks"]):
            anim.channel.setCurrentIndex(anim.channel.findData(channel))
            for _ in clip["tracks"][channel]:
                anim.keys.activated.emit(1)
                anim.remove.click()
        assert not anim.payload
        assert window.save(), window.diagnostics.text()
        assert not api.properties(asset.asset_id).get("material_animation")
    finally:
        window.close()


def test_switching_to_incompatible_pattern_keeps_editable_keys(editor):
    editor.load_settings(material_preset("laser"))
    anim = editor.animation
    anim.channel.setCurrentIndex(anim.channel.findData("surface_detail.intensity"))
    anim.value.setValue(3.)
    anim.add.click()
    stored = anim.payload
    editor.preset.setCurrentText("Denim")
    editor._apply_preset()
    assert editor.validation_issues()
    assert anim.payload == stored
    assert not anim.add.isEnabled() and anim.remove.isEnabled()
    anim.remove.click()
    assert not editor.validation_issues()
    assert "material_animation" not in editor.settings()



def test_layer_examples_render_and_preserve_shared_inputs(editor, app):
    from tech_connector.game_engine.rendering.material_layer_examples import layer_example, layer_examples

    editor.resize(356, 422)
    editor.show()
    editor.section.setCurrentText("Layers")
    for key in layer_examples():
        example = layer_example(key)
        editor.layers.exampleChosen.emit(example)
        assert not editor.validation_issues(), key
        assert editor.canvas.remember(), (key, editor.canvas._error)
        assert editor.settings()["material_layers"] == example["material_layers"]
        assert editor.settings().get("material_layer_parameters") == example.get("material_layer_parameters")
        app.processEvents()
        assert editor.scroll.horizontalScrollBar().maximum() == 0


def test_layer_stack_preview_and_changes_are_independent(tmp_path, app):
    from tech_connector.game_engine.rendering.material_layer_examples import layer_example

    api = TCEditorAPI(tmp_path)
    copy = api.create_material("Source", preset="rock").asset_id
    source = api.properties(copy)
    dest = api.create_material("Destination", preset="laser").asset_id
    window = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert window.open_asset(dest)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        page._apply_example(layer_example("shoreline"))
        stack = page.layers
        assert stack.parameters.findText("waterline") >= 0
        stack.parameters.setCurrentText("waterline")
        stack.parameter_value.setValue(.62)
        assert stack.copy_material(copy), stack.info.text()
        added = stack.layers[-1]
        stack.name.setText("Exposed rock")
        stack.name.editingFinished.emit()
        assert added["name"] == "Exposed rock"
        stack.weight.setValue(.35)
        stack.starter.activated.emit(stack.starter.findText("Soft edge"))
        assert "smoothstep" in added["mask"] and added["weight"] == .35
        stack.earlier.click()
        assert stack.layers[-2] is added
        stack.enabled.click()
        assert not added["enabled"]
        expected = page.settings()
        assert window.save(), window.diagnostics.text()
        assert api.properties(copy) == source
        assert window.open_asset(dest)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        assert page.settings()["material_layers"] == expected["material_layers"]
        assert page.settings()["material_layer_parameters"]["waterline"] == .62
        assert page.settings()["material_layer_functions"] == expected["material_layer_functions"]
        page.layers.selection.setCurrentIndex(len(page.layers.layers) - 2)
        page.layers.remove.click()
        assert window.undo()
        assert window._collect_editor_values()["material_layers"] == expected["material_layers"]
        assert window.redo()
        assert window.save(), window.diagnostics.text()
        assert len(api.properties(dest)["material_layers"]) == len(expected["material_layers"]) - 1
    finally:
        window.close()


def test_solo_mask_and_time_do_not_mutate_the_layers(editor, app):
    from tech_connector.game_engine.rendering.material_layer_examples import layer_example

    editor.resize(420, 750)
    editor.show()
    editor.section.setCurrentText("Layers")
    editor._apply_example(layer_example("shoreline"))
    stack = editor.layers
    original = editor.settings()
    frames = []
    for mode in ("All", "Solo", "Mask"):
        stack.preview.setCurrentText(mode)
        assert editor.canvas.remember(), editor.canvas._error
        frames.append(editor.canvas._image)
    assert frames[0] != frames[1] and frames[1] != frames[2]
    stack.scrub.setValue(530)
    assert editor.canvas.remember() and editor.canvas._image != frames[-1]
    assert editor.settings() == original
    editor.section.setCurrentText("Surface")
    assert editor.canvas._layer_preview[0] == "All"
    editor.preset.setCurrentText("Fire")
    editor.apply_preset.click()
    assert editor.settings()["material_layers"] == original["material_layers"]


def test_nested_surface_apply_cancel_and_undo_preserve_inputs(tmp_path, app, monkeypatch):
    from copy import deepcopy

    api = TCEditorAPI(tmp_path)
    asset_id = api.create_material("Cascade", preset="water").asset_id
    window = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert window.open_asset(asset_id)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        top = material_preset("rock")
        top.update(parameters={"Extra": {"default": .33}}, graph={"nodes": [], "connections": [], "metadata": 5})
        top["material_layers"] = [{"name": "Veins", "surface": material_preset("laser"), "mask": "v"}]
        original = deepcopy(top)
        assert page.layers.add_surface("Rock", top)
        assert page.canvas.remember(), page.canvas._error

        def edit(dialog):
            child = dialog.findChild(MaterialPreviewEditorWidget)
            child.roughness.setValue(.42)
            child.layers.weight.setValue(.23)
            if not apply:
                dialog.reject()
            else:
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Apply).click()
            return dialog.result()

        monkeypatch.setattr(QDialog, "exec", edit)
        apply = False
        page.layers.edit_surface()
        assert page.layers.layers[0]["surface"] == original
        apply = True
        page.layers.edit_surface()
        edited = page.layers.layers[0]["surface"]
        assert edited["material_layers"][0]["weight"] == .23
        assert edited["roughness"] == .42
        assert edited["graph"] == original["graph"] and edited["parameters"] == original["parameters"]
        assert top == original
        assert window.undo()
        assert window._collect_editor_values()["material_layers"][0]["surface"] == original
        assert window.redo()
        assert window.save(), window.diagnostics.text()
        assert api.properties(asset_id)["material_layers"][0]["surface"] == edited
    finally:
        window.close()


def test_paint_and_png_coverage_survive_save_and_reopen(tmp_path, app, monkeypatch):
    from PySide6.QtGui import QImage, QColor
    from PySide6.QtCore import QPointF
    from tech_connector.ui.game_engine.asset_editors.material_mask_paint import MaterialMaskDialog

    path = tmp_path / "blend.png"
    image = QImage(16, 16, QImage.Format_RGBA8888)
    image.fill(QColor(255, 255, 255, 128))
    assert image.save(str(path))
    api = TCEditorAPI(tmp_path)
    dest = api.create_material("Painted", preset="granite").asset_id
    window = DedicatedAssetEditor(tmp_path, api.database, api.registry)
    try:
        assert window.open_asset(dest)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        assert page.layers.add_surface("Carbon", material_preset("rock"))

        def paint(dialog):
            canvas = dialog.canvas
            canvas.import_png(path)
            assert canvas.values.mean() == pytest.approx(128/255., abs=.005)
            canvas.clear()
            assert canvas.values.max() == 0.
            canvas.undo()
            canvas.stroke(QPointF(20, 0), QPointF(20, 63))
            return QDialog.Accepted

        monkeypatch.setattr(MaterialMaskDialog, "exec", paint)
        page.layers._paint()
        assert not page.validation_issues()
        assert page.canvas.remember(), page.canvas._error
        assert window.save(), window.diagnostics.text()
        assert window.open_asset(dest)
        page = next(w for _, w in window._specialized_widgets if isinstance(w, MaterialPreviewEditorWidget))
        painted = page.layers.layers[0]
        assert painted["mask"] == "field(u, v)"
        initial = painted["state"]["initial"]
        assert len(initial) == 64*64 and initial[20] == 1 and initial[0] == pytest.approx(128/255., abs=.005)
    finally:
        window.close()



def test_clip_controls_edit_exact_imported_frame_keys(editor, app):
    frame = 1. / 24.
    props = material_preset("laser")
    original = {"duration": .9, "loop": True,
                "tracks": {"surface_detail.intensity": [[frame, 2.], [2 * frame, 1.]]}}
    props["material_animation"] = original
    editor.load_settings(props)
    editor.resize(356, 422)
    editor.show()
    editor.section.setCurrentText("Animation")
    anim = editor.animation
    assert anim.payload == original
    anim.channel.setCurrentIndex(anim.channel.findData("surface_detail.intensity"))
    anim.keys.activated.emit(1)
    assert anim.time.value() == frame and anim.remove.isEnabled()
    anim.value.setValue(8.)
    anim.add.click()
    anim.options.setChecked(True)
    anim.rate.setValue(-.75)
    anim.ping_pong.setChecked(True)
    anim.offset.setValue(.125)
    app.processEvents()
    assert editor.scroll.horizontalScrollBar().maximum() == 0
    assert not editor.validation_issues()
    clip = editor.settings()["material_animation"]
    assert clip["playback_rate"] == -.75 and clip["ping_pong"] and clip["offset"] == .125
    assert clip["tracks"]["surface_detail.intensity"] == [[frame, 8.], [2 * frame, 1.]]
    editor.load_settings(editor.settings())
    assert anim.rate.value() == -.75 and anim.options.isChecked() and anim.ping_pong.isChecked()


def test_layer_animation_follows_surface_reorder(editor, monkeypatch):
    from tech_connector.ui.game_engine.asset_editors.material_animation import MaterialAnimationEditor

    editor.load_settings(material_preset("denim"))
    stack = editor.layers
    assert stack.add_surface("Rock", material_preset("rock"))
    assert stack.add_surface("Foam", material_preset("water"))
    stack.layers[1].update(parameters={"line": .45}, mask="smoothstep(line, line + .15, v)")

    def animate(dialog):
        anim = dialog.findChild(MaterialAnimationEditor)
        for name in ("weight", "parameters.line"):
            assert anim.channel.findData(name) >= 0
            anim.channel.setCurrentIndex(anim.channel.findData(name))
            for t, target in ((0., .1), (1., .9)):
                anim.time.setValue(t)
                anim.value.setValue(target)
                anim.add.click()
        anim.rate.setValue(-.5)
        anim.ping_pong.setChecked(True)
        assert dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Apply).isEnabled()
        return QDialog.Accepted

    monkeypatch.setattr(QDialog, "exec", animate)
    stack._animate()
    assert not editor.validation_issues()
    assert editor.canvas.remember(), editor.canvas._error
    still = editor.canvas._image
    stack.scrub.setValue(900)
    assert editor.canvas.remember() and editor.canvas._image != still
    stack.move(-1)
    assert stack.layers[0]["name"] == "Foam" and "animation" not in stack.layers[1]
    assert set(stack.layers[0]["animation"]["tracks"]) == {"weight", "parameters.line"}
    assert not editor.validation_issues()


def test_malformed_layer_properties_stay_recoverable(editor):
    original = {"material_layers": ["invalid"]}
    editor.load_settings(original)
    assert editor.validation_issues()
    assert editor.settings()["material_layers"] == original["material_layers"]
    assert not editor.layers.add.isEnabled()
    editor.load_settings(material_preset("rock"))
    assert not editor.validation_issues() and editor.layers.add.isEnabled()
