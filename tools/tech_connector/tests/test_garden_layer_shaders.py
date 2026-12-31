"""Material program boundaries from authoring to native layer records and the editor."""
import os

import numpy as np
import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.rendering import material_shader as shaders
from tech_connector.game_engine.rendering.material_layers import compiled_layers, sample_mask, validate_mask
from tech_connector.game_engine.runtime.player_actor_records import _entity_records


def test_level_field_inputs_follow_group_masks_and_preserve_names():
    layer = {"name": "Signal", "surface": {"base_color": "#abcdef"},
             "mask": "volume_heat * weight + volume_density", "parameters": {"weight": .25}}
    source = dict(material_layers=[dict(mask="u", surface=dict(material_layers=[layer]))])
    mask = compiled_layers(source)[1]["mask"]
    assert [i for i in mask if i[0] in (27, 28)] == [[28, 0, 0, 0], [27, 0, 0, 0]]
    np.testing.assert_allclose(sample_mask(layer, .3, .1, volume_density=[.1, .2], volume_heat=.8), [.3, .4])
    # Existing layers may already use unqualified names as numeric controls.
    assert sample_mask(dict(mask="density+heat", parameters=dict(density=.2, heat=.3)), 0, 0) == .5
    with pytest.raises(ValueError, match="surface point"):
        validate_mask(dict(mask="field(u,v)", state={"source": "volume_heat"}))


def test_unbound_field_leaves_saved_level_untouched(tmp_path):
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Room", folder="Assets/Levels").asset_id
    actor = api.create_level_actor(level, "cube", name="Tile")["actor_ids"][0]
    material = api.create_material("Radiant").asset_id
    api.set_material_layers(material, [dict(name="Glow", surface={"metalness": .5}, mask="volume_heat")])
    path = api.database.asset(level).source_path
    original = path.read_bytes()
    with pytest.raises(ValueError, match="3D field"):
        api.apply_material_to_level_actors(level, [actor], material)
    assert original == path.read_bytes()


@pytest.mark.parametrize("source", [
    '#include "file"\nreturn shaded;', 'return shaded; } void Other() {', 'return shaded; /*',
    'while(true) {} return shaded;', 'discard; return shaded;', 'return maskTime;', 'return shaded;\x00',
])
def test_layer_cannot_replace_entry_or_bypass_inputs(source):
    with pytest.raises(ValueError):
        shaders.shader_inputs(source)


def test_shader_controls_propagate_through_layers_and_deduplicate(monkeypatch):
    source = "// volume\nif(seconds > 1) { return shaded; } return float4(uv, 1, 1);"
    assert shaders.shader_inputs(source) == {"seconds", "uv", "shaded"}
    layer = dict(name="Body", surface={"base_color": "#f30abc"}, shader=source)
    passes = compiled_layers(dict(material_layers=[layer]), include_source=True)
    assert passes[0]["shader"] == source and "shader" not in passes[0]["masks"][0]
    calls = []

    def record(body):
        calls.append(body)
        return "cooked", shaders.shader_inputs(body)

    monkeypatch.setattr(shaders, "compile_layer", record)
    shared = {}
    for i in range(3):
        records = _entity_records(dict(name="Unit"+str(i), render=dict(material_layers=passes)), [], [], shared)
        rows = [record.split("\t") for record in records if record.startswith("LAYER_SHADER")]
        assert rows == ([["LAYER_SHADER_V1", "Unit0", "1", "0", "cooked"]] if not i else
                        [["LAYER_SHADER_REF_V1", "Unit"+str(i), "0"]])
    assert calls == [source]


def test_shader_compile_error_keeps_saved_material(monkeypatch, tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Coating").asset_id
    path = api.database.asset(asset).source_path
    original = path.read_bytes()

    def reject(_):
        raise ValueError("diagnostic from compiler")

    monkeypatch.setattr(shaders, "compile_layer", reject)
    with pytest.raises(ValueError, match="Coat.*diagnostic"):
        api.set_material_layers(asset, [dict(name="Coat", surface=dict(metalness=.5), shader="return missing;")])
    assert path.read_bytes() == original


def test_solver_preview_uses_fixed_ranges_and_rejects_invalid_data():
    from tech_connector.game_engine.runtime.volume_playback import HEADER, preview_planes
    placement = dict(shape=[2, 1, 1], channel="speed", value_range=[0., 4.], temperature_range=[273., 373.])
    grid = dict(shape=[2, 1, 1], fields=dict(speed=[1., 6.], temperature=[235., 323.]))
    header, speed, heat, footer = preview_planes({"volume": grid}, placement)
    assert footer == b"TCVEND01"
    assert HEADER.unpack(header) == (b"TCVLIVE1", 2, 1, 1)
    np.testing.assert_equal(np.frombuffer(speed, "<f4"), [.25, 1.])
    np.testing.assert_equal(np.frombuffer(heat, "<f4"), [0., .5])
    with pytest.raises(ValueError, match="dimensions"):
        preview_planes({"volume": dict(grid, shape=[1, 2, 1])}, placement)
    grid["fields"]["speed"][0] = float("nan")
    with pytest.raises(ValueError, match="finite"):
        preview_planes({"volume": grid}, placement)


def test_transfer_editor_preserves_disabled_layers_and_order():
    from PySide6.QtWidgets import QApplication
    from tech_connector.ui.game_engine.scientific_volume_dialogs import VolumeLayersDialog

    app = QApplication.instance() or QApplication([])
    dialog = VolumeLayersDialog(None, "speed")
    assert not dialog.editor.isEnabled()
    dialog._add()
    dialog._add()
    dialog.channel.setCurrentIndex(1)
    dialog.numbers["emission"].setValue(3.4)
    dialog.active.setChecked(False)
    dialog._move(-1)
    dialog.visible_field.setChecked(False)
    dialog.accept()
    first, second = dialog.appearance["transfer_layers"]
    assert not dialog.appearance["visible"] and not first["enabled"]
    assert first["channel"] == "heat" and first["emission"] == 3.4
    assert second["channel"] == "density" and second["enabled"]
    dialog.deleteLater()
    app.processEvents()


@pytest.mark.skipif(not os.environ.get("TC_TEST_LAYER_COMPILER"), reason="Requires the Windows editor shader tool.")
def test_native_compiler_rejects_invalid_hlsl_and_reuses_program():
    with pytest.raises(ValueError, match="GardenLayer.*undeclared"):
        shaders.check_material_shader("return unknown_symbol;")
    source = "return float4(uv,volume.x,sin(seconds));"
    report = shaders.check_material_shader(source)
    assert report["bytes"] > 0 and report["inputs"] == ["seconds", "uv", "volume"]
    prior = shaders._compile.cache_info().hits
    assert shaders.check_material_shader(source) == report
    assert shaders._compile.cache_info().hits == prior+1


def _kernel_test_program():
    """Every supported opcode in dependency order, including a keyed constant."""
    layer = dict(mask=(
        "mix(smoothstep(min(u,v), max(u,v), field(u,v)), noise(x,y), "
        "saturate(abs(z) / (distance + slope))) * (sin(time) - cos(facing)) "
        "+ floor(volume_heat) + step(fract(volume_density), 123.456)"
    ), state={"source": "v"})
    program = validate_mask(layer)[0]
    assert {inst[0] for inst in program} == set(range(29))
    return program


def test_mask_kernel_keeps_live_constants_field_inputs_and_register_order():
    program = _kernel_test_program()
    source = shaders.mask_shader_body(program)
    slot = next(i for i, row in enumerate(program) if row[0] == 0)
    assert f"program[{slot}].y" in source and "123.456" not in source
    assert "maskTime" in source and "float registers[" not in source
    assert "layerField.SampleLevel" in source and "SampleMaterialVolume(input.worldPosition).y" in source
    assert source.count("isfinite(") == len(program)
    assert source.count("precise float m") == len(program)
    assert source.endswith(f"return saturate(m{len(program)-1});")
    program[slot][1:3] = [-1.347, 1]  # Different values and animation binding, same topology.
    assert shaders.mask_shader_body(program) == source
    assert shaders.mask_shader_body(program[:7]) is None
    for row in ([10, 0, len(program), 0], [16, 2.1, 0, 0], [0, "#include", 0, 0],
                [90, 0, 0, 0], [12, True, 0, 0], [0, float("nan"), 0, 0]):
        assert shaders.mask_shader_body(program + [row]) is None


def test_compiled_masks_depend_on_surface_family_but_leave_detail_properties_live():
    graph = _kernel_test_program()
    water = shaders.mask_shader_body(graph, {"family": "water", "scale": 2.})
    assert water == shaders.mask_shader_body(graph, {"family": "water", "scale": 3.})
    assert water != shaders.mask_shader_body(graph, {"family": "wood"})
    assert shaders.mask_shader_body(graph) != shaders.mask_shader_body(graph, {"family": "plain"})


def test_mask_kernel_shares_table_with_authored_shaders_but_not_their_identity(monkeypatch):
    program = _kernel_test_program()
    calls = []
    monkeypatch.setattr(shaders, "compile_mask", lambda body: calls.append(body) or "kernel")
    monkeypatch.setattr(shaders, "compile_layer", lambda body: ("custom", shaders.shader_inputs(body)))
    authored = dict(mask=program, surface={}, shader="return shaded + seconds;")
    automatic = dict(mask=program, surface={})
    shared = {}
    for name in ("First", "Second"):
        records = _entity_records(dict(name=name, render=dict(material_layers=[authored, automatic])), [], [], shared)
        entries = [row.split("\t") for row in records if row.startswith(("LAYER_KERNEL", "LAYER_SHADER"))]
        if name == "First":
            assert entries == [["LAYER_SHADER_V1", name, "1", "0", "custom"],
                               ["LAYER_KERNEL_V1", name, "0", "0", "kernel"]]
        else:
            assert entries == [["LAYER_SHADER_REF_V1", name, "0"], ["LAYER_SHADER_REF_V1", name, "1"]]
    assert calls == [shaders.mask_shader_body(program)]


def test_mask_compiler_falls_back_without_dropping_the_program(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(shaders, "_mask_cache_dir", lambda: None)
    layer = dict(mask=_kernel_test_program(), surface={})
    entity = dict(name="P", render=dict(material_layers=[layer]))
    shared = {}
    for i, (status, out) in enumerate(((2, b""), (1, b""), (0, b"not bytecode"), (0, b""))):
        tool = tmp_path / f"tool{i}"
        if i != 3:
            tool.touch()
        monkeypatch.setattr(shaders, "compiler_path", lambda: tool)
        monkeypatch.setattr(shaders.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=status, stdout=out, stderr=b"unsupported"))
        records = _entity_records(entity, [], [], shared)
        assert not shared
        assert records[-1].startswith("LAYER_RENDER_V1\t")
        assert len(records[-1].split("\t")) >= 4*len(layer["mask"])


def test_mask_file_cache_matches_compiler_revision_and_refuses_corruption(monkeypatch, tmp_path):
    from types import SimpleNamespace

    cache = tmp_path / "editor"
    tool = tmp_path / "bake"
    tool.touch()
    monkeypatch.setattr(shaders, "compiler_path", lambda: tool)
    monkeypatch.setattr(shaders, "_mask_cache_dir", lambda: cache)
    calls = []
    code = (b"DXBC" + b"A"*68).hex()

    def compile_stub(args, **kw):
        assert args[1:] == ["--mask", "--stdin"]
        calls.append(kw["input"])
        return SimpleNamespace(returncode=0, stdout=code.encode())

    monkeypatch.setattr(shaders.subprocess, "run", compile_stub)
    body = shaders.mask_shader_body(_kernel_test_program())
    assert shaders.compile_mask(body) == code
    shaders._compile.cache_clear()
    assert shaders.compile_mask(body) == code and len(calls) == 1
    entry, = cache.glob("*.dxbc")
    entry.write_bytes(entry.read_bytes()[:-1] + b"B")
    shaders._compile.cache_clear()
    assert shaders.compile_mask(body) == code and len(calls) == 2
    tool.write_bytes(b"new")
    assert shaders.compile_mask(body) == code and len(calls) == 3
    assert calls == [body.encode()]*3


@pytest.mark.skipif(not os.environ.get("TC_TEST_LAYER_COMPILER"), reason="Requires the Windows editor shader tool.")
def test_native_mask_kernel_handles_every_operation():
    body = shaders.mask_shader_body(_kernel_test_program())
    assert shaders.compile_mask(body).startswith("44584243")


@pytest.mark.parametrize("dirty", [False, True])
def test_pie_and_standalone_mask_records_follow_selected_player_abi(monkeypatch, tmp_path, dirty):
    from tech_connector.game_engine.runtime import tc_player_build_service as player

    exe = tmp_path / "player"
    tool = tmp_path / "compiler"
    tool.touch()
    monkeypatch.setattr(player, "_resolve_player_executable", lambda _: exe)
    monkeypatch.setattr(shaders, "compiler_path", lambda: tool)
    monkeypatch.setattr(shaders, "compile_mask", lambda source: "44584243" + "ab"*64)
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Preview", folder="Assets/Levels").asset_id
    actor = api.create_level_actor(level, "cube", name="Tile")["actor_ids"][0]
    material = api.create_material("Pattern").asset_id
    api.set_material_layers(material, [dict(name="Coat", surface={"roughness": .65},
                                            mask="smoothstep(.2,.75,u+sin(time*v))")])
    api.apply_material_to_level_actors(level, [actor], material)
    record, doc, blobs, _ = api.level_authoring._load(level)
    manifest = tmp_path / "preview" / "level.tcruntime"

    def cook(selected):
        if dirty:
            player._compile_pie_document_if_changed(record.source_path, manifest, document=doc, blobs=blobs,
                                                     snapshot_key="same", player_executable=selected)
        else:
            player._compile_pie_runtime_if_changed(record.source_path, manifest, player_executable=selected)
        return [row.split("\t")[0] for row in manifest.read_text().splitlines() if row.startswith("LAYER_")]

    ordinary = ["LAYER_RENDER_V1"]
    specialized = [*ordinary, "LAYER_KERNEL_V1"]
    exe.write_bytes(b"LAYER_SHADER_V1\0LAYER_SHADER_REF_V1\0")
    assert cook(exe) == ordinary
    exe.write_bytes(b"LAYER_SHADER_V1\0LAYER_KERNEL_V1\0LAYER_SHADER_REF_V1\0")
    assert cook(exe) == specialized
    assert cook(tmp_path / "absent") == ordinary
    output = player.compile_tcscene_for_runtime(record.source_path, tmp_path / "standalone.tcruntime")
    assert "LAYER_KERNEL_V1\t" in output.runtime_manifest.read_text()
    exe.write_bytes(b"LAYER_SHADER_V1\0LAYER_SHADER_REF_V1\0")
    assert cook(exe) == ordinary


def test_mask_batch_compiles_unique_cold_topologies_once_and_skips_pool_when_warm(monkeypatch, tmp_path):
    from threading import Barrier, enumerate as threads
    from types import SimpleNamespace

    tool = tmp_path / "compiler"
    tool.touch()
    monkeypatch.setattr(shaders, "compiler_path", lambda: tool)
    monkeypatch.setattr(shaders, "_mask_cache_dir", lambda: tmp_path / "shaders")
    startup = Barrier(2, timeout=5.)
    calls = []

    def launch(argv, **kwargs):
        calls.append(kwargs["input"])
        startup.wait()
        return SimpleNamespace(returncode=0, stdout=b"44584243" + b"ba"*64)

    monkeypatch.setattr(shaders.subprocess, "run", launch)
    graph = _kernel_test_program()
    variant = [row.copy() for row in graph]
    next(row for row in variant if row[0] == 0)[1] = 42.4
    layers = [dict(surface={}, mask=program) for program in
              (graph, graph + [[16, 0, 0, 0]], variant, graph[:4])]
    actor = dict(name="Stack", render=dict(material_layers=layers))
    cold = _entity_records(actor, [], [], {})
    assert len(set(calls)) == len(calls) == 2
    assert [row.split("\t")[0] for row in cold if row.startswith(("LAYER_KERNEL", "LAYER_SHADER"))] == [
        "LAYER_KERNEL_V1", "LAYER_KERNEL_V1", "LAYER_SHADER_REF_V1"]
    assert not any(thread.name.startswith("garden-mask") for thread in threads())
    monkeypatch.setattr(shaders, "ThreadPoolExecutor", lambda **kw: pytest.fail("warm cache created workers"))
    assert _entity_records(actor, [], [], {}) == cold
    shaders._compile.cache_clear()
    assert _entity_records(actor, [], [], {}) == cold
    assert len(calls) == 2
