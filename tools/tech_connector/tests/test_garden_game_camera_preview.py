"""Game-camera preview must be asynchronous, read-only and revision-aware."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from threading import Event
import time
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QProcess, QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from tech_connector.game_engine.runtime import tc_player_build_service as player
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
from tech_connector.ui.dcc_viewer.scene_document_lifecycle import SceneDocumentLifecycle
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import MayaViewportCamera
from tech_connector.ui.game_engine import game_camera_preview as preview
from tech_connector.ui.game_engine import live_game_viewport as live
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow


@pytest.mark.parametrize("dirty", [False, True])
@pytest.mark.parametrize("reference", ["relative", "declared", "assets.sqlite", "assets.sqlite3"])
def test_pie_caches_recheck_compiled_effect_inputs(tmp_path, monkeypatch, reference, dirty):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    source = tmp_path / "Assets" / "Pulse.tcfxbin"
    source.parent.mkdir()
    effect = {"schema": "tech_connector.runtime.effect_system.v1", "duration": 2,
              "emitters": [{"count": 3, "renderers": [{"type": "sprite"}]}]}
    source.write_text(json.dumps(effect), encoding="utf-8")
    scene = source.parent / "Levels" / "Test.tcscene"
    scene.parent.mkdir()
    doc = FederatedSceneDocument(name="Preview")
    ref = "Assets/Pulse.tcfxbin"
    runtime = doc.metadata["runtime_world"] = {}
    if reference == "declared":
        runtime["assets"] = [{"type": "effect", "id": "pulse", "source": ref}]
        ref = "pulse"
    elif reference.startswith("assets."):
        db = AssetDatabase(tmp_path / ".tech_connector" / reference)
        ref = db.register_asset(source, "tc.effect_system").asset_id
    runtime["entities"] = [{"name": "Emitter", "components": [{"type": "effect", "effect_asset_id": ref}]}]
    save_federated_scene(scene, doc)
    output = tmp_path / "pie" / "preview.tcruntime"
    compile_manifest = player.compile_tcscene_for_runtime
    compiles = []

    def counted(*args, **kwargs):
        compiles.append(True)
        return compile_manifest(*args, **kwargs)

    monkeypatch.setattr(player, "compile_tcscene_for_runtime", counted)

    def play():
        if dirty:
            player._compile_pie_document_if_changed(scene, output, document=doc, snapshot_key="revision-1")
        else:
            player._compile_pie_runtime_if_changed(scene, output)
        return output.read_text(encoding="utf-8")

    first = play()
    assert "FX_BIND" in first and "Pulse.tcfxbin" not in first
    assert play() == first and len(compiles) == 1
    stamp = source.stat()
    effect["emitters"][0]["count"] = 7
    source.write_text(json.dumps(effect), encoding="utf-8")
    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    changed = play()
    assert changed != first and len(compiles) == 2
    if dirty:
        runtime["entities"][0]["components"][0]["parameters"] = {"intensity": 0.25}
        assert play() != changed and len(compiles) == 3
    source.unlink()
    with pytest.raises(ValueError, match="Missing gameplay effect"):
        play()


def test_compilation_does_not_publish_effects_changed_mid_cook(tmp_path, monkeypatch):
    from tech_connector.game_engine.assets.effect_asset_service import effect_system_defaults
    from tech_connector.game_engine.runtime import player_effect_records

    asset = tmp_path / "Sparks.tcfx"
    asset.write_text(json.dumps({"properties": effect_system_defaults()}), encoding="utf-8")
    doc = FederatedSceneDocument(name="Unsaved")
    doc.metadata["runtime_world"] = {
        "entities": [{"name": "Spark", "components": [{"type": "effect", "effect_asset_id": asset.name}]}]
    }
    output = tmp_path / "preview.tcruntime"
    prepare = player_effect_records.compile_effect_payload

    def edit_during_compile(*args, **kwargs):
        result = prepare(*args, **kwargs)
        asset.write_text(json.dumps({"properties": effect_system_defaults(seed=5)}), encoding="utf-8")
        return result

    monkeypatch.setattr(player_effect_records, "compile_effect_payload", edit_during_compile)
    with pytest.raises(RuntimeError, match="effect changed during compilation"):
        player._compile_pie_document_if_changed(
            tmp_path / "Level.tcscene", output, document=doc, snapshot_key="changing"
        )
    assert not output.exists()
    assert not output.with_suffix(".tcruntime.snapshot-cache.json").exists()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def editor(tmp_path, app):
    scene = tmp_path / "Preview.tcscene"
    scene.write_bytes(b"saved level")

    def build(parent):
        viewport = QWidget(parent)
        viewport.selected_level_actor_proxies = lambda: []
        viewport._federated_scene_path = str(scene)
        viewport._scene_lifecycle = SceneDocumentLifecycle()
        viewport.suspensions = []
        viewport.set_viewport_rendering_suspended = viewport.suspensions.append
        return viewport

    window = EngineWorkspaceWindow(tmp_path, viewport_factory=build)
    window.show()
    window._show_level_viewport()
    app.processEvents()
    try:
        yield window
    finally:
        window.camera_preview.dismiss()
        window.close()
        window.deleteLater()
        # processEvents() alone defers deletion until a later test enters a nested Qt event loop.
        # Dispose this workspace here, before its temporary level is removed.
        app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
        app.processEvents()
        assert window not in app.topLevelWidgets()
        assert scene.read_bytes() == b"saved level"


def _until(app, test):
    deadline = time.monotonic() + 5
    while not test():
        assert time.monotonic() < deadline
        app.processEvents()
        time.sleep(0.005)


def _image():
    result = QImage(1280, 720, QImage.Format_RGB32)
    result.fill(0xFF557799)
    return result


@pytest.mark.parametrize("size", [(1050, 615), (1744, 960)])
def test_lighting_opens_with_room_for_camera_and_look(app, editor, size):
    editor.resize(*size)
    app.processEvents()
    editor._show_lighting()
    app.processEvents()
    panel = editor.world_settings
    area = editor.world_settings_dock.widget().viewport()
    assert area.height() > 120
    for control in (panel.preview_camera, panel.look.preset):
        assert control.isVisible()
        assert area.rect().contains(control.mapTo(area, control.rect().center()))


def test_dirty_preview_freezes_the_snapshot_and_stays_in_edit_mode(app, editor, monkeypatch):
    viewport = editor.viewport
    viewport._scene_lifecycle.mark_dirty()
    graph = {"joints": ["root"]}
    viewport.build_play_in_editor_document = lambda: SimpleNamespace(rig_graph=graph)
    blob = bytearray(b"saved")
    viewport._federated_scene_blobs = {"model": blob}
    viewport._runtime_world_state = {"rendering": {"texture_filter": "nearest"}}
    requests = []
    monkeypatch.setattr(preview, "_render", lambda *args: requests.append(args) or _image())
    editor.world_settings.preview_camera.click()
    graph["joints"].append("child")
    blob[0] = 120
    panel = editor.camera_preview
    _until(app, lambda: panel._job is None)
    assert panel.isVisible() and panel.image.image.width() == 1280
    assert panel.image.pixelated
    assert len(requests) == 1
    scene, request, _, renderer = requests[0]
    assert renderer == "d3d11"
    assert scene == editor.current_level_path
    assert request["_document"].rig_graph == {"joints": ["root"]}
    assert request["_blobs"] == {"model": b"saved"}
    assert viewport._scene_lifecycle.dirty and editor._mode == "edit"
    panel.back.click()
    assert panel.isHidden() and panel.image.image.isNull()
    assert viewport.suspensions[-2:] == [True, False]


def test_revision_change_disallows_late_images_and_refreshes_once(app, editor, monkeypatch):
    panel = editor.camera_preview
    release = Event()
    requests = []

    def draw(*args):
        requests.append(args)
        assert release.wait(5)
        return _image()

    monkeypatch.setattr(preview, "_render", draw)
    editor.preview_camera_action.trigger()
    editor.preview_camera_action.trigger()
    _until(app, lambda: bool(requests))
    assert not panel.refresh.isEnabled()
    assert len(requests) == 1 and requests[0][1] == {}
    editor.viewport._scene_lifecycle.mark_dirty()
    release.set()
    _until(app, lambda: panel._job is None)
    assert panel.image.image.isNull()
    assert "Level changed" in panel.message.text()
    panel.refresh.click()
    assert "cannot preview unsaved edits" in panel.message.text()
    assert len(requests) == 1
    editor.viewport._scene_lifecycle.mark_clean()
    panel.refresh.click()
    _until(app, lambda: panel._job is None)
    assert not panel.image.image.isNull() and len(requests) == 2


def test_home_cancels_a_running_preview_and_discards_its_image(app, editor, monkeypatch):
    started = Event()
    stopped = Event()

    def draw(scene, request, cancel, renderer):
        started.set()
        if cancel.wait(5):
            stopped.set()
        return _image()

    monkeypatch.setattr(preview, "_render", draw)
    editor.preview_camera_action.trigger()
    _until(app, started.is_set)
    assert editor.show_game_home()
    _until(app, stopped.is_set)
    assert editor.camera_preview.isHidden()
    assert editor.viewport.suspensions[-1]
    assert editor.camera_preview.image.image.isNull()


def test_older_player_is_never_sent_a_level(monkeypatch, tmp_path):
    calls = []

    def run(arguments, **kwargs):
        calls.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, b"--headless --frames")

    monkeypatch.setattr(player, "_resolve_player_executable", lambda value: tmp_path / "player.exe")
    monkeypatch.setattr(preview.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="Update the Windows player"):
        preview._render("preview.tcscene", {}, Event())
    assert calls == [[str(tmp_path / "player.exe"), "--help"]]


def test_level_required_and_failure_explained(app, editor, monkeypatch):
    def fail(*args):
        raise RuntimeError("Missing surface texture")

    monkeypatch.setattr(preview, "_render", fail)
    editor.preview_camera_action.trigger()
    panel = editor.camera_preview
    _until(app, lambda: panel._job is None)
    assert "Missing surface texture" in panel.message.text()
    assert panel.refresh.isEnabled() and panel.image.image.isNull()
    panel.back.click()
    editor.viewport._federated_scene_path = ""
    editor.preview_camera_action.trigger()
    assert panel.isHidden()
    assert "Open or save a level" in editor.status_label.text()


@pytest.mark.parametrize("width,height", [(901, 334), (640, 840), (1280, 720)])
def test_native_camera_crop_keeps_pick_positions_at_any_aspect(app, width, height):
    camera = MayaViewportCamera(eye=(0, 2, -6), target=(0, 1, 1), up=(0, 1, 0))
    camera.left_handed = True
    canvas = QWidget()
    canvas.resize(width, height)
    viewport = SimpleNamespace(canvas=canvas, viewport_camera=camera)
    command, crop = live._editor_camera(viewport)
    native = MayaViewportCamera(eye=camera.eye, target=camera.target, up=camera.up,
                                fov_degrees=float(command.split()[-1]))
    native.left_handed = True
    for point in ((0, 1, 1), (0.8, 0.6, 0), (-0.6, 1.7, 1)):
        x, y, _ = native.project_world_to_screen(point, 1280, 720)
        sx, sy, _ = camera.project_world_to_screen(point, width, height)
        assert (x - crop.x()) * width / crop.width() == pytest.approx(sx)
        assert (y - crop.y()) * height / crop.height() == pytest.approx(sy)
    camera.up = (0, -1, 7)
    assert live._editor_camera(viewport) is None
    camera.up = (0, 1, 0)
    camera.eye = camera.target
    assert live._editor_camera(viewport) is None


@pytest.fixture
def stream(app, editor, tmp_path, monkeypatch):
    """Exercise actual Qt pipes and cleanup with a tiny headless protocol peer."""
    log = tmp_path / "commands.txt"
    peer = tmp_path / "peer.py"
    peer.write_text(
        "import sys, os\n"
        "tick = 12\n"
        "import json\n"
        "device = dict(renderer_backend=sys.argv[2], gpu_adapter_name='Mock adapter', gpu_software_adapter=False)\n"
        "print('TC_PREVIEW_DEVICE', json.dumps(device), flush=True)\n"
        "print('TC_PREVIEW_READY', flush=True)\n"
        "for line in sys.stdin:\n"
        "    command = line.split()[0]\n"
        "    with open(sys.argv[1], 'a') as log: print(command, file=log)\n"
        "    if command == 'quit': break\n"
        "    if command == 'scene': tick = 12\n"
        "    if command in ('fxseek', 'camera') and os.path.exists(sys.argv[1] + '.clock'):\n"
        "        if command == 'fxseek':\n"
        "            assert line.split()[2] == 'camera'\n"
        "            tick = int(line.split()[1])\n"
        "        print('TC_PREVIEW_FX_CLOCK', tick, flush=True)\n"
        "    if command == 'camera' and os.path.exists(sys.argv[1] + '.fx'):\n"
        "        print('TC_PREVIEW_FX_ACTIVE', flush=True)\n"
        "    if command == 'fail': print('TC_PREVIEW_ERROR Bad scene', flush=True)\n"
        "    else: print('TC_PREVIEW_READY' if command in ('scene', 'look', 'volume') else 'TC_PREVIEW_FRAME', flush=True)\n"
    )

    class Pipe(QProcess):
        def start(self, program, args):
            assert args[0] == "--preview-stream"
            assert "--require-renderer" in args
            super().start(sys.executable, [str(peer), str(log), args[args.index("--renderer") + 1]])

    monkeypatch.setattr(live, "QProcess", Pipe)
    monkeypatch.setattr(live, "mmap", SimpleNamespace(mmap=lambda fd, size, tagname: _make_frame(size)))
    monkeypatch.setattr(live, "subprocess", SimpleNamespace(run=lambda *a, **k: SimpleNamespace(stdout=b"--preview-stream")))
    monkeypatch.setattr(player, "_resolve_player_executable", lambda _: tmp_path / "player")
    compiled = []
    directories = []

    def compile_scene(source, target, **kwargs):
        compiled.append("scene")
        directories.append(target.parent)
        return SimpleNamespace(runtime_manifest=target)

    def compile_look(source, document, target):
        compiled.append("look")
        directories.append(target.parent)
        return True

    monkeypatch.setattr(player, "compile_tcscene_for_runtime", compile_scene)
    monkeypatch.setattr(player, "compile_preview_lighting", compile_look)
    view = editor.viewport
    view._runtime_world_state = {"entities": [{"name": "Tree"}]}
    view.viewport_camera = MayaViewportCamera()
    view.viewport_camera.left_handed = True
    view.canvas = QWidget(view)
    view.canvas.resize(640, 360)
    view.canvas.dcc_viewport_projection_rect = lambda: QRectF(view.canvas.rect())
    view.build_play_in_editor_document = lambda: SimpleNamespace(rig_graph=None)
    renderer = editor.live_view
    renderer.supported = True
    renderer.set_enabled(True)
    _until(app, lambda: bool(renderer._last_camera))
    yield renderer, log, compiled
    renderer.stop()
    _until(app, lambda: "quit" in log.read_text() and not any(path.exists() for path in directories))


def _make_frame(size):
    import mmap
    mapping = mmap.mmap(-1, size)
    mapping[:4] = bytes((97, 54, 22, 255))
    return mapping


def test_volume_edits_use_latest_sample_release_mapping_and_restore_without_recompile(stream, app):
    renderer, log, compiled = stream
    world = renderer.viewport._runtime_world_state
    world["scientific_volume"] = dict(shape=[1, 1, 2], channel="dye", value_range=[0., 2.],
                                      temperature_range=[100., 200.], simulation_asset_id="experiment")
    frame = dict(volume=dict(shape=[1, 1, 2], fields=dict(dye=[1., 2.], temperature=[110., 150.])))
    with pytest.raises(ValueError, match="Bake"):
        renderer.preview_volume(frame, "other")
    renderer.preview_volume(frame, "experiment")
    mapping = renderer._volume_mapping
    assert mapping[:8] == b"TCVLIVE1" and not mapping.closed
    for _ in range(5):
        renderer.preview_volume(frame, "experiment")
    assert renderer._volume_mapping is mapping
    _until(app, lambda: log.read_text().count("volume") == 2 and renderer._pending is None)
    assert mapping.closed and renderer._volume_mapping is None
    assert renderer._volume_linked
    renderer.preview_volume()
    _until(app, lambda: log.read_text().count("volume") == 3 and renderer._pending is None)
    assert not renderer._volume_linked and compiled == ["scene"]


def test_native_effect_requests_frames_only_while_particles_are_active(stream, app):
    renderer, log, compiled = stream
    flag = log.with_suffix(".txt.fx")
    flag.touch()
    renderer._request_frame(animate=True)
    _until(app, lambda: renderer._poll.interval() == 40)
    flag.unlink()
    _until(app, lambda: not renderer._pending)
    renderer._request_frame(animate=True)
    _until(app, lambda: renderer._poll.interval() == 80)
    assert not renderer._fx_active and compiled == ["scene"]


def test_effect_timeline_coalesces_scrubs_and_keeps_paused_camera_moves_off_gameplay(stream, app, editor):
    renderer, log, compiled = stream
    assert renderer.fx_controls.isHidden()
    log.with_suffix(".txt.clock").touch()
    renderer._request_frame(animate=True)
    _until(app, lambda: renderer._fx_tick == 12)
    assert renderer.fx_controls.isVisible()
    renderer.fx_pause.click()
    _until(app, lambda: not renderer._pending)
    assert renderer.fx_pause.text() == "Resume FX"
    renderer.fx_timeline.setValue(90)
    for frame in range(89, 13, -1):
        renderer.fx_timeline.setValue(frame)
    _until(app, lambda: renderer._fx_tick == 14 and not renderer._pending)
    assert renderer.fx_frame.value() == 14
    # One pause, one in flight, and only the last requested slider value.
    assert log.read_text().splitlines().count("fxseek") == 3
    camera = renderer._last_camera
    editor.viewport.viewport_camera.tumble(20, 10)
    renderer.update_view()
    _until(app, lambda: renderer._last_camera != camera and not renderer._pending)
    assert log.read_text().splitlines()[-1] == "fxseek"
    renderer.fx_frame.setValue(0)
    _until(app, lambda: renderer._fx_tick == 0 and not renderer._pending)
    commands = log.read_text()
    for _ in range(4):
        renderer.update_view()
        app.processEvents()
    assert not renderer._pending and log.read_text() == commands
    assert compiled == ["scene"] and "game" not in commands
    renderer.fx_pause.click()
    _until(app, lambda: not renderer._pending)
    assert renderer._fx_target is None and log.read_text().splitlines()[-1] == "camera"


def test_effect_scrub_survives_camera_switch_and_hot_reload_but_not_effect_removal(stream, app, editor):
    renderer, log, compiled = stream
    clock = log.with_suffix(".txt.clock")
    clock.touch()
    renderer._request_frame(animate=True)
    _until(app, lambda: renderer._fx_tick == 12)
    renderer.fx_frame.setValue(46)
    _until(app, lambda: renderer._fx_tick == 46)
    editor.preview_game_camera()
    _until(app, lambda: renderer._last_camera == "game")
    assert renderer.fx_controls.isHidden()
    editor.camera_preview.dismiss()
    _until(app, lambda: renderer.fx_controls.isVisible() and not renderer._pending)
    assert renderer._fx_tick == 46 and log.read_text().splitlines()[-1] == "fxseek"
    renderer.refresh()
    _until(app, lambda: renderer._active == renderer._source() and not renderer._pending)
    assert renderer._fx_tick == 46 and log.read_text().splitlines()[-3:] == ["scene", "camera", "fxseek"]
    clock.unlink()
    renderer.refresh()
    _until(app, lambda: renderer._active == renderer._source() and not renderer._pending)
    assert renderer.fx_controls.isHidden() and renderer._fx_target is None
    assert compiled == ["scene", "scene", "scene"]
    assert log.read_text().splitlines()[-2:] == ["scene", "camera"]


def test_live_camera_does_not_recompile_on_camera_moves_or_change_selection(stream, app, editor):
    renderer, log, compiled = stream
    process = renderer._process.processId()
    selected = {"name": "Tree"}
    editor.viewport._selected_scene_proxy = selected
    assert renderer._image.pixelColor(0, 0).getRgb() == (22, 54, 97, 255)
    renderer._memory[0] = 17
    assert renderer._image.pixelColor(0, 0).blue() == 97
    original = renderer._last_camera
    editor.viewport.viewport_camera.tumble(30, 25)
    image = QImage(640, 360, QImage.Format_RGB32)
    with QPainter(image) as painter:
        assert renderer.paint(painter)
        assert renderer.paint(painter)
    _until(app, lambda: renderer._last_camera != original)
    assert log.read_text().splitlines() == ["camera", "camera"]
    assert renderer._image.pixelColor(0, 0).blue() == 17
    editor.preview_game_camera()
    _until(app, lambda: renderer._last_camera == "game")
    assert not editor.camera_preview.image.image.isNull()
    editor.camera_preview.dismiss()
    _until(app, lambda: renderer._last_camera.startswith("camera"))
    assert editor.viewport._selected_scene_proxy is selected
    assert renderer._process.processId() == process
    assert compiled == ["scene"]


def test_live_look_coalesces_edits_and_never_skips_an_intervening_scene_edit(stream, app, editor):
    renderer, log, compiled = stream
    pid = renderer._process.processId()
    for _ in range(5):
        editor._world_settings_changed(look_only=True)
    _until(app, lambda: renderer._active == renderer._source() and bool(renderer._last_camera))
    assert compiled == ["scene", "look"]
    assert log.read_text().splitlines() == ["camera", "look", "camera"]
    editor.viewport._scene_lifecycle.mark_dirty()
    editor._world_settings_changed(look_only=True)
    _until(app, lambda: renderer._active == renderer._source() and bool(renderer._last_camera))
    assert compiled == ["scene", "look", "scene"]
    assert renderer._process.processId() == pid
    assert editor.viewport._scene_lifecycle.dirty


def test_live_preview_releases_worker_on_home_and_leaves_dcc_views_usable(stream, app, editor):
    renderer, log, _ = stream
    for attr, value in [("show_wireframe", True), ("viewport_mode", "Paint"), ("viewport_display_source", "dcc")]:
        setattr(editor.viewport, attr, value)
        assert not renderer._can_edit()
        delattr(editor.viewport, attr)
    assert renderer._can_edit()
    assert editor.show_game_home()
    _until(app, lambda: renderer._process is None)
    assert renderer._memory is None
    assert renderer._image.isNull()


def test_preview_failure_explains_fallback_and_does_not_relaunch_in_a_loop(stream, app, editor):
    renderer, log, compiled = stream
    renderer._send("fail")
    _until(app, lambda: bool(renderer._failed))
    assert renderer._image.isNull()
    assert "Bad scene" in renderer.badge.toolTip()
    assert "Bad scene" in editor.output_log.toPlainText()
    for _ in range(10):
        renderer.update_view()
    assert compiled == ["scene"]
    assert renderer._process is None


def test_live_renderer_releases_on_play_and_restores_on_stop(stream, app, editor):
    renderer, log, compiled = stream
    assert editor.set_mode("play")
    _until(app, lambda: "quit" in log.read_text())
    assert not renderer._process and renderer._memory is None and renderer._image.isNull()
    assert editor.set_mode("edit")
    _until(app, lambda: bool(renderer._last_camera))
    assert compiled == ["scene", "scene"]
    assert log.read_text().splitlines() == ["camera", "quit", "camera"]


def test_rejected_light_patch_switches_to_full_scene_once(stream, app, editor, monkeypatch):
    renderer, log, compiled = stream
    send = renderer._send
    monkeypatch.setattr(renderer, "_send", lambda request: send("fail" if request.startswith("look ") else request))
    editor._world_settings_changed(look_only=True)
    _until(app, lambda: renderer._active == renderer._source() and bool(renderer._last_camera))
    assert compiled == ["scene", "look", "scene"]
    assert log.read_text().splitlines() == ["camera", "fail", "scene", "camera"]
    assert "Bad scene" in editor.output_log.toPlainText()
    assert not renderer._failed


def test_older_player_never_receives_a_live_scene(app, editor, tmp_path, monkeypatch):
    commands = []

    def probe(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(stdout=b"--preview-frame")

    monkeypatch.setattr(player, "_resolve_player_executable", lambda _: tmp_path / "player")
    monkeypatch.setattr(live, "subprocess", SimpleNamespace(run=probe))
    view = editor.viewport
    view._runtime_world_state = {"entities": [{"name": "Tree"}]}
    view.viewport_camera = MayaViewportCamera()
    view.viewport_camera.left_handed = True
    view.canvas = QWidget(view)
    renderer = editor.live_view
    renderer.supported = True
    renderer.set_enabled(True)
    _until(app, lambda: bool(renderer._failed))
    assert commands == [[str(tmp_path / "player"), "--help"]]
    assert "Update the Windows player" in renderer.badge.toolTip()
    assert renderer._process is None


@pytest.mark.parametrize("change_view", [False, True])
def test_prepared_native_frame_commits_only_to_the_matching_view(stream, app, editor, change_view):
    """Scene compile, native startup and editor mesh assembly can complete in either order."""
    renderer, log, compiled = stream
    view = editor.viewport
    path = view._federated_scene_path
    editor._pending_level_load_path = path
    editor._show_loaded_level = True
    assert renderer.can_prepare(path)
    original = view.viewport_camera
    document = SimpleNamespace(metadata={}, viewport={"camera": {
        "eye": original.eye, "target": original.target, "up": original.up,
        "fov_degrees": original.fov_degrees,
    }})
    renderer.prepare_level(path)(document, {})
    _until(app, lambda: bool(renderer._staged_frame))
    assert renderer._image.isNull()
    pid = renderer._process.processId()
    assert compiled == ["scene", "scene"]
    if change_view:
        original.tumble(17, 9)
    view._runtime_world_state = {"entities": [{"name": "Another tree"}]}
    editor._pending_level_load_path = ""
    renderer.finish_prepare(True)
    renderer.update_view()
    _until(app, lambda: bool(renderer._last_camera))
    assert renderer._last_camera == live._editor_camera(view)[0]
    assert log.read_text().splitlines().count("camera") == 2 + int(change_view)
    assert renderer._active == renderer._source()
    assert renderer._process.processId() == pid
    assert compiled == ["scene", "scene"]


@pytest.mark.parametrize("cause", ["failed", "edited", "reloaded", "changed_path", "skipped"])
def test_pending_frame_cannot_escape_cancelled_or_stale_load(stream, app, editor, cause):
    renderer, log, compiled = stream
    view = editor.viewport
    path = view._federated_scene_path
    editor._pending_level_load_path = path
    editor._show_loaded_level = True
    prepare = renderer.prepare_level(path)
    if cause != "skipped":
        prepare(SimpleNamespace(metadata={}, viewport={"camera": {"target": (1, 2, 3)}}), {})
        _until(app, lambda: bool(renderer._staged_frame))
    if cause == "edited":
        view._scene_lifecycle.mark_dirty()
    elif cause == "reloaded":
        renderer.refresh()
    elif cause == "changed_path":
        view._federated_scene_path = "elsewhere.tcscene"
    editor._pending_level_load_path = ""
    renderer.finish_prepare(cause != "failed")
    assert not renderer._active and not renderer._loading and renderer._image.isNull()
    assert renderer._staged_frame is None and renderer._process is None
    assert renderer._job is None
    renderer.stop()
    view._scene_lifecycle.mark_clean()


def test_queued_proxy_assembly_preserves_topology_uvs_colors_and_identity(tmp_path, app):
    from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
    from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_05 import _assemble_level_mesh, _LevelProxyMesh
    from tech_connector.ui.dcc_viewer.mesh_painter.workers import FederatedSceneLoadWorker

    part = tmp_path / "panel.obj"
    part.write_text(
        "v 7 0 0\nv 9 0 0\nv 9 2 0\nv 7 2 0\n"
        "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvt .125 .5\n"
        "f 1/1 2/2 3/3 4/4\nf 1/5 3/3 2/2\n"
    )
    world = {"template_contract": {}, "entities": [{
        "name": "Panel", "render": {"mesh": str(part), "preserve_source_units": True,
                                    "base_color": [.423, .5, .899]},
        "transform": {"position": [2, 4, 7]},
    }]}
    level = tmp_path / "level.tcscene"
    save_federated_scene(level, FederatedSceneDocument(metadata={"runtime_world": world}))
    worker = FederatedSceneLoadWorker(str(level))
    worker.gpu_enabled = True
    worker.assemble_mesh = _assemble_level_mesh
    prepared, completed = [], []
    worker.prepare_player = lambda snapshot, blobs: prepared.append(snapshot)
    worker.finished.connect(lambda *args: completed.append(args))
    worker.run()
    ok, result, reason, _ = completed[0]
    assert ok, reason
    assert "runtime_source_models" not in result
    assert "entity_id" not in prepared[0].metadata["runtime_world"]["entities"][0]
    queued = result["assembled_mesh"]
    direct = _LevelProxyMesh()
    direct.mesh = None
    direct._federated_scene_path = str(level)
    direct._runtime_world_state = world
    direct.gpu_viewport_enabled = True
    assert direct._restore_runtime_world_proxies() == 1
    assert queued.vertices == direct.mesh.vertices
    assert queued.default_pose == direct.mesh.default_pose
    assert queued.faces == [(0, 1, 2), (0, 2, 3), (4, 2, 1)]
    assert queued.vertices[4].u == .125 and queued.vertices[0].x == 9
    assert queued.scene_proxy_objects == direct.mesh.scene_proxy_objects
    assert queued.face_colors == direct.mesh.face_colors
    queued.face_colors[0].setAlpha(0)
    assert queued.face_colors[1].alpha() == 255


def test_missing_player_is_probed_only_once_during_open(stream, app, editor, monkeypatch):
    renderer, log, compiled = stream
    editor._pending_level_load_path = editor.viewport._federated_scene_path
    editor._show_loaded_level = True
    probes = []

    def older_player(*args, **kwargs):
        probes.append(args[0])
        return SimpleNamespace(stdout=b"--preview-frame")

    monkeypatch.setattr(live, "subprocess", SimpleNamespace(run=older_player))
    renderer.prepare_level(editor._pending_level_load_path)(SimpleNamespace(metadata={}, viewport={}), {})
    _until(app, lambda: bool(renderer._failed))
    editor._pending_level_load_path = ""
    renderer.finish_prepare(True)
    renderer.update_view()
    assert renderer._failed == renderer._source()
    assert renderer._job is None and renderer._process is None
    assert renderer.badge.text() == "Editor view"
    assert len(probes) == 1


def test_preparation_skips_recovery_play_and_unsupported_modes(stream, editor):
    renderer, log, compiled = stream
    path = editor._pending_level_load_path = editor.viewport._federated_scene_path
    editor._show_loaded_level = True
    assert renderer.can_prepare(path)
    editor._pending_level_recovery = True
    assert not renderer.can_prepare(path)
    editor._pending_level_recovery = False
    editor._level_to_play = path
    assert not renderer.can_prepare(path)
    editor._level_to_play = ""
    editor.viewport._engine_view_mode = "wireframe"
    assert not renderer.can_prepare(path)


def test_saved_camera_rejects_incomplete_vectors():
    from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import saved_camera

    document = SimpleNamespace(metadata={}, viewport={"camera": {"eye": [2.0, 5.0]}})
    with pytest.raises(ValueError, match="three values"):
        saved_camera(document, MayaViewportCamera())


def test_renderer_selection_restarts_live_process_and_passes_backend_to_pie(app, editor, stream):
    live_view, _log, _compiled = stream
    prior = live_view._process
    assert live_view.adapter == "Mock adapter"
    selected = next(action for action in editor.renderer_choices.actions() if action.data() == "d3d12")
    selected.trigger()
    _until(app, lambda: bool(live_view._last_camera and live_view.adapter))
    assert live_view._process is not prior
    assert "D3D12" in live_view.badge.text()
    assert "Mock adapter" in live_view.badge.toolTip()
    requests = []
    editor.playRequested.connect(requests.append)
    assert editor.set_mode("play")
    assert requests[0]["renderer"] == "d3d12"
    assert requests[0]["scene_path"] == editor.current_level_path
    editor.set_mode("edit")
