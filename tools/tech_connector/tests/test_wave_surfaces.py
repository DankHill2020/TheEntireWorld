"""Exercise saved Garden geometry through the public API, cook and PIE revision cache."""

import math

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime import tc_player_build_service as player


@pytest.fixture
def sheet(tmp_path):
    api = TCEditorAPI(tmp_path / "project")
    level = api.create_asset("tc.level", "Wave", folder="Assets/Levels").asset_id
    key = api.create_level_actor(level, "cube", name="Surf", location=(2., .45, -4.),
                                 rotation=(0., 90., 0.), scale=(4., .25, 2.))["actor_ids"][0]
    return api, level, key


def test_scaled_grid_uses_the_same_triangles_for_visuals_and_contacts(sheet, tmp_path):
    api, level, key = sheet
    material = api.create_material("Foam").asset_id
    api.apply_material_to_level_actors(level, [key], material)
    original = api.level_actors(level)
    params = dict(amplitude=.5, wavelength=4., period=2., direction=(1., 0.), divisions=4)
    result = api.set_wave_surface(level, key, **params)
    assert result["verified"] and result["triangles"] == 32
    assert not api.set_wave_surface(level, key, **params)["changed"]
    actor, = api.level_actors(level)
    assert actor["render"] == original[0]["render"]
    assert actor["collider"]["terrain_wave"] == dict(amplitude=2., wavelength=1., period=2.,
                                                       direction=[1., 0.], phase=0., surface_grid=True)
    path = tmp_path / "out" / "test.tcruntime"
    player.compile_tcscene_for_runtime(api.database.asset(level).source_path, path)
    rows = path.read_text().splitlines()
    collider, = (row.split("\t") for row in rows if row.startswith("COLLIDER\tSurf\t"))
    assert len(collider) == 25 and collider[-1] == "1"
    # Halfway between rest and crest the *triangle* is halfway up, below the ideal sine.
    sample = api.sample_wave_surface(level, key, u=.625, v=.5)
    assert sample["position"] == pytest.approx((2., .70, -4.5))
    length = math.hypot(1., .5)
    assert sample["normal"] == pytest.approx([0., 1./length, .5/length])
    assert api.sample_wave_surface(level, key, u=.625, v=.7)["triangle"] == sample["triangle"] + 1
    assert api.sample_wave_surface(level, key, u=.625, v=.7)["height"] == pytest.approx(.7)
    heights = [api.sample_wave_surface(level, key, u=.75, time_seconds=t)["height"] for t in (0., 1., 2.)]
    assert heights == pytest.approx([.95, -.05, .95])
    assert api.sample_wave_surface(level, key, u=1., v=1.)["triangle"] == 31
    assert api.set_wave_surface(level, key, enabled=False)["verified"]
    assert api.level_actors(level) == original
    assert not api.set_wave_surface(level, key, enabled=False)["changed"]
    with pytest.raises(ValueError, match="editable wave"):
        api.sample_wave_surface(level, key)


def test_edit_and_restore_keep_other_surfaces_and_collect_only_unused_grids(sheet):
    api, level, key = sheet
    other = api.create_level_actor(level, "cube", name="Another")["actor_ids"][0]
    original = api.level_actors(level)
    for actor_id in (key, other):
        api.set_wave_surface(level, actor_id, divisions=12, phase=90.)
    assert len(api.level_authoring._load(level)[2]) == 1
    api.set_wave_surface(level, key, divisions=8, phase=-90.)
    assert len(api.level_authoring._load(level)[2]) == 2
    assert api.sample_wave_surface(level, key)["height"] == pytest.approx(.33)
    api.set_wave_surface(level, key, enabled=False)
    assert len(api.level_authoring._load(level)[2]) == 1
    assert api.sample_wave_surface(level, other)["height"] == pytest.approx(.12)
    api.set_wave_surface(level, other, enabled=False)
    assert not api.level_authoring._load(level)[2]
    assert api.level_actors(level) == original


def test_rejected_settings_leave_level_intact(sheet):
    api, level, key = sheet
    path = api.database.asset(level).source_path
    before = path.read_bytes()
    for options in (dict(amplitude=math.inf), dict(direction=(0., 0.)), dict(wavelength=.001),
                    dict(phase=True), dict(size=(1., -1.)), dict(divisions=257), dict(period=0.)):
        with pytest.raises(ValueError):
            api.set_wave_surface(level, key, **options)
    assert path.read_bytes() == before


@pytest.mark.parametrize("problem", ["locked", "rigged", "dynamic", "offset", "trigger", "tilted", "deformer"])
def test_ineligible_actors_are_not_replaced(sheet, problem):
    api, level, key = sheet
    record, document, blobs, world = api.level_authoring._load(level, editing=True)
    actor = world["entities"][0]
    if problem == "locked":
        actor["editor_locked"] = True
    elif problem == "rigged":
        actor["render"]["skin_binding"] = "skeleton"
    elif problem == "dynamic":
        actor["rigid_body"] = {"mass": 1.}
    elif problem == "offset":
        actor["collider"]["center_offset"] = [0., 1., 0.]
    elif problem == "trigger":
        actor["collider"]["trigger"] = True
    elif problem == "tilted":
        actor["transform"]["rotation"][0] = 1.
    elif problem == "deformer":
        actor["mesh_deformers"] = []
    document.metadata["runtime_world"] = world
    api.level_authoring._save(record, document, blobs)
    before = record.source_path.read_bytes()
    with pytest.raises(ValueError):
        api.set_wave_surface(level, key)
    assert record.source_path.read_bytes() == before


def test_dirty_wave_and_damaged_geometry_cannot_replay_cached_preview(sheet, tmp_path):
    api, level, key = sheet
    api.set_wave_surface(level, key, divisions=8)
    record, doc, blobs, world = api.level_authoring._load(level)
    collider = world["entities"][0]["collider"]
    doc.metadata["runtime_world"] = world
    manifest = tmp_path / "out" / "preview.tcruntime"

    def compile_preview():
        player._compile_pie_document_if_changed(record.source_path, manifest, document=doc,
                                                 blobs=blobs, snapshot_key="same")
        return next(row for row in manifest.read_text().splitlines() if row.startswith("COLLIDER\tSurf\t"))

    original = compile_preview()
    assert compile_preview() == original
    collider["terrain_wave"]["period"] = 1.75
    assert compile_preview() != original
    grid = collider["collision_asset"][len("blobs/"):]
    blobs[grid] = blobs[grid][:-1] + bytes([blobs[grid][-1] ^ 1])
    with pytest.raises(ValueError, match="Damaged embedded deformation"):
        compile_preview()


def test_dirty_volume_bindings_track_appearance_and_only_the_bound_data(sheet):
    from tech_connector.game_engine.runtime import scientific_simulation as science, volume_dynamics
    from tech_connector.game_engine.runtime.volume_playback import BLOB, bake

    api, level, _ = sheet
    _, doc, blobs, world = api.level_authoring._load(level)
    spec = science.template(next(iter(volume_dynamics.PRESETS)))
    spec.update(steps=7, sample_every=3)
    spec["volume"]["shape"] = [9, 8, 7]
    world["scientific_volume"], blobs[BLOB] = bake(science.simulate(spec))
    doc.metadata["runtime_world"] = world
    initial = player._pie_effect_bindings(doc, blobs)
    blobs["other"] = b"ignored"
    assert initial == player._pie_effect_bindings(doc, blobs)
    world["scientific_volume"]["visible"] = False
    hidden = player._pie_effect_bindings(doc, blobs)
    assert initial != hidden
    blobs[BLOB] = blobs[BLOB][:-1] + bytes([blobs[BLOB][-1] ^ 1])
    assert hidden != player._pie_effect_bindings(doc, blobs)


def test_water_is_opt_in_and_supports_independent_edits_and_restore(sheet, tmp_path):
    api, level, key = sheet
    old = api.level_actors(level)

    def cook():
        manifest = tmp_path / "run" / "fluid.tcruntime"
        player.compile_tcscene_for_runtime(api.database.asset(level).source_path, manifest)
        return manifest.read_text().splitlines()

    solid = api.set_wave_surface(level, key)
    baseline = cook()
    assert solid["water"] is None and not any(row.startswith("WATER_V1") for row in baseline)
    water = api.set_wave_surface(level, key, water=True)
    assert water["water"] == dict(density=1000., depth=4., drag=1., angular_damping=2.,
                                  flow=[0., 0.], wake_strength=.35)
    assert water["surface"]["sha256"] == solid["surface"]["sha256"]
    settings = dict(density=1030., depth=1.2, drag=.86, angular_damping=.8, flow=[-.55, .4], wake_strength=.29)
    api.set_wave_surface(level, key, water=settings)
    rows = cook()
    n = next(i for i, row in enumerate(rows) if row.startswith("COLLIDER\tSurf\t"))
    tag, name, *numbers = rows[n+1].split("\t")
    assert (tag, name) == ("WATER_V1", "Surf")
    assert list(map(float, numbers)) == [1030., 1.2, .86, .8, -.55, .4, .29]
    assert api.inspect_playable_world(level)["actors"]["Surf"]["collider"]["water"] == settings
    assert api.set_wave_surface(level, key, water=dict(drag=1.5))["water"] == dict(settings, drag=1.5)
    assert api.set_wave_surface(level, key, amplitude=.2)["water"] == dict(settings, drag=1.5)
    assert api.set_wave_surface(level, key, water=False)["water"] is None
    assert cook() == baseline
    api.set_wave_surface(level, key, water={})
    api.set_wave_surface(level, key, enabled=False)
    assert api.level_actors(level) == old


def test_water_rejects_bad_inputs_and_incompatible_shapes(sheet):
    from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch

    api, level, key = sheet
    path = api.database.asset(level).source_path
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Enable the wave surface"):
        api.set_wave_surface(level, key, enabled=False, water=True)
    for bad in (1, "yes", {"depth": 0.}, {"density": 50001.}, {"density": math.nan},
                {"flow": [0.]}, {"flow": [False, 0.]}, {"flow": [1000.1, 1.]}, {"drag": -1.},
                {"wake_strength": 1.01}, {"angular_damping": math.inf}, {"unsupported": 1}):
        with pytest.raises(ValueError):
            api.set_wave_surface(level, key, water=bad)
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match="wave grid"):
        validate_playable_patch({"entities": [{"name": "Wall", "collider": {"shape": "box", "water": {}}}]})
    api.set_wave_surface(level, key, water=True)
    actor = api.level_actors(level)[0]
    supported = dict(name="Harbor", collider=actor["collider"], transform=actor["transform"], render=actor["render"])
    validate_playable_patch(dict(entities=[supported]))
    for override in (dict(navigation_obstacle=True), dict(rigid_body=dict(mass=50.)),
                     dict(transform=dict(rotation=[10., 0., 0.])), dict(transform=dict(scale=[1., 0., 1.])),
                     dict(transform=dict(rotation=[0., 0., 360.])), dict(render=dict(mesh="builtin:sphere"))):
        with pytest.raises(ValueError, match="static horizontal"):
            validate_playable_patch(dict(entities=[dict(supported, **override)]))


def test_water_current_changes_recompile_an_open_level(sheet, tmp_path):
    api, level, key = sheet
    api.set_wave_surface(level, key, water=dict(flow=[.11, 0.]))
    record, doc, blobs, world = api.level_authoring._load(level)
    doc.metadata["runtime_world"] = world
    manifest = tmp_path / "pie" / "preview.tcruntime"

    def current_x():
        player._compile_pie_document_if_changed(record.source_path, manifest, document=doc,
                                                 blobs=blobs, snapshot_key="same")
        row, = (line for line in manifest.read_text().splitlines() if line.startswith("WATER_V1\t"))
        return float(row.split("\t")[6])

    assert current_x() == .11
    world["entities"][0]["collider"]["water"]["flow"][0] = -.43
    assert current_x() == -.43
