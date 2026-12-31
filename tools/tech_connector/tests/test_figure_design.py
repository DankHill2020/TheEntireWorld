"""Offline contracts for the portable figure compiler, art controls and host registration."""
from copy import deepcopy
import math

from jsonschema import Draft202012Validator
import pytest

from blender_tools.asset_assembly import _unit_mesh
from blender_tools.figure_profiles import FIGURE_SHAPES
from tech_connector.game_engine.integration.dcc_operation_service import (
    figure_schema,
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from tech_connector.services.prompt.figure_design import (
    design_figure,
    figure_parameters,
    restyle,
    style_options,
)


KINDS = ("character", "creature")
HOSTS = (
    ("3dsmax", "modeling.build_figure", "modeling.inspect_figure"),
    ("maya", "modeling.build_figure", "modeling.inspect_figure"),
    ("blender", "modeling.build_asset", "modeling.inspect_asset"),
    ("tech_connector", "editor.build_figure", "editor.inspect_figure"),
)


def _design(kind):
    form = dict(build="regular", pose="stride", tail="plume", horns=True, wings=True,
                ears="pointed", scarf=True)
    if kind == "character":
        form.update(outfit="armor", hair="bob")
    else:
        form.update(snout="long", markings="stripes", crest=True)
    return dict(name="Nomad", kind=kind, form=form, style={})


def _named(rows):
    by_name = {row["name"]: row for row in rows}
    assert len(by_name) == len(rows)
    return by_name


def _lowest_vertex(part):
    """Apply local scale, pitch and yaw directly to each vertex. Roll about Z leaves height alone."""
    rx, ry, _ = map(math.radians, part.get("rotation", [0, 0, 0]))
    sx, sy, sz = part["size"]
    heights = []
    for x, y, z in _unit_mesh(part["shape"])[0]:
        pitched = y * sy * math.sin(rx) + z * sz * math.cos(rx)
        heights.append(pitched * math.cos(ry) - x * sx * math.sin(ry))
    return min(heights) + part["location"][2]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("pose", ["relaxed", "spread", "stride"])
def test_compiled_figure_has_all_features_and_grounded_feet(kind, pose):
    design = _design(kind)
    design["form"]["pose"] = pose
    params = figure_parameters(design)
    parts = _named(params["parts"])
    assert {"Head", "Body", "Eye_L", "Eye_R", "Ear_L", "Ear_R", "Horn_L", "Horn_R",
            "Scarf", "Tail"} <= parts.keys()
    assert any(name.startswith("Wing_") for name in parts)
    assert {part["material"] for part in parts.values()} == _named(params["materials"]).keys()
    feet = {name for name in parts if name.startswith(("Paw_", "Boot_"))}
    assert len(feet) == (2 if kind == "character" else 4)
    for name, part in parts.items():
        bottom = _lowest_vertex(part)
        assert bottom >= -1e-5, name
        if name in feet:
            assert bottom == pytest.approx(0, abs=1e-5), name


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("preset,roughness,relief", [
    ("vinyl", .265, 0), ("clay", .64, .075), ("plush", .84, .28), ("low_poly", .52, 0),
])
def test_change_finish_keeps_landmarks_and_distinct_surface_types(kind, preset, roughness, relief):
    original = _design(kind)
    before = _named(figure_parameters(original)["parts"])
    result = figure_parameters(restyle(original, preset))
    after = _named(result["parts"])
    assert before.keys() == after.keys()
    for name, part in before.items():
        expected = dict(part)
        if preset == "low_poly" and part["shape"] in FIGURE_SHAPES:
            expected["shape"] = "facet_" + part["shape"]
        assert after[name] == expected
    surfaces = _named(result["materials"])
    assert surfaces["Body"]["roughness"] == roughness
    assert surfaces["Body"].get("bump", 0) == relief
    for name in ("Eye", "Iris", "Shine"):
        assert surfaces[name]["roughness"] == .20
        assert not surfaces[name].get("bump")
    assert surfaces["Metal"]["metallic"] == .82


@pytest.mark.parametrize("kind", KINDS)
def test_restyle_reuses_design_without_overwriting_previous_edits(kind):
    source = restyle(_design(kind), {"palette": "berry", "colors": {"Body": "#808000"}})
    snapshot = deepcopy(source)
    updated = restyle(source, {"head_scale": 1.1, "eye_scale": 1.2, "colors": {"Accent": "#00ff00"}})
    assert updated["style"]["palette"] == "berry"
    assert updated["form"] == source["form"]
    params = figure_parameters(updated)
    surfaces = _named(params["materials"])
    assert surfaces["Body"]["color"] == pytest.approx([.215861, .215861, 0], abs=1e-6)
    assert surfaces["Accent"]["color"] == [0, 1, 0]
    before = _named(figure_parameters(source)["parts"])
    after = _named(params["parts"])
    for part in ("Head", "Eye_L", "Eye_R"):
        assert after[part]["size"][0] > before[part]["size"][0]
    assert after["Body"] == before["Body"]
    updated["form"]["ears"] = "none"
    assert source == snapshot


@pytest.mark.parametrize("overrides", [
    {"eye_scale": float("nan")}, {"head_scale": 1.3}, {"eye_scale": True},
    {"palette": "unknown"}, {"colors": {"Skin": "#123456"}}, {"colors": {"Body": "#fff"}},
    {"bevel": True}, "invented",
])
def test_invalid_style_rejected_before_host_call(overrides):
    with pytest.raises(ValueError):
        restyle(_design("creature"), overrides)


@pytest.mark.parametrize("kind", KINDS)
def test_disabled_features_are_absent_and_missing_or_mixed_anatomy_is_invalid(kind):
    design = _design(kind)
    form = design["form"]
    form.update(ears="none", horns=False, wings=False, scarf=False, tail="none")
    params = figure_parameters(design)
    excluded = ("Ear_", "Horn_", "Wing_", "Scarf", "Tail")
    assert not any(row["name"].startswith(excluded) for row in params["parts"])
    other_kind = "character" if kind == "creature" else "creature"
    with pytest.raises(ValueError):
        figure_parameters(dict(design, kind=other_kind))
    del form["pose"]
    with pytest.raises(ValueError):
        figure_parameters(design)


def test_option_schema_is_safe_to_customize_per_request():
    choices = style_options()
    choices["preset"]["enum"].clear()
    assert {"vinyl", "clay", "plush", "low_poly"} <= set(style_options()["preset"]["enum"])


@pytest.mark.parametrize("kind", KINDS)
def test_explicit_color_and_style_precedence_with_offline_choices(kind):
    design = _design(kind)
    context = {"units": "m"}
    stages = []

    def choose(stage, instructions, source, schema):
        stages.append(stage)
        assert source["context"] == context
        if stage == "anatomy":
            assert schema["properties"]["name"] == figure_schema()["properties"]["name"]
            reply = {"name": design["name"], "anatomy": design["form"]}
        else:
            assert source["anatomy"] == design["form"]
            assert schema["properties"]["preset"]["enum"] == ["low_poly"]
            choices = schema["properties"]["colors"]["properties"]
            selections = {channel: "default" for channel in choices}
            # Deliberately swap the intended assignments. Explicit wording must prevail.
            selections.update(Body="gold", Hair="teal")
            reply = dict(preset="low_poly", palette="berry", head="regular", eyes="small",
                         colors=selections)
        Draft202012Validator(schema).validate(reply)
        return reply

    request = f"Make a low-poly {kind} with teal skin and a gold scarf."
    result = design_figure(kind, request, choose, context,
                           {"palette": "meadow", "colors": {"Accent": "#ff0088"}})
    assert stages == ["anatomy", "art_direction"]
    assert result["style"]["colors"] == {"Body": "#008080", "Accent": "#ff0088"}
    assert result["style"]["palette"] == "meadow"
    assert result["style"]["eye_scale"] < 1


def test_portable_schema_rejects_host_only_settings_and_bad_names():
    schema = figure_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    params = figure_parameters(_design("character"))
    assert validator.is_valid(params)
    assert not validator.is_valid(dict(params, name="Bad-Root"))
    with pytest.raises(ValueError):
        restyle(dict(_design("character"), name="Bad-Root"), "plush")
    for edit in ({"shape": "unavailable_mesh"}, {"bevel": .01}):
        bad = deepcopy(params)
        bad["parts"][0].update(edit)
        assert not validator.is_valid(bad)


@pytest.mark.parametrize("host,write_key,read_key", HOSTS)
def test_registry_exposes_independent_reader_and_validates_real_payloads(host, write_key, read_key):
    writer = registered_dcc_operation(host, write_key)
    reader = registered_dcc_operation(host, read_key)
    assert writer and writer.key == write_key and writer.mutates_project
    assert reader and reader.key == read_key and not reader.mutates_project
    assert reader.context_read_safe
    assert writer.function != reader.function
    assert writer.inspection["operation"] == read_key
    if host != "blender":  # Blender's general assembly writer also accepts non-figure assets.
        assert writer.input_schema == figure_schema()
    for kind, preset in zip(KINDS, ("clay", "low_poly")):
        params = figure_parameters(restyle(_design(kind), preset))
        Draft202012Validator(figure_schema()).validate(params)
        assert not validate_dcc_operation_arguments(host, write_key, params)
        assert not validate_dcc_operation_arguments(host, read_key, {"name": params["name"]})
        for bad_edit in ({"shape": "unavailable_shape"}, {"material": "missing_material"}):
            bad = deepcopy(params)
            bad["parts"][0].update(bad_edit)
            assert validate_dcc_operation_arguments(host, write_key, bad)


@pytest.mark.parametrize("host, writer, reader", HOSTS)
def test_proposal_stays_bound_to_host_and_checks_the_same_copy(monkeypatch, host, writer, reader):
    from types import SimpleNamespace
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services import llm_router_service
    from tech_connector.services.prompt import asset_visual_review as review
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    port = None if host == "tech_connector" else 42001
    design = _design("creature")
    original = deepcopy(design)
    target = design["name"]
    monkeypatch.setattr(llm_router_service, "current_model_provider_route",
                        lambda: SimpleNamespace(cloud_active=False, provider="ollama"))
    monkeypatch.setattr(planner, "_planning_model", lambda _: "offline")

    def proposal(prompt, **kwargs):
        assert kwargs["host"] == host and kwargs["session_port"] == port
        from tech_connector.services.prompt.dcc_planning_schema import _required_named_creations
        brief = "Create an editable character named " + design["name"]
        resolution = review.figure_resolution(host, brief)
        assert {op["key"] for op in resolution["stages"][0]["typed_candidates"]} == {writer, reader}
        required = _required_named_creations([{"kind":"dcc_api_resolution", "value":resolution}])
        assert all(item["operation"] == writer for item in required)
        packet = {"settings": {}, "_bound_dcc_ports": {host: port}}
        row = review.active_preview(packet, host)["function_calls"][0]
        assert row["arguments"] == dict(host=host, operation=writer,
                                        params=figure_parameters(restyle(design, "low_poly")))
        return {"ok": True, "graph": {"actions": [
            {"type": "execute_dcc", "args": row["arguments"]},
            {"type": "query_dcc", "args": dict(host=host, operation=reader, params={"name": target}),
             "expected_outcomes": [{"path": "result.name", "equals": design["name"]}]},
        ]}}

    api = SimpleNamespace(_require_unlocked=lambda: None, plan_development=proposal)
    def run():
        return TechConnectorHeadlessAPI.plan_figure.__wrapped__(
            api, "Make a faceted copy", host=host, session_port=port, figure_design=design, style="low_poly")
    result = run()
    assert result["ok"] and not result["visual_review"]["rendered"]
    assert result["visual_review"]["design"]["style"]["preset"] == "low_poly"
    assert review.active_preview({}, host) is None and design == original
    target = "Different"
    assert not run()["ok"]


@pytest.mark.parametrize("host, writer, reader", HOSTS)
def test_structural_numbers_use_members_and_mixed_units_still_need_math(host, writer, reader):
    from tech_connector.services.prompt.quantity_review_service import collection_review
    parts = [dict(name="Head_L", size=[1, 2, 3]), dict(name="Head_R", size=[1, 2, 3])]
    compact = {"function_calls": [{"action_type": "execute_dcc", "call_id":"a", "arguments":
               dict(operation=writer, host=host, params={"parts": parts})}]}
    groups = collection_review({"c1":"Sculpt a three-headed figure."}, compact)
    assert groups[0]["phrase"] == "three-headed"
    assert groups[0]["requested"] == 3 and sum(groups[0]["member_counts"].values()) == 2
    assert not collection_review({"c1":"Sculpt a two-headed figure with two meters of clearance."}, compact)
    assert not collection_review({"c1":"Sculpt a two-legged figure."}, compact)


def test_preview_and_session_guards_are_independent(tmp_path):
    from types import SimpleNamespace
    from tech_connector.api import TechConnectorHeadlessAPI
    api = SimpleNamespace(_require_unlocked=lambda: None)
    plan = TechConnectorHeadlessAPI.plan_figure.__wrapped__
    assert plan(api, "Model", host="garden", preview_directory=str(tmp_path))["status"] == "approval_required"
    with pytest.raises(ValueError):
        plan(api, "Model", host="max")
    with pytest.raises(ValueError):
        plan(api, "Model", host="maya", session_port=123, preview_directory=str(tmp_path), approve_previews=True)
    with pytest.raises(ValueError):
        plan(api, "Model", host="garden", session_port=400)
    assert not list(tmp_path.iterdir())
