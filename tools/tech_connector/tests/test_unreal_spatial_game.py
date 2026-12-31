"""Offline boundaries for Unreal's data-driven level and separate PIE inspection."""

import json
import sys
from types import SimpleNamespace

import pytest

from tech_connector.services.host_mcp_facade_service import HostMcpFacade
from tech_connector.services.spatial_game_service import game_design_schema
from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
from unreal_tools import runtime, spatial_game


@pytest.mark.parametrize("key, function, write", [
    ("gameplay.create_spatial_game", "create_game", True),
    ("gameplay.inspect_spatial_game", "inspect_game", False),
    ("runtime.inspect_spatial_game", "play_state", False),
])
def test_spatial_wrapper_uses_the_registered_contract(key, function, write):
    facade = HostMcpFacade("unreal", bridge=object())
    path = f"unreal_tools.spatial_game.{function}"
    schema = facade.indexed_tool_schema(path)
    assert schema["ok"] and schema["invocation"]["operation_key"] == key
    assert schema["invocation"]["approval_required"] is True
    assert UNREAL_OPERATIONS[key].mutates_project is write
    if write:
        assert schema["tool"]["input_schema"]["properties"]["design"] == game_design_schema()
        assert not facade.validate_operation(key, {"design": {}})["ok"]
        assert not facade.validate_operation(key, {"other": True})["ok"]
        assert UNREAL_OPERATIONS[key].inspection["checks"] == {"design": "design"}
    else:
        assert facade.validate_operation(key, {})["ok"]
        assert not facade.validate_operation(key, {"design": {}})["ok"]


def test_coordinate_conversion_swaps_forward_and_right_without_changing_scale():
    host = SimpleNamespace(Vector=lambda x, y, z: SimpleNamespace(x=x, y=y, z=z))
    point = spatial_game._point(host, [-3.15, 7.5], 40)
    assert (point.x, point.y, point.z) == (750, -315, 40)
    assert spatial_game._metres(SimpleNamespace(get_actor_location=lambda: point)) == [-3.15, 7.5]
    with pytest.raises(ValueError, match="finite"):
        spatial_game._point(host, [float("nan"), 0], 40)


def test_occupied_map_is_rejected_on_disk_even_if_registry_is_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(spatial_game.runtime, "_level_editor",
                        lambda host: SimpleNamespace(is_in_play_in_editor=lambda: False))
    host = SimpleNamespace(
        Paths=SimpleNamespace(convert_relative_path_to_full=str, project_content_dir=lambda: tmp_path),
        EditorLevelLibrary=SimpleNamespace(get_pie_worlds=lambda include_dedicated: []),
        EditorLoadingAndSavingUtils=SimpleNamespace(get_dirty_map_packages=lambda: []),
        EditorAssetLibrary=SimpleNamespace(does_asset_exist=lambda package: False),
    )
    package = spatial_game._destination("Workshop 2")
    path = spatial_game._map_file(host, package)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        spatial_game._preflight(host, package)
    assert path.read_bytes() == b"existing"
    with pytest.raises(ValueError):
        spatial_game._map_file(host, "/Game/../Hidden")
    with pytest.raises(RuntimeError, match="plugin"):
        spatial_game._preflight(host, spatial_game._destination("Workshop B"))


def test_material_must_accept_the_runtime_color_before_level_creation(tmp_path, monkeypatch):
    monkeypatch.setattr(spatial_game.runtime, "_level_editor",
                        lambda host: SimpleNamespace(is_in_play_in_editor=lambda: False))
    material, params = object(), []
    host = SimpleNamespace(
        TCSpatialPawn=object, TCSpatialMarker=object, TCSpatialGameMode=object, TCSpatialHUD=object,
        Paths=SimpleNamespace(convert_relative_path_to_full=str, project_content_dir=lambda: tmp_path),
        EditorLevelLibrary=SimpleNamespace(get_pie_worlds=lambda include_dedicated: []),
        EditorLoadingAndSavingUtils=SimpleNamespace(get_dirty_map_packages=lambda: []),
        EditorAssetLibrary=SimpleNamespace(does_asset_exist=lambda package: False,
                                           load_asset=lambda path: material if path == spatial_game._TINT_MATERIAL else None),
        MaterialEditingLibrary=SimpleNamespace(get_vector_parameter_names=lambda asset: params),
    )
    package = spatial_game._destination("New Room")
    with pytest.raises(RuntimeError, match="Color"):
        spatial_game._preflight(host, package)
    params.append("Color")
    assert spatial_game._preflight(host, package) is material


@pytest.mark.parametrize("world_names", [[], ["/Game/EditorOnly"], ["/Game/UEDPIE_0_X", "/Game/UEDPIE_1_X"]])
def test_rejects_missing_editor_or_ambiguous_play_world(world_names, monkeypatch):
    worlds = [SimpleNamespace(get_path_name=lambda name=name: name) for name in world_names]
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        EditorLevelLibrary=SimpleNamespace(get_pie_worlds=lambda dedicated: worlds)))
    monkeypatch.setattr(spatial_game.runtime, "_level_editor",
                        lambda host: SimpleNamespace(is_in_play_in_editor=lambda: True))
    with pytest.raises(RuntimeError, match="one live"):
        spatial_game.play_state()


@pytest.mark.parametrize("method", [spatial_game.inspect_game, spatial_game.play_state])
def test_commandlet_does_not_probe_editor_or_pie_world(method, monkeypatch):
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        SystemLibrary=SimpleNamespace(get_command_line=lambda: "-run=pythonscript")))
    with pytest.raises(RuntimeError, match="commandlet"):
        method()


def test_actor_inspection_uses_reflected_controller_api_and_separates_camera(monkeypatch):
    world = SimpleNamespace(get_path_name=lambda: "/Game/UEDPIE_0_Inspection")
    actor = SimpleNamespace(get_name=lambda: "MovingObject", get_actor_label=lambda: "Movable",
                            get_path_name=lambda: "Inspection.MovingObject",
                            get_actor_location=lambda: SimpleNamespace(x=100, y=0, z=0))
    controller = SimpleNamespace(get_controlled_pawn=lambda: actor, get_view_target=lambda: object())
    host = SimpleNamespace(
        Actor=object, UnrealEditorSubsystem=object,
        get_editor_subsystem=lambda subsystem: SimpleNamespace(get_game_world=lambda: world),
        GameplayStatics=SimpleNamespace(get_all_actors_of_class=lambda current, cls: [actor],
                                        get_player_controller=lambda current, index: controller),
    )
    monkeypatch.setitem(sys.modules, "unreal", host)
    monkeypatch.setattr(runtime, "_level_editor", lambda host: SimpleNamespace(is_in_play_in_editor=lambda: True))
    state = json.loads(runtime.inspect_actor_state("MovingObject"))
    assert state["possessed_by_local_player_zero"] is True
    assert state["is_local_player_zero_view_target"] is False


def test_possession_does_not_fall_back_after_a_valid_unpossessed_result():
    actor = object()
    assert runtime._controlled_pawn(None) is None
    assert runtime._controlled_pawn(SimpleNamespace(get_pawn=lambda: actor)) is actor
    controller = SimpleNamespace(get_controlled_pawn=lambda: None, get_pawn=lambda: actor)
    assert runtime._controlled_pawn(controller) is None
    with pytest.raises(RuntimeError, match="pawn query"):
        runtime._controlled_pawn(SimpleNamespace(get_view_target=lambda: actor))


def test_old_maps_without_environment_are_still_readable():
    world = SimpleNamespace()
    assert spatial_game._inspect_surfaces(SimpleNamespace(), world, None, {}) == 0
    host = SimpleNamespace(TCSpatialSurface=object, GameplayStatics=SimpleNamespace(
        get_all_actors_of_class=lambda *args: []))
    design = {}
    player = SimpleNamespace(get_editor_property=lambda key: "")
    assert spatial_game._inspect_surfaces(host, world, player, design) == 0
    assert "environment" not in design


@pytest.mark.parametrize("playing", [False, True])
def test_surface_readback_checks_live_material_separately_from_authoring_fields(playing):
    class LiveMaterial:
        def get_vector_parameter_value(self, key):
            assert key == "Color"
            return self.color

    live = LiveMaterial()
    live.color = SimpleNamespace(r=.16, g=.32, b=.13)
    material = live if playing else SimpleNamespace(get_path_name=lambda: spatial_game._TINT_MATERIAL)
    mesh = SimpleNamespace(get_path_name=lambda: "/Engine/BasicShapes/Cube.Cube")
    visual = SimpleNamespace(get_editor_property={"static_mesh": mesh}.__getitem__,
                             get_material=lambda slot: material, get_collision_enabled=lambda: 0)
    values = {"surface_name": "Floor", "visual": visual,
              "surface_color": SimpleNamespace(r=.16, g=.32, b=.13)}
    scale = SimpleNamespace(x=18, y=12, z=.2)
    floor = SimpleNamespace(get_editor_property=values.__getitem__,
                            get_actor_location=lambda: SimpleNamespace(x=0, y=0, z=-10),
                            get_actor_rotation=lambda: SimpleNamespace(pitch=0, yaw=0, roll=0),
                            get_actor_scale3d=lambda: scale)
    actors = [floor]
    host = SimpleNamespace(TCSpatialSurface=object, MaterialInstanceDynamic=LiveMaterial,
                           CollisionEnabled=SimpleNamespace(NO_COLLISION=0),
                           GameplayStatics=SimpleNamespace(get_all_actors_of_class=lambda *args: actors))
    player = SimpleNamespace(get_editor_property={"arena_palette": "meadow", "arena_border": "plain"}.__getitem__)
    design = {"width": 12, "length": 18}

    def inspect():
        return spatial_game._inspect_surfaces(host, object(), player, design, playing=playing)

    assert inspect() == 1
    assert design["environment"] == {"palette": "meadow", "border": "plain"}
    actors.clear()
    with pytest.raises(RuntimeError, match="Missing 1 arena"):
        inspect()
    actors.extend([floor, floor])
    with pytest.raises(RuntimeError, match="duplicate"):
        inspect()
    actors.pop()
    scale.x = 12
    with pytest.raises(RuntimeError, match="Floor size"):
        inspect()
    scale.x = 18
    if playing:
        live.color.g = .91
    else:
        values["surface_color"].g = .91
    with pytest.raises(RuntimeError, match="Floor color"):
        inspect()
