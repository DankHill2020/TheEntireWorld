from __future__ import annotations

import copy
import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.bridges.unreal import unreal_development_context as collector
from tech_connector.services.unreal import unreal_development_context_service as context_service


def test_target_resolution_is_host_specific_and_explicit_names_win():
    target = context_service.blueprint_context_target
    assert target("In BP_Runner improve sprint", {"host": "unreal"}) == "BP_Runner"
    assert target("Explain our character abilities", {"host": "unreal"}) == ""
    assert target("Edit /Game/Characters/BP_Runner", {"host": "unreal"}) == "/Game/Characters/BP_Runner"
    assert target("Create blue material", {"host": "unreal"}) is None
    assert target("Edit BP_Runner", {"host": "blender"}) is None


@pytest.mark.parametrize("instruction,path", [
    ("Create an Unreal actor Blueprint at /Game/Logic/Sensor with a Boolean function", "/Game/Logic/Sensor"),
    ("Build a new character Blueprint in `/Game/Units/Patrol`.", "/Game/Units/Patrol"),
    ('Make a Blueprint named "/Game/Inputs/BP_Switch".', "/Game/Inputs/BP_Switch"),
])
def test_explicit_blueprint_destinations_do_not_fall_back_to_selection(instruction, path):
    intent = {"host": "unreal"}
    assert context_service.blueprint_context_bindings(instruction, intent) == ((path,), {path})
    assert context_service.blueprint_context_target(instruction, intent) == path
    assert context_service.blueprint_context_targets(instruction, {"host": "maya"}) == ()


@pytest.mark.parametrize("prompt", [
    "Do not create an actor Blueprint at /Game/Logic/Sensor.",
    'Explain the text "Create an actor Blueprint at /Game/Logic/Sensor".',
    "Inspect the Blueprint at /Game/Logic/Sensor and create a material at /Game/Art/Gold.",
    "Add the actor Blueprint at /Game/Logic/Sensor to the test level.",
])
def test_read_targets_must_exist_even_when_creation_is_mentioned(prompt):
    assert context_service.blueprint_context_bindings(prompt, {"host": "unreal"}) == (
        ("/Game/Logic/Sensor",), set())


def test_planner_only_accepts_missing_packages_for_the_new_blueprints(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    reads = []

    def inspect(*, target, session_port, allow_missing=False, **options):
        reads.append((target, session_port, allow_missing))
        return {"ok": True, "session_port": session_port, "target_asset": target, "assets": [],
                "fingerprints": {target: "absent" if allow_missing else "live"}}

    monkeypatch.setattr(context_service, "read_blueprint_development_context", inspect)
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    monkeypatch.setattr(planner, "_action_catalog", lambda: [])
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda packet: {
        "interpreted_request": "Review the packages", "primary_route": "chat", "steps": [{"action": "report"}]})
    prompt = ("Create an Unreal actor Blueprint at /Game/Tests/Lift using /Game/Existing/BP_Controller "
              "and the Blueprint at /Game/Existing/Lift. Also build a character Blueprint at /Game/Tests/BP_Pilot.")
    plan, _ = planner.plan_prompt_with_context(prompt, {"host": "unreal"}, {}, {}, [], {}, facts={
        "settings": {"continuous_project_context_enabled": False}, "application_selection": {"port": 12347}})
    assert reads == [("/Game/Tests/Lift", 12347, True), ("/Game/Existing/BP_Controller", 12347, False),
                     ("/Game/Existing/Lift", 12347, False), ("/Game/Tests/BP_Pilot", 12347, True)]
    assert plan["unreal_context_snapshot"]["fingerprints"] == {
        target: "absent" if optional else "live" for target, _, optional in reads
    }


def test_mixed_prompt_keeps_named_character_primary_and_animation_copy_separate():
    targets = context_service.blueprint_context_targets(
        "Use LesterPhoenix's character Blueprint and its linked Animation Blueprint, "
        "then add a variable named PreviewRewind to /Game/Tests/ABP_TestCopy only. Check ABP_TestCopy afterward.",
        {"host":"unreal"},
    )
    assert targets == ("LesterPhoenix", "/Game/Tests/ABP_TestCopy")


def test_split_native_inspection_implementations_remain_visible_to_api_discovery():
    from tech_connector.services.unreal.plugin_source_service import read_plugin_implementation
    source = read_plugin_implementation()
    assert source.count("UAIStudioBridgeLibrary::DescribeBlueprintNodeAction(") == 1
    assert source.count("UAIStudioBridgeLibrary::EvaluateBlueprintBooleanGate(") == 1


def _detail(path, *, parent="/Script/Engine.Actor", refs=(), count=2):
    return {"asset_path": path, "parent_class": parent, "fingerprint": "revision:" + path,
            "variables": [{"name": "Energy", "default": 100}], "errors": [],
            "components": [{"name": "Ability", "class": ref + ".Class_C"} for ref in refs],
            "graphs": [{"name": "Activate", "nodes": [{"name": "Node" + str(i), "title": "Set Energy",
                         "pins": [{"name": "Value", "value": "100", "links": []}]} for i in range(count)], "errors": []}]}


@pytest.mark.parametrize("page_size, focus_index", [(2, 0), (1, 0), (1, 1)])
def test_unreal_monitor_joins_registry_and_focused_evidence_across_pages(monkeypatch, page_size, focus_index):
    from tech_connector.bridges.unreal import unreal_semantic_index_collector as semantic
    from tech_connector.services.continuous_project_context_service import ProjectContextMonitor

    packages = ["/Game/Devices/Beacon", "/Game/Devices/Relay"]
    target = packages[focus_index]
    rows = [{"package_name": path, "asset_name": path.rsplit("/", 1)[-1], "class_name": "Blueprint",
             "tags": {"Category": "Device"}, "dependencies": ["/Game/Materials/Glow"]} for path in packages]
    detail = dict(_detail(target, parent="/Game/Types/Device.Device_C"), kind="blueprint")

    def collect(*, cursor, batch_size, detail_paths, include_dependencies):
        assert detail_paths == [target] and include_dependencies
        end = cursor + batch_size
        return {"ok": True, "cursor": cursor, "next_cursor": end, "complete": end == len(rows),
                "total_assets": len(rows), "catalog_revision": "catalog", "project_dir": "demo",
                "assets": rows[cursor:end], "details": [detail]}

    def read(host, port, *, cursor, focus):
        return semantic.collect_project_context_batch(cursor, page_size, focus)

    monkeypatch.setattr(semantic, "collect_semantic_project_batch", collect)
    monitor = ProjectContextMonitor(reader=read, persist=False)
    monitor.watch("unreal", 12347, focus=[target], background=False)
    if page_size == 1:
        assert monitor.refresh("unreal", 12347)["sessions"][0]["cursor"] == 1
        assert not monitor.context("unreal", 12347, target)
    assert monitor.refresh("unreal", 12347)["sessions"][0]["status"] == "ready"
    snapshot = monitor.context("unreal", 12347, target)
    assert snapshot["total_assets"] == len(snapshot["assets"]) == 2 and not snapshot["authorizes_edits"]
    record = snapshot["assets"][0]
    assert record["context_key"] == target and record["kind"] == "Blueprint"
    assert record["registry_tags"] == {"Category": "Device"}
    assert record["properties"]["graphs"][0]["name"] == "Activate"
    assert {(edge["context_target"], edge["relation"]) for edge in record["dependencies"]} == {
        ("/Game/Materials/Glow", "asset_dependency"), ("/Game/Types/Device", "parent_class")}


@pytest.mark.parametrize("host, conflict", [("unreal", "registry"), ("unreal", "detail"), ("blender", "mixed")])
def test_project_monitor_still_rejects_conflicting_fingerprints(host, conflict):
    from tech_connector.services.continuous_project_context_service import ProjectContextMonitor

    def read(host, port, *, cursor, focus):
        key = "A" if not cursor or conflict == "registry" else "B"
        revision = "changed" if cursor and conflict == "detail" else "detail"
        return {"ok": True, "host": host, "identity": {"pid": 10}, "cursor": cursor,
                "next_cursor": cursor + 1, "complete": cursor == 1 or conflict == "mixed",
                "records": [{"key": key, "fingerprint": "inventory" + str(cursor)}],
                "focused_records": [{"key": "A", "fingerprint": revision}]}

    monitor = ProjectContextMonitor(reader=read, persist=False)
    monitor.watch(host, 12347, focus=["A"], background=False)
    if conflict != "mixed":
        assert monitor.refresh(host, 12347)["sessions"][0]["cursor"] == 1
    failure = monitor.refresh(host, 12347)["sessions"][0]
    assert failure["status"] == "stale" and failure["cursor"] == 0
    assert not monitor.context(host, 12347, "A")


def _host(monkeypatch, details):
    registry = SimpleNamespace(get_dependencies=lambda *args: [], get_asset_by_object_path=lambda path: SimpleNamespace(
        asset_class_path=SimpleNamespace(asset_name="Blueprint" if path.split(".")[0] in details else "StaticMesh")))
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry), AssetRegistryDependencyOptions=lambda: None))
    monkeypatch.setattr(collector, "_resolve_blueprint_path", lambda u, path, **kw: path or "/Game/Hero")
    monkeypatch.setattr(collector, "load_asset", lambda u, path: SimpleNamespace(
        get_class=lambda: SimpleNamespace(get_name=lambda: "Blueprint")) if path in details else None)
    monkeypatch.setattr(collector, "_blueprint_details", lambda u, path, asset: copy.deepcopy(details[path]))


def test_context_follows_arbitrarily_named_components_and_parent_without_catalog_scan(monkeypatch):
    details = {"/Game/Hero": _detail("/Game/Hero", parent="/Game/Base.Base_C", refs=["/Game/Skills/OddlyNamed"]),
               "/Game/Base": _detail("/Game/Base"), "/Game/Skills/OddlyNamed": _detail("/Game/Skills/OddlyNamed")}
    _host(monkeypatch, details)
    result = collector.collect_blueprint_development_context("/Game/Hero", graph_names=["Activate"])
    assert result["ok"]
    assert set(result["fingerprints"]) == set(details)
    assert any(row["to"] == "/Game/Skills/OddlyNamed" and row["via"] == "component:Ability" for row in result["relationships"])
    assert result["focused_graphs"][0]["nodes"][0]["pins"][0]["value"] == "100"
    assert collector._package_paths("/CustomGameplay/Abilities/Sprint.Sprint_C") == ["/CustomGameplay/Abilities/Sprint"]
    assert collector._package_paths("/Script/Engine.ActorComponent") == []


def test_animation_context_uses_authored_component_defaults_instead_of_name_similarity(monkeypatch):
    hero = _detail("/Game/Hero", parent="/Game/Base.Base_C", refs=["/Game/ABP_LooksRelated"])
    hero["animation_bindings"] = [{"component":"Body", "anim_class":"/Game/UnrelatedName.UnrelatedName_C",
        "post_process_anim_blueprint":"/Game/MeshPass.MeshPass_C", "source":"blueprint_component_template"}]
    details = {"/Game/Hero":hero, **{name:_detail(name) for name in
        ("/Game/Base", "/Game/ABP_LooksRelated", "/Game/UnrelatedName", "/Game/MeshPass")}}
    _host(monkeypatch, details)
    result = collector.collect_blueprint_development_context("/Game/Hero", query="Read the actual animation blueprint for the body", max_assets=3)
    assert list(result["fingerprints"]) == ["/Game/Hero", "/Game/UnrelatedName", "/Game/MeshPass"]
    assert {row["via"] for row in result["relationships"]} == {"animation_class:Body", "mesh_post_process:Body"}
    assert result["animation_bindings"][0]["owner"] == "/Game/Hero"


def test_snapshot_rejects_conflicting_revisions_in_the_same_session():
    rows = [{"kind":"unreal_blueprint_context", "value":{"ok":True, "session_port":12347,
        "fingerprints":{"/Game/Hero":"initial", "/Game/CombatAnim":value}}} for value in ("v1", "v2")]
    snapshot = context_service.blueprint_context_snapshot(rows)
    assert snapshot["invalid"] is True
    assert "/Game/CombatAnim" in snapshot["error"]


def test_explicit_scope_supports_a_list_of_exact_blueprint_packages():
    a, b, source = "/Game/Scratch/BP_Copy", "/Game/Scratch/ABP_Copy", "/Game/Source/BP_Original"
    assert context_service.explicit_blueprint_write_scope(
        f"Modify only {a} and {b}. Read {source} for context.") == (a, b)
    assert context_service.explicit_blueprint_write_scope(
        f"Do not modify only {a} and {b}. Inspect the package first.") == ()


def test_mixed_context_write_scope_allows_external_reads_and_rejects_wrong_asset_and_opaque_scripts():
    original = "/Game/Heroes/BP_Hero"
    copy_path = "/Game/Tests/ABP_Copy"
    scope = context_service.explicit_blueprint_write_scope(
        f"Inspect {original}, then on the animation test copy {copy_path} only, add a Boolean.")
    assert scope == (copy_path,)
    def call(action_type, key, target):
        return {"action_type":action_type, "arguments":{
            "host":"unreal", "operation":key, "params":{"blueprint_path":target}}}
    plan = {"function_calls":[call("query_dcc", "blueprint.development_context", original),
                               call("execute_dcc", "blueprint.create_variable", copy_path)]}
    assert not context_service.blueprint_write_scope_findings(plan, scope)
    plan["function_calls"].extend([call("execute_dcc", "blueprint.create_variable", original),
                                  call("execute_dcc", "script.run", copy_path)])
    assert len(context_service.blueprint_write_scope_findings(plan, scope)) == 2


@pytest.fixture
def duplicate_scene(monkeypatch, tmp_path):
    from unreal_tools.assets import object_path

    class Asset:
        def __init__(self, path, kind="AnimBlueprint", dirty=False):
            self.path, self.kind, self.dirty = path, kind, dirty

        def get_name(self):
            return self.path.rsplit("/", 1)[1]

        def get_path_name(self):
            return object_path(self.path)

        def get_outermost(self):
            return SimpleNamespace(get_name=lambda: self.path, get_path_name=lambda: self.path,
                                   is_dirty=lambda: self.dirty)

        def get_class(self):
            return SimpleNamespace(get_path_name=lambda: "/Script/Engine." + self.kind)

    source, target = "/Game/ABP_Original", "/Game/Tests/ABP_Copy"
    content = tmp_path / "Content"
    (content / "Tests").mkdir(parents=True)
    original_file = content / "ABP_Original.uasset"
    original_file.write_bytes(b"Original")
    scene = SimpleNamespace(source=source, target=target, calls=[], objects={source: Asset(source)},
                            original_file=original_file, copy_file=content / "Tests/ABP_Copy.uasset",
                            saved=tmp_path / "Saved", hidden={}, after=None, on_load=None, Asset=Asset)

    def load(path):
        if scene.on_load:
            scene.on_load(path)
        return scene.objects.get(path)

    def duplicate(original, path):
        assert original is scene.objects[scene.source] and path == target
        scene.calls.append((original.path, path))
        created = scene.objects[path] = Asset(path, dirty=True)
        return scene.after(created) if scene.after else created

    def data(path, disk):
        package = path.split(".")[0]
        obj = scene.objects.get(package)
        return SimpleNamespace(is_valid=lambda: obj is not None and (not disk or package == scene.source),
                               package_name=package, asset_name=obj.get_name() if obj else "",
                               is_redirector=lambda: False, get_asset=lambda: obj,
                               asset_class_path=SimpleNamespace(package_name="/Script/Engine",
                                                                asset_name=obj.kind if obj else ""))

    def find(_outer, path):
        return scene.hidden.get(path) or next(
            (obj for obj in scene.objects.values() if obj.get_path_name() == path), None)

    registry = SimpleNamespace(get_asset_by_object_path=data, is_loading_assets=lambda: False,
                               get_assets_by_package_name=lambda path: [data(path, False)] if path in scene.objects else [])
    library = SimpleNamespace(duplicate_loaded_asset=duplicate, load_asset=load,
                              does_asset_exist=lambda path: path in scene.objects,
                              save_asset=lambda *a: pytest.fail("Unexpected save"),
                              save_loaded_asset=lambda *a: pytest.fail("Unexpected save"),
                              delete_asset=lambda *a: pytest.fail("Unexpected delete"))
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        test_scene=scene, EditorAssetLibrary=library, find_object=find,
        AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry),
        Paths=SimpleNamespace(project_content_dir=lambda: str(content), project_saved_dir=lambda: str(scene.saved))))
    return scene


@pytest.mark.usefixtures("duplicate_scene")
def test_asset_duplicate_public_arguments_and_no_overwrite_dialog(monkeypatch):
    from unreal_tools.assets import duplicate_asset

    scene = sys.modules["unreal"].test_scene
    origin, dest = scene.source, scene.target
    preview = json.loads(duplicate_asset(origin, dest, dry_run=True))
    assert preview["ok"] and not preview["duplicated"] and not scene.calls and not scene.saved.exists()
    result = json.loads(duplicate_asset(asset_path=origin, destination_path=dest))
    assert result["ok"] and result["duplicated"] and not result["saved"]
    assert result["target_object"] == dest + ".ABP_Copy"
    monkeypatch.setattr(sys.modules["unreal"].EditorAssetLibrary, "duplicate_loaded_asset",
                        lambda *args: pytest.fail("A second call would open an overwrite dialog"))
    assert not json.loads(duplicate_asset(asset_path=origin, destination_path=dest))["ok"]
    assert scene.calls == [(origin, dest)]
    assert not scene.copy_file.exists() and scene.original_file.read_bytes() == b"Original"
    intent = json.loads(next(scene.saved.rglob("*.intent")).read_bytes())
    assert intent["source"] == origin and intent["destination"] == dest
    assert intent["version"]["sha256"] == result["source_sha256"]


@pytest.mark.parametrize("conflict", [
    "loaded", "package", "registry", "disk", "map", "sidecar", "loading", "dirty", "redirected",
    "class_disagreement", "stale_source", "late_peer",
])
def test_duplicate_refuses_stale_source_or_competing_destination(duplicate_scene, conflict):
    from unreal_tools.assets import duplicate_asset, object_path

    scene = duplicate_scene
    registry = sys.modules["unreal"].AssetRegistryHelpers.get_asset_registry()
    if conflict == "loaded":
        scene.hidden[object_path(scene.target)] = object()
    elif conflict == "package":
        scene.hidden[scene.target] = object()
    elif conflict == "registry":
        scene.objects[scene.target] = scene.Asset(scene.target)
    elif conflict in {"disk", "map", "sidecar"}:
        file = scene.copy_file.with_suffix({"disk": ".uasset", "map": ".umap", "sidecar": ".ubulk"}[conflict])
        file.write_bytes(b"peer")
    elif conflict == "loading":
        registry.is_loading_assets = lambda: True
    elif conflict == "dirty":
        scene.objects[scene.source].dirty = True
    elif conflict == "redirected":
        scene.objects[scene.source].path = "/Game/Other"
    elif conflict == "class_disagreement":
        scene.objects[scene.source].get_class = lambda: SimpleNamespace(get_path_name=lambda: "/Script/Engine.Texture")
    elif conflict == "stale_source":
        scene.on_load = lambda path: scene.original_file.write_bytes(b"new version")
    else:
        scene.on_load = lambda path: scene.copy_file.write_bytes(b"peer")
    result = json.loads(duplicate_asset(scene.source, scene.target))
    assert not result["ok"] and not scene.calls and not scene.saved.exists()
    if conflict in {"disk", "map", "sidecar"}:
        assert file.read_bytes() == b"peer"


@pytest.mark.parametrize("failure", [
    "wrong_class", "wrong_path", "different_object", "lost_reply", "bare_boolean", "source_changed",
    "source_replaced", "disk_peer", "lost_object", "claim_changed", "late_replacement",
])
def test_duplicate_uncertainty_never_replays_or_cleans_up_a_peer(duplicate_scene, failure):
    from unreal_tools.assets import duplicate_asset

    scene = duplicate_scene

    def interrupt(created):
        if failure == "wrong_class":
            created.kind = "Texture"
        elif failure == "wrong_path":
            created.path = "/Game/Other"
        elif failure == "different_object":
            scene.objects[scene.target] = scene.Asset(scene.target)
        elif failure == "lost_reply":
            raise RuntimeError("Connection lost")
        elif failure == "bare_boolean":
            return True
        elif failure == "source_changed":
            scene.original_file.write_bytes(b"concurrent edit")
        elif failure == "source_replaced":
            scene.objects[scene.source] = scene.Asset(scene.source)
        elif failure == "disk_peer":
            scene.copy_file.write_bytes(b"peer")
        elif failure == "lost_object":
            del scene.objects[scene.target]
        elif failure == "claim_changed":
            next(scene.saved.rglob("*.intent")).write_bytes(b"changed")
        elif failure == "late_replacement":
            def replace_on_reload(path):
                if path == scene.source:
                    scene.objects[scene.target] = scene.Asset(scene.target)
            scene.on_load = replace_on_reload
        return created

    scene.after = interrupt
    result = json.loads(duplicate_asset(scene.source, scene.target))
    assert not result["ok"] and not result["retryable"] and result["requires_reconciliation"]
    if failure == "disk_peer":
        assert scene.copy_file.read_bytes() == b"peer"
    scene.objects.pop(scene.target, None)  # The editor can lose an unsaved object on restart.
    second = json.loads(duplicate_asset(scene.source, scene.target))
    assert second["requires_reconciliation"] and not second["ok"]
    assert scene.calls == [(scene.source, scene.target)]


def test_duplicate_engine_source_keeps_native_identity_and_never_saves(duplicate_scene):
    from unreal_tools.assets import duplicate_asset

    scene = duplicate_scene
    scene.objects.clear()
    scene.source = "/Engine/Templates/Reference"
    scene.objects[scene.source] = scene.Asset(scene.source)
    content = scene.saved.parent / "EngineContent"
    (content / "Templates").mkdir(parents=True)
    (content / "Templates/Reference.uasset").write_bytes(b"Reference")
    sys.modules["unreal"].Paths.engine_content_dir = lambda: str(content)
    result = json.loads(duplicate_asset(scene.source + ".Reference", scene.target))
    assert result["ok"] and not result["saved"]
    assert scene.calls == [(scene.source, scene.target)]


def test_duplicate_rejects_ambiguous_inputs_before_a_native_call(duplicate_scene):
    from unreal_tools.assets import duplicate_asset

    scene = duplicate_scene
    with pytest.raises(ValueError):
        duplicate_asset(scene.source, scene.target, asset_path="/Game/Other")
    with pytest.raises(ValueError):
        duplicate_asset(scene.source, scene.target, destination_path="/Game/Other")
    with pytest.raises(ValueError):
        duplicate_asset(scene.source, scene.target, dry_run=1)
    with pytest.raises(ValueError):
        duplicate_asset(scene.source, scene.source + ".ABP_Original")
    assert not scene.calls and not scene.saved.exists()


def test_typed_blueprint_member_keeps_boolean_false_and_does_not_consume_mixed_work():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    from tech_connector.services.dcc_literal_request_service import _explicit_blueprint_boolean_member

    prompt = "In Unreal, add a Boolean variable named bPreview with a default of false to /Game/Tests/ABP_Copy without saving."
    params = _explicit_blueprint_boolean_member(prompt)
    assert params == {"blueprint_path":"/Game/Tests/ABP_Copy", "variable_name":"bPreview", "variable_type":"bool",
                      "default_value":False, "save":False}
    assert not validate_dcc_operation_arguments("unreal", "blueprint.create_variable", params, explicit_target=True)
    assert not _explicit_blueprint_boolean_member(prompt + " Wire it into the locomotion state machine.")


def test_mixed_prompt_does_not_turn_the_inspected_character_into_a_creation_requirement():
    from tech_connector.services.prompt.prompt_execution_context_service import _required_named_creations
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request

    scope = "/Game/Tests/ABP_CombatCopy"
    prompt = ("Use Hero's character Blueprint and its linked animation Blueprints in Unreal to inspect combat locomotion. "
              f"On the animation test copy {scope} only, add an off-by-default Boolean preview switch called bPreview. "
              "Verify the Boolean type and default. Leave the original assets unchanged.")
    candidates = [{"kind":"dcc_api_resolution", "value":resolve_universal_api_request("unreal",prompt,limit_per_stage=3)}]
    assert _required_named_creations(candidates) == [{"host":"unreal", "operation":"blueprint.create_variable",
        "params":{"blueprint_path":scope, "variable_name":"bPreview", "variable_type":"bool", "default_value":False}}]


def test_ability_inventory_dispatches_before_general_model_preparation(monkeypatch):
    from reasoning_runtime.engine.progress_events import EngineResult
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine

    engine = RequestEngine()
    def direct(route, _context):
        assert route["operation_mode"] == "query"
        assert route["target_identifier"] == "blueprint.assess_features"
        assert route["keyword_args"]["asset_path"] == "LesterPhoenix"
        return EngineResult(action="answer", label="Blueprint Assessment", text="Live bridge inventory")
    monkeypatch.setattr(engine, "_dispatch_preclassified", direct)
    monkeypatch.setattr(engine.runtime_preparation, "prepare", lambda *_: pytest.fail("Unexpected semantic-model preparation"))
    result = engine.process(RequestContext(text="In Unreal, which time powers does LesterPhoenix already have? Don't edit it."))
    assert result.text == "Live bridge inventory"


def test_mixed_planner_projection_keeps_exact_ownership_and_pin_evidence():
    from tech_connector.services.prompt.prompt_execution_context_service import _compact_unreal_context

    path = "/Game/Hero"
    anim = "/Game/Anims/Locomotion"
    binding = {"owner":path, "component":"CharacterMesh0", "anim_class":anim + ".Locomotion_C"}
    detail = {"ok":True, "target_asset":path,
        "assets":[{"asset_path":path, "graphs":[{"name":f"Graph{i}", "node_count":i} for i in range(80)],
                   "operations":{"Graph0":["irrelevant" * 2000]}}, {"asset_path":anim, "graphs":[{"name":"AnimGraph"}]}],
        "relationships":[{"from":path, "to":anim, "via":"animation_class:CharacterMesh0"}],
        "animation_bindings":[binding], "focused_graphs":[{"name":"Activate", "nodes":[{"name":"Node0", "pins":[{"name":"Pin"}]}]}],
        "fingerprints":{path:"v1", anim:"v2"}}
    compact = _compact_unreal_context(detail, "Read locomotion, then update only the test copy")
    assert compact["animation_bindings"] == [binding]
    assert compact["relationships"] == detail["relationships"]
    assert compact["focused_graphs"] == detail["focused_graphs"]
    assert compact["assets"][0]["graph_count"] == 80
    assert len(json.dumps(compact)) < 2500
    assert detail["fingerprints"][anim] == "v2"


def test_large_root_does_not_hide_ability_inventory_and_budget_is_explicit(monkeypatch):
    paths = ["/Game/Skill" + str(i) for i in range(5)]
    details = {"/Game/Hero": _detail("/Game/Hero", refs=paths, count=1500),
               **{path: _detail(path) for path in paths}}
    _host(monkeypatch, details)
    result = collector.collect_blueprint_development_context("/Game/Hero", max_chars=5000, graph_names=["Activate"])
    assert len(json.dumps(result)) <= 5000
    assert {row["asset_path"] for row in result["assets"]} == set(details)
    assert result["truncated"]
    assert not result["focused_graphs"]
    assert "budget" in result["errors"][0]["error"]


def test_failed_or_missing_focused_graph_is_not_treated_as_evidence(monkeypatch):
    _host(monkeypatch, {"/Game/Hero": _detail("/Game/Hero")})
    result = collector.collect_blueprint_development_context("/Game/Hero", graph_names=["DoesNotExist"])
    assert result["errors"] == [{"graph": "DoesNotExist", "error": "Graph not found."}]


@pytest.mark.parametrize("current,ok", [("v1", True), ("v2", False), (None, False)])
def test_revision_check_catches_manual_changes_and_missing_assets(monkeypatch, current, ok):
    from tech_connector.bridges.unreal import unreal_bridge
    monkeypatch.setattr(unreal_bridge, "UnrealBridge", lambda **kw: SimpleNamespace(call=lambda *a, **k: (
        True, json.dumps({"details": [{"asset_path": "/Game/Hero", "fingerprint": current}]}))))
    result = context_service.validate_blueprint_context_snapshot({"session_port": 12347, "fingerprints": {"/Game/Hero": "v1"}})
    assert result["ok"] is ok


def test_snapshot_does_not_mix_two_sessions():
    rows = [{"kind": "unreal_blueprint_context", "value": {"ok": True, "session_port": port,
            "fingerprints": {"/Game/Hero": "v1"}}} for port in (12347, 12348)]
    snapshot = context_service.blueprint_context_snapshot(rows)
    assert snapshot["invalid"]
    assert not context_service.validate_blueprint_context_snapshot(snapshot)["ok"]


def test_existing_graph_rewire_requests_exact_pin_context_but_new_graph_does_not():
    context = {"ok": True, "target_asset": "/Game/Hero", "assets": [{"asset_path": "/Game/Hero", "graphs": [{"name": "Activate"}]}]}
    rows = [{"kind": "unreal_blueprint_context", "value": context}]
    plan = {"function_calls": [{"action_type": "execute_dcc", "arguments": {"host": "unreal", "operation": "blueprint.apply_graph_spec",
            "params": {"blueprint_path": "/Game/Hero", "graph_name": "Activate"}}}]}
    assert context_service.blueprint_graph_context_requests(plan, rows)[0]["graph_names"] == ["Activate"]
    context["focused_graphs"] = [{"name": "Activate", "nodes": [], "errors": []}]
    assert context_service.blueprint_graph_context_requests(plan, rows) == []
    plan["function_calls"][0]["arguments"]["params"]["graph_name"] = "NewFunction"
    assert context_service.blueprint_graph_context_requests(plan, rows) == []


def test_shared_planner_automatically_attaches_live_context_and_trusted_snapshot(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    value = {"ok": True, "session_port": 12347, "fingerprints": {"/Game/Hero": "live"}, "assets": []}
    monkeypatch.setattr(context_service, "read_blueprint_development_context", lambda **kw: value)
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    monkeypatch.setattr(planner, "_action_catalog", lambda: [])
    packets = []
    def model(packet):
        packets.append(copy.deepcopy(packet))
        return {"interpreted_request": "Explain BP_Hero", "primary_route": "chat", "steps": [{"action": "report"}],
                "unreal_context_snapshot": {"fingerprints": {"forged": "model"}}}
    monkeypatch.setattr(planner, "_cached_planning_model_json", model)
    plan, rows = planner.plan_prompt_with_context("Explain BP_Hero", {"host": "unreal"}, {}, {}, [], {},
        facts={"application_selection": {"port": 12347}})
    assert packets[0]["context_candidates"][0]["value"] == value
    assert plan["unreal_context_snapshot"] == {"session_port": 12347, "fingerprints": {"/Game/Hero": "live"}}


def test_graph_spec_can_reference_existing_nodes_without_fake_palette_actions():
    from unreal_tools.blueprint import _validate_graph_spec
    spec = {"nodes": [{"id": "entry", "existing_node": "K2Node_FunctionEntry_0"},
                      {"id": "result", "existing_node": "K2Node_FunctionResult_0"}],
            "links": [{"source_node": "entry", "source_pin": "then", "target_node": "result", "target_pin": "execute"}]}
    assert len(_validate_graph_spec(spec)[0]) == 2
    spec["nodes"][0]["palette_action"] = "invented"
    with pytest.raises(ValueError, match="exactly one"):
        _validate_graph_spec(spec)


@pytest.mark.parametrize("field,value", [("variable_get", "Energy"), ("variable_set", "Energy"),
                                         ("function_entry", True), ("function_result", True)])
def test_graph_spec_supports_typed_native_member_nodes_and_unique_function_nodes(field, value):
    from unreal_tools.blueprint import _validate_graph_spec
    assert _validate_graph_spec({"nodes": [{"id": "node", field: value}]})[0][0][field] == value


def test_inspected_reference_can_reuse_its_factory_binding_but_not_another_node():
    from unreal_tools.blueprint import _bound_graph_node_signature
    binding = {"node_name": "K2Node_VariableGet_1", "signature": "variable_get:bInputBlocked"}
    assert _bound_graph_node_signature({"existing_node": "K2Node_VariableGet_1"}, binding) == binding["signature"]
    assert _bound_graph_node_signature({"existing_node": "K2Node_VariableGet_2"}, binding) != binding["signature"]


def test_ambiguous_function_results_require_exact_inspected_node_names():
    from unreal_tools.blueprint import _select_existing_graph_node
    nodes = {str(i): SimpleNamespace(get_class=lambda: SimpleNamespace(get_name=lambda: "K2Node_FunctionResult")) for i in range(2)}
    with pytest.raises(ValueError, match="found 2"):
        _select_existing_graph_node({"function_result": True}, nodes)


def test_disconnected_revision_control_fails_before_mutation_or_dialog(monkeypatch):
    from unreal_tools import blueprint
    fake = SimpleNamespace(SourceControl=SimpleNamespace(is_enabled=lambda: True, is_available=lambda: False))
    monkeypatch.setitem(sys.modules, "unreal", fake)
    with pytest.raises(RuntimeError, match="disconnected"):
        blueprint._apply_graph_spec_impl("/Game/Hero", "Activate", {"nodes": []}, save=True)
    blueprint._check_blueprint_save_preflight(fake, False)


def test_blueprint_workflow_retrieval_exposes_editing_tools_not_just_assessment():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    from tech_connector.services.prompt.prompt_execution_context_service import _compact_dcc_candidates
    result = resolve_universal_api_request("unreal", "In BP_Hero improve temporal abilities and add functions for cooldown", limit_per_stage=3)
    compact = _compact_dcc_candidates([{"kind": "dcc_api_resolution", "value": result}])
    keys = {row["key"] for row in compact[0]["value"]["internal_operations"]}
    assert {"blueprint.add_function", "blueprint.create_variable", "blueprint.apply_graph_spec",
            "blueprint.development_context"} <= keys


def test_blueprint_snapshot_reaches_the_same_executor_used_by_ui_and_api():
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    snapshot = {"session_port": 12347, "fingerprints": {"/Game/Hero": "v1"}}
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Edit hero"), {"execution_context": {
        "planning_result": {"unreal_context_snapshot": snapshot, "function_calls": [{"action_type": "execute_dcc",
        "arguments": {"host": "unreal", "operation": "blueprint.create_variable", "params": {}}}]}}})
    assert graph["unreal_context_snapshot"] == snapshot


def test_changed_blueprint_blocks_an_approved_graph_before_any_host_mutation(monkeypatch):
    from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
    monkeypatch.setattr(context_service, "validate_blueprint_context_snapshot", lambda snapshot: {
        "ok": False, "changed_assets": ["/Game/Hero"], "error": "Blueprint changed after the preview"})
    graph = {"goal": "Edit hero", "unreal_context_snapshot": {"session_port": 12347, "fingerprints": {"/Game/Hero": "v1"}},
             "actions": [{"id": "edit", "type": "execute_dcc", "args": {"host": "unreal", "operation": "blueprint.create_variable",
                 "params": {"blueprint_path": "/Game/Hero", "variable_name": "Energy", "variable_type": "float", "save": False}},
                 "requires_approval": True}]}
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(approved=True))
    assert report["status"] == "preflight_failed"
    assert report["results"] == {}


def test_node_search_prefers_not_boolean_to_incidental_notify_substrings(monkeypatch):
    from unreal_tools import blueprint
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace())
    seen = []
    def native(*args):
        seen.append(args[-1])
        return json.dumps({"ok": True, "matches": [
            {"menu_name": "Notify Mesh Updated", "palette_action": "Notify", "score": 200},
            {"menu_name": "Not Equal (Data Registry)", "palette_action": "NotEqual", "score": 200},
            {"menu_name": "NOT Boolean", "palette_action": "Math|Boolean|NOTBoolean", "score": 200}]})
    monkeypatch.setattr(blueprint, "_bridge_action_result", native)
    result = json.loads(blueprint.search_node_actions("/Game/Hero", "Activate", "NOT", max_results=1))
    assert result["matches"][0]["palette_action"] == "Math|Boolean|NOTBoolean"
    assert seen[0] > 1


def test_graph_focus_does_not_remove_other_requested_workflows():
    from tech_connector.services.prompt.prompt_execution_context_service import _compact_dcc_candidates
    context = {"kind": "unreal_blueprint_context", "value": {"query": "Edit Activate and create a material",
        "focused_graphs": [{"name": "Activate"}]}}
    resolution = {"schema": "tech_connector.universal_dcc_api_resolution.v1", "host": "unreal", "stages": [
        {"request": "Edit Activate", "typed_candidates": [{"key": "animation.create_anim_bp"}],
         "workflow_operations": [{"key": "blueprint.apply_graph_spec"}]},
        {"request": "Create a material", "typed_candidates": [{"key": "material.create_pbr"}]}]}
    result = _compact_dcc_candidates([context, {"kind": "dcc_api_resolution", "value": resolution}])
    assert {row["key"] for row in result[1]["value"]["internal_operations"]} == {"blueprint.apply_graph_spec", "material.create_pbr"}


def test_assessment_uses_activation_contracts_instead_of_ability_asset_names(monkeypatch):
    from tech_connector.bridges.unreal.unreal_blueprint_inspection import assess_blueprint_features
    context = {"ok": True, "target_asset": "/Game/Hero", "truncated": False, "errors": [], "relationships": [],
        "assets": [{"asset_path": "/Game/Skills/OddlyNamed", "parent_class": "/Script/Engine.ActorComponent", "graphs": [
            {"name": name, "node_count": 2} for name in ("Activate", "CanActivate", "Deactivate")]},
            {"asset_path": "/Game/Manager", "parent_class": "/Script/Engine.ActorComponent", "graphs": [
                {"name": "ActivateCurrentAbility", "node_count": 8}, {"name": "DeactivateCurrentAbility", "node_count": 8}]}]}
    monkeypatch.setattr(collector, "collect_blueprint_development_context", lambda **kw: context)
    result = json.loads(assess_blueprint_features("/Game/Hero"))
    assert result["ability_count"] == 1
    assert result["abilities"][0]["name"] == "OddlyNamed"
    assert result["abilities"][0]["classification"] == "activation_contract"


def _registry_assets(*names):
    return [SimpleNamespace(asset_name=name, package_name=path, asset_class_path=SimpleNamespace(asset_name="Blueprint"))
            for name, path in names]


def test_named_character_outranks_unrelated_selection_without_loading_assets():
    from tech_connector.bridges.unreal.unreal_blueprint_inspection import _resolve_blueprint_path
    registry = SimpleNamespace(get_assets_by_path=lambda *a, **kw: _registry_assets(
        ("BP_LesterPhoenix", "/Game/Characters/BP_LesterPhoenix")))
    host = SimpleNamespace(AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry))
    # No editor/asset-loading APIs are provided: only registry metadata is needed.
    assert _resolve_blueprint_path(host, "", query="Assess the time abilities on LesterPhoenix") == "/Game/Characters/BP_LesterPhoenix"
    assert _resolve_blueprint_path(host, "LesterPhoenix") == "/Game/Characters/BP_LesterPhoenix"


def test_new_ability_name_does_not_replace_contextual_character_target():
    from tech_connector.bridges.unreal.unreal_blueprint_inspection import _blueprint_name_matches
    registry = SimpleNamespace(get_assets_by_path=lambda *a, **kw: _registry_assets(
        ("BPC_Sprint", "/Game/Abilities/BPC_Sprint"), ("BP_Character", "/Game/BP_Character")))
    assert _blueprint_name_matches(registry, "Add Sprint to our character", from_query=True) == []


def test_display_name_ambiguity_never_silently_edits_a_selected_blueprint():
    from tech_connector.bridges.unreal.unreal_blueprint_inspection import _resolve_blueprint_path
    registry = SimpleNamespace(get_assets_by_path=lambda *a, **kw: _registry_assets(
        ("BP_LesterPhoenix", "/Game/A/BP_LesterPhoenix"), ("BP_LesterPhoenix", "/Game/B/BP_LesterPhoenix")))
    host = SimpleNamespace(AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda: registry))
    with pytest.raises(ValueError, match="Multiple named Blueprints"):
        _resolve_blueprint_path(host, "", query="Improve abilities on LesterPhoenix")


def test_heavy_graph_references_are_classified_without_loading_them(monkeypatch):
    details = {"/Game/Hero": _detail("/Game/Hero", refs=["/Game/Heavy/CharacterMesh"])}
    _host(monkeypatch, details)
    loaded = []
    def load(host, path):
        loaded.append(path)
        assert path in details, "A mesh must not be loaded for Blueprint discovery"
        return SimpleNamespace(get_class=lambda: SimpleNamespace(get_name=lambda: "Blueprint"))
    monkeypatch.setattr(collector, "load_asset", load)
    assert collector.collect_blueprint_development_context("/Game/Hero")["ok"]
    assert loaded == ["/Game/Hero"]


def test_existing_member_pin_schemas_are_grounded_in_observed_graph_nodes():
    detail = _detail("/Game/Hero")
    detail["graphs"][0]["nodes"] = [{"name": "GetEnergy", "class": "/Script/BlueprintGraph.K2Node_VariableGet",
        "title": "Get Energy", "pins": [{"name": "Energy", "type": '(PinCategory="real")', "direction": "output"}]}]
    row = collector._outline(detail)["variables"][0]
    assert row["observed_member_nodes"]["K2Node_VariableGet"] == {"graph": "Activate", "node": "GetEnergy",
        "pins": [{"name": "Energy", "type": "real", "direction": "output"}]}


@pytest.mark.parametrize("folder", ["/Temp/NodeProbes", "C:/Temp", "/Game/../Other", "/Game/Bad Folder", "/Game"])
def test_invalid_probe_root_is_rejected_before_any_unreal_operation(monkeypatch, folder):
    from unreal_tools import blueprint
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace())
    monkeypatch.setattr(blueprint, "describe_node_action", lambda *a: pytest.fail("Invalid root reached Unreal"))
    with pytest.raises(ValueError, match="mounted /Game/"):
        blueprint.probe_node_action("/Game/Hero", "Activate", "Math|Boolean|NOTBoolean", folder)


def test_cached_pin_inspection_creates_no_temporary_asset_and_needs_no_checkout(monkeypatch):
    from unreal_tools import blueprint
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace())
    pins = [{"name": "A", "direction": "input", "type": "bool"}]
    monkeypatch.setattr(blueprint, "describe_node_action", lambda *a: json.dumps({"ok": True,
        "original_graph_unchanged": True, "package_dirty_state_unchanged": True, "matches": [{"pins": pins}]}))
    result = json.loads(blueprint.probe_node_action("/Game/Hero", "Activate", "Math|Boolean|NOTBoolean"))
    assert result["ok"] and result["pins"] == pins
    assert result["no_persistent_probe_file"] and not result["probe_retained"]


def test_disconnected_source_control_stops_legacy_probe_before_asset_duplication(monkeypatch):
    from unreal_tools import blueprint
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(SourceControl=SimpleNamespace(
        is_enabled=lambda: True, is_available=lambda: False)))
    monkeypatch.setattr(blueprint, "describe_node_action", lambda *a: json.dumps({"ok": True,
        "matches": [{"pin_probe_required": True}]}))
    monkeypatch.setattr(blueprint, "_load_blueprint", lambda *a: pytest.fail("Disconnected probe tried to load/duplicate"))
    with pytest.raises(RuntimeError, match="disconnected"):
        blueprint.probe_node_action("/Game/Hero", "Activate", "Math|Boolean|NOTBoolean")


def test_context_deduplication_survives_serialization_and_preserves_case():
    from tech_connector.services.prompt.prompt_execution_context_service import _add_context_candidate
    rows = [{"kind": "code", "value": "class Hero: pass"}]
    _add_context_candidate(rows, kind="code", value="class Hero: pass", source="test", confidence=1)
    assert len(rows) == 1
    _add_context_candidate(rows, kind="code", value="class HERO: pass", source="test", confidence=1)
    assert len(rows) == 2


def test_missing_native_pins_stops_planning_without_repeating_model_or_mutating(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    monkeypatch.setattr(context_service, "read_blueprint_development_context", lambda **kw: {
        "ok": True, "session_port": 12347, "fingerprints": {"/Game/Hero": "live"}, "assets": []})
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    monkeypatch.setattr(planner, "_action_catalog", lambda: [])
    calls = []
    def model(packet):
        calls.append(packet)
        return {"steps": [{"action": "inspect"}], "context_requests": [{"kind": "unreal_blueprint_node_actions",
            "target": "/Game/Hero", "graph_names": ["Activate"], "query": "Math|Boolean|NOTBoolean", "describe": True}]}
    monkeypatch.setattr(planner, "_cached_planning_model_json", model)
    monkeypatch.setattr(planner, "expand_prompt_context_candidates", lambda rows, *a, **kw: [*rows,
        {"kind": "unreal_blueprint_node_actions", "value": {"pin_introspection_unavailable": True}}])
    plan, _ = planner.plan_prompt_with_context("Improve BP_Hero activation", {"host": "unreal", "mutation_requested": True},
        {}, {}, [], {}, facts={"application_selection": {"port": 12347}})
    assert len(calls) == 1
    assert plan["function_calls"] == []
    assert plan["repair_required"]["capability"] == "engine_template_pins"


def test_typed_graph_edit_rejects_nested_objects_as_blueprint_paths():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    errors = validate_dcc_operation_arguments("unreal", "blueprint.apply_graph_spec", {
        "blueprint_path": {"asset_path": "/Game/Hero"}, "graph_name": "Activate",
        "graph_spec": {"nodes": [{"id": "entry", "function_entry": True}]}, "save": False}, explicit_target=True)
    assert errors and any("blueprint_path" in error for error in errors)


def test_mixed_unresolved_discovery_blocks_partial_edits_for_other_hosts(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    monkeypatch.setattr(planner, "_action_catalog", lambda: [
        {"action_type": "execute_dcc"}, {"action_type": "resolve_dcc_capability"}])
    candidate = {"interpreted_request": "Build and finish", "primary_route": "action_graph",
        "steps": [{"action": "execute"}], "function_calls": [
            {"action_type": "execute_dcc", "arguments": {"host": "blender", "operation": "modeling.create_procedural_wall",
                "params": {"name": "OwnedWall"}}, "reason": "Create a wall"},
            {"action_type": "resolve_dcc_capability", "arguments": {"host": "blender", "request": "Resolve unfinished behavior"}}]}
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda packet: copy.deepcopy(candidate))
    monkeypatch.setattr(planner, "expand_prompt_context_candidates", lambda rows, *a, **kw: [*rows,
        {"kind": "dcc_api_resolution", "value": {"round": len(rows)}}])
    result, _ = planner.plan_prompt_with_context("Build and finish", {"host": "blender",
        "live_host_execution_requested": True, "mutation_requested": True}, {}, {}, [], {}, facts={})
    assert not result["function_calls"]
    assert not result["execution_requested"]
    assert "unresolved capabilities" in result["planning_failure"]
