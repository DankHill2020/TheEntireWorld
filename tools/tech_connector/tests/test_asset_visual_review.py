"""Offline geometry, provider isolation and evidence tests for the assembly planner."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services.prompt import asset_layout as layout
from tech_connector.services.prompt import asset_visual_review as visual
from tech_connector.services.prompt import prompt_plan_verification_service as verifier


def _finish():
    return dict(srgb="#444444", surface="plastic", texture="smooth", emission="none")


def _part(name, **updates):
    return dict(dict(name=name, on="Body", horizontal="center", vertical="center", pattern="row",
                     count=1, form="rectangle", prominence="primary", finish=_finish()), **updates)


def _design(*features):
    return dict(name="Fixture", edges="rounded", size=[.5, .12, .32], body=_finish(), features=list(features))


def test_array_centers_are_relative_to_the_actual_support():
    plate = _part("Face", horizontal="right")
    vents = _part("Ribs", on="Face", count=6, pattern="column", horizontal="right", form="horizontal_bar")
    params = layout.layout_parameters(_design(vents, plate, _part("Label", horizontal="left")))
    parts = {p["name"]: p for p in params["parts"]}
    assert parts["Face"]["location"][0] > 0 > parts["Label"]["location"][0]
    ribs = parts["Ribs"]
    assert ribs["location"][0] == pytest.approx(parts["Face"]["location"][0])
    assert ribs["step"][2] > ribs["size"][2]
    assert ribs["location"][2] + 2.5*ribs["step"][2] == pytest.approx(parts["Face"]["location"][2])


def test_actual_support_graph_and_cycle_rejection():
    with pytest.raises(ValueError, match="cyclic"):
        layout.layout_parameters(_design(_part("Parent", on="Child"), _part("Child", on="Parent")))


def test_equal_anchors_split_and_explicit_direction_wins():
    top = _part("Top")
    bottom = _part("Pins", count=3, form="disk", pattern="column", fixed_axis=True)
    _, a, b = layout.layout_parameters(_design(top, bottom))["parts"]
    assert a["location"][2] > b["location"][2] + 2*b["step"][2]
    assert b["step"][2] > 0 and not b["step"][0]


def test_surface_descriptions_are_bound_only_to_their_sources():
    from PIL import ImageColor
    ImageColor.getrgb("seagreen")
    finish = layout._specified_finish(_finish(), "sea green lacquered plate")
    assert finish["srgb"].lower() == "#2e8b57" and finish["surface"] == "paint"
    assert layout._specified_finish(_finish(), "copper inlay")["surface"] == "metal"
    assert layout._specified_finish(_finish(), "without a glowing finish") == _finish()
    assert layout._specified_finish(_finish(), "matte #083F32 coating")["srgb"] == "#083f32"


def test_review_reuses_original_source_context_and_only_real_supports():
    seen = []
    sources = [{"source": "Brief", "text": "Keep the backing rectangular."}]
    def ask(stage, instruction, context, schema):
        seen.append(stage)
        if stage == "structure":
            assert context["context"] == sources
            return dict(supported=True, name="Fixture", body=_finish(), width_mm=120, depth_mm=18,
                        height_mm=60, edges="soft", item1=_part("Flange", role="separate_part"))
        assert schema["properties"]["group1"]["properties"]["on"]["enum"] == ["Body", "Flange"]
        return {"group1": _part("FakeName", on="Flange", form="disk", arrangement="column")}
    design = layout.design_components("Build a plate with a copper flange with three steel pins in a row.",
                                      ask, sources)
    assert seen == ["structure", "placement"]
    assert design["features"][-1]["pattern"] == "row"
    assert design["features"][-1]["count"] == 3
    assert design["features"][-1]["name"] != "FakeName"


def test_no_automatic_switch_to_cloud(monkeypatch, tmp_path):
    from tech_connector.services import llm_router_service
    monkeypatch.setattr(llm_router_service, "current_model_provider_route", lambda: SimpleNamespace(cloud_active=True))
    result = visual.plan_with_previews(None, "test", tmp_path, 400, None)
    assert not result["ok"] and result["status"] == "local_model_required"
    assert not list(tmp_path.iterdir())


def test_color_feedback_only_changes_measured_emission():
    params = dict(materials=[dict(name="Source", color=[0, .9, .5], emission=4),
                             dict(name="Unlit", color=[.4, .4, .4]),
                             dict(name="Other", color=[0, 0, .6], emission=2)])
    part = dict(material="Source", visible_pixels=130, mean_rgb=[.89, .95, .89],
                bright_fraction=0, near_white_fraction=0)
    report = dict(parts=[part])
    revised = visual._correct_exposure(params, report)
    assert revised["materials"][0]["emission"] < params["materials"][0]["emission"] == 4
    assert revised["materials"][1:] == params["materials"][1:]
    assert visual._exposure_error(params, report) > 0
    part["mean_rgb"] = [.18, .95, .62]
    assert visual._correct_exposure(params, report) == params


def test_readability_preserves_deliberately_small_details():
    row = _part("Pins", form="disk", count=3)
    design = _design(row)
    report = dict(parts=[dict(part="Body", bounds_px=[0, 0, 300, 200]),
                         dict(part="Pins", bounds_px=[0, 0, 8, 8])])
    assert visual._small_repeat_groups(design, report)["Pins"] > 0
    row["source"] = "three tiny pins"
    assert visual._small_repeat_groups(design, report) == {}


def test_preview_rejects_missing_or_hidden_objects():
    params = dict(name="Assembly", parts=[dict(name="Mark", count=2)])
    member = dict(part="Mark", name="Mark.001", visible_pixels=16)
    report = dict(ok=True, name=params["name"], parts=[member])
    with pytest.raises(ValueError, match="do not match"):
        visual._require_visible(report, params)
    report["parts"].append(dict(member, name="Mark.002", visible_pixels=0))
    with pytest.raises(ValueError, match="cannot see"):
        visual._require_visible(report, params)


def test_changed_scene_invalidates_draft():
    state = dict(port=90, pid=7, session_id="session", scene="A", ok=True)
    review = visual.AssetReview("", None, SimpleNamespace(session_at=lambda p: dict(state, scene="B")), state)
    with pytest.raises(ValueError, match="session or scene"):
        review.check_session()


def test_unsupported_positive_returns_to_the_reviewer():
    clauses = {"first": "Create an editable object in a collection.", "next": "Inspect the result."}
    call = dict(call_id="planned_1", action_type="execute_dcc",
                arguments=dict(operation="scene.add", params=dict(name="Spindle")))
    raw = json.dumps({"clause_coverage": {
        "first": dict(status="covered", call_ids=["planned_1"], evidence=clauses["first"]),
        "next": dict(status="covered", call_ids=["planned_1"], evidence="Uses scene.add name=Spindle")}})
    response = verifier._require_concrete_citations(raw, clauses, dict(function_calls=[call]))
    assert response.invalid_findings == ("first",)
    assert set(json.loads(response)["clause_coverage"]) == {"next"}
    assert verifier._require_concrete_citations("{}", clauses, dict(function_calls=[call])) == "{}"


@pytest.mark.parametrize("shape", ["turned", "fluted", "collar", "surround", "graduations", "louvers"])
def test_mechanical_profiles_are_closed_and_measurable(shape):
    from collections import Counter
    from blender_tools.asset_assembly import _unit_mesh, _read_geometry
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments

    coords, faces = _unit_mesh(shape)
    assert all((min(axis), max(axis)) == pytest.approx((-.5, .5)) for axis in zip(*coords))
    edges = Counter((a, b) for f in faces for a, b in zip(f, f[1:] + f[:1]))
    assert all(a != b and n == edges[b, a] == 1 for (a, b), n in edges.items())
    mesh = SimpleNamespace(name="Fixture", polygons=[SimpleNamespace(vertices=f) for f in faces],
                           vertices=[SimpleNamespace(co=p) for p in coords])
    assert _read_geometry(mesh) == (shape, [1., 1., 1.])
    mesh.vertices[2].co = (.2, .2, .2)
    with pytest.raises(ValueError, match="measured shape"):
        _read_geometry(mesh)
    params = layout.layout_parameters(_design(_part("Stud")))
    part = params["parts"][-1]
    part.update(shape=shape)
    part.pop("bevel")
    assert not validate_dcc_operation_arguments("blender", "modeling.build_asset", params)
    part["bevel"] = .0005
    assert validate_dcc_operation_arguments("blender", "modeling.build_asset", params)


def test_visibility_requires_each_named_member_once_per_camera():
    params = dict(name="Device", parts=[dict(name="Fasteners", count=2)])
    first = dict(part="Fasteners", name="Fasteners.001", visible_pixels=18)
    second = dict(part="Fasteners", name="Fasteners.002", visible_pixels=0)
    front = dict(parts=[first, second])
    rear = dict(parts=[dict(first, visible_pixels=0), dict(second, visible_pixels=12)])
    report = dict(ok=True, name="Device", views=[front, front, rear])
    visual._require_visible(report, params)
    rear["parts"][1].update(visible_pixels=0)
    with pytest.raises(ValueError, match="Fasteners.002"):
        visual._require_visible(report, params)
    rear["parts"][1] = first
    with pytest.raises(ValueError, match="do not match"):
        visual._require_visible(report, params)


def test_oblique_clipping_and_occluded_light_are_distinct():
    params = dict(materials=[dict(name="Glow", emission=2., color=[1, 1, 1])])
    row = dict(material="Glow", visible_pixels=500, mean_rgb=[.64]*3, bright_fraction=0, near_white_fraction=0)
    hidden = dict(row, visible_pixels=0, mean_rgb=None, bright_fraction=None, near_white_fraction=None)
    report = dict(views=[dict(parts=[row]), dict(parts=[hidden])])
    assert visual._correct_exposure(params, report) == params
    report["views"].append(dict(parts=[dict(row, bright_fraction=.93)]))
    assert visual._correct_exposure(params, report)["materials"][0]["emission"] < 2.


def test_classification_adds_physical_finishes_without_changing_request_count():
    dial = _part("Actuators", count=3, form="disk", prominence="small", vertical="bottom")
    display = _part("Indicator", vertical="top", finish=dict(_finish(), emission="lit"))
    design = _design(dial, display)

    def detail(stage, instruction, source, schema):
        assert stage == "detailing"
        assert "scale" not in schema["properties"]["surface_Actuators"]["enum"]
        return dict(enclosure="ventilated",
                    surface_Actuators="rotary", surface_Indicator="scale")
    layout.choose_detailing("A test fixture", design, detail)
    parts = {p["name"]:p for p in layout.layout_parameters(design)["parts"]}
    assert parts["Actuators"]["count"] == parts["Socket"]["count"] == 3
    assert parts["Actuators"]["shape"] == "fluted"
    assert parts["Actuators"]["step"] == parts["Socket"]["step"]
    assert parts["Cover"]["location"][1] > 0 > parts["Bezel"]["location"][1]
    assert parts["Etching"]["shape"] == "graduations"
    assert parts["Airflow"]["shape"] == "louvers"
    layout.choose_detailing("Use simple geometry only", design, lambda *a: pytest.fail("asked for detailing"))
    assert len(layout.layout_parameters(design)["parts"]) == 3


def test_review_compaction_preserves_every_disputed_comparison():
    import copy
    records = [dict(id=str(i), length=i) for i in range(6)]
    comparisons = [dict(path=f"result.items.{i}.{k}",
                        **({"equals":v} if k=="id" else {"approx":v, "tolerance":1e-5}))
                   for i, record in enumerate(records) for k, v in record.items()]
    calls = [dict(action_type="execute_dcc", call_id="one", arguments=dict(params=dict(items=records))),
             dict(action_type="query_dcc", expected_outcomes=comparisons)]
    draft = copy.deepcopy(calls)
    verifier._describe_record_checks(draft)
    assert len(calls[1]["expected_outcomes"]) == 12
    assert draft[1]["checked_records"]["result.items"]["checks"] == 12
    comparisons[-1]["approx"] = -1
    disputed = copy.deepcopy(calls)
    verifier._describe_record_checks(disputed)
    assert disputed == calls


def test_oblique_coverage_detects_occlusion_despite_clear_front():
    def view(name, visibility):
        return dict(camera={"view": name}, parts=[
            dict(name="Inlay", part="Inlay", visibility=visibility, visible_pixels=round(visibility*1000))])
    base = dict(views=[view("front", 1.), view("side", .5)])
    after = dict(views=[view("front", 1.), view("side", .12)])
    assert visual._retained_visibility(base, after)["Inlay"] == pytest.approx(.24)
    after["views"].reverse()
    with pytest.raises(ValueError, match="different camera"):
        visual._retained_visibility(base, after)


def test_review_surface_facts_follow_actual_assignments_only():
    params = dict(parts=[dict(name="Strip", location=[-.3, 0, .08], material="B")],
                  materials=[dict(name="A", color=[0,0,1]), dict(name="B", color=[1,0,0], bump=.07)])
    facts = verifier._assembly_surface_facts(params)
    assert facts == [{"part":"Strip", "first_X_right":-.3, "first_Z_up":.08,
                      "Principled_material":"B", "sRGB":"#ff0000", "bump":.07}]
    params["parts"][0]["material"] = "unknown"
    assert verifier._assembly_surface_facts(params) == []


def test_member_direction_and_repeat_direction_are_independent():
    for phrase, tail, form, shape, pattern in [
        ("five horizontal strips", "", "rectangle", "horizontal_bar", "column"),
        ("four vertical struts", "", "rectangle", "vertical_bar", "row"),
        ("four vertical struts", " in a column", "rectangle", "vertical_bar", "column"),
        ("four vertically spaced disks", "", "disk", "disk", "column"),
        ("three horizontal disks", "", "disk", "disk", "row"),
    ]:
        row = _part("Members", count=4, form=form)
        layout._orient_group(row, phrase, tail)
        assert (row["form"], row["pattern"], row["fixed_axis"]) == (shape, pattern, True)
        part = layout.layout_parameters(_design(row))["parts"][1]
        assert part["step"][0 if pattern == "row" else 2] != 0
        if shape.endswith("_bar"):
            assert (part["size"][0] > part["size"][2]) == (shape == "horizontal_bar")


def test_explicit_cloud_design_permission_does_not_authorize_images(monkeypatch, tmp_path):
    from tech_connector.services import llm_router_service
    route = SimpleNamespace(cloud_active=True, provider="openai", model="chosen")
    monkeypatch.setattr(llm_router_service, "current_model_provider_route", lambda: route)
    api = SimpleNamespace(plan_development=lambda *a, **kw: {"ok": False, "status": "reached_planner"})
    args = dict(host="tech_connector", figure_only=True)
    assert visual.plan_with_previews(api, "text", None, None, None, **args)["status"] == "local_model_required"
    args["allow_cloud_design"] = True
    assert visual.plan_with_previews(api, "text", None, None, None, **args)["status"] == "reached_planner"
    assert visual.plan_with_previews(api, "text", tmp_path, None, None, **args)["status"] == "local_model_required"
    assert list(tmp_path.iterdir()) == []
