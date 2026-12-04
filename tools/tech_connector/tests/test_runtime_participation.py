import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from tech_connector.game_engine.runtime.runtime_participation_service import (
    runtime_entity_copy,
    runtime_participation,
)
from tech_connector.game_engine.runtime.tc_player_build_service import (
    PlayerBuildReceipt,
    _bounded_player_executable_candidates,
    _compile_pie_runtime_if_changed,
    _compile_pie_document_if_changed,
    _attachment_records,
    _entity_records,
    _graph_arguments,
    _graph_argument_text,
    _navigation_records,
    _simplify_hlod_geometry,
    compile_tcscene_for_runtime,
    summarize_player_profile,
)
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument, save_federated_scene
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_02 import ThreeDMeshPainterViewportMixin02
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_04 import ThreeDMeshPainterViewportMixin04
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance
from tech_connector.ui.dcc_viewer.mesh_painter.workers import FederatedSceneLoadWorker
from tech_connector.ui.game_engine.engine_workspace import ActorDetailsPanel
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow
from tech_connector.game_engine.assets.asset_database_service import AssetDatabase


def test_pie_compile_cache_reuses_unchanged_runtime_snapshot(tmp_path, monkeypatch):
    scene = tmp_path / "Level.tcscene"
    manifest = tmp_path / "pie" / "current.tcruntime"
    scene.write_bytes(b"first scene revision")
    calls = []

    def fake_compile(scene_path, output_path, **_kwargs):
        calls.append(Path(scene_path).read_bytes())
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("TCRUNTIME\t1\n", encoding="utf-8")
        return PlayerBuildReceipt(
            scene=Path(scene_path), runtime_manifest=output,
            entities=3, graph_operations=2,
        )

    monkeypatch.setattr(
        "tech_connector.game_engine.runtime.tc_player_build_service.compile_tcscene_for_runtime",
        fake_compile,
    )
    first = _compile_pie_runtime_if_changed(scene, manifest)
    second = _compile_pie_runtime_if_changed(scene, manifest)
    assert first.entities == second.entities == 3
    assert len(calls) == 1

    scene.write_bytes(b"second scene revision with a changed size")
    _compile_pie_runtime_if_changed(scene, manifest)
    assert len(calls) == 2


def test_pie_compiles_in_memory_editor_snapshot_without_reopening_scene(tmp_path, monkeypatch):
    scene = tmp_path / "Level.tcscene"
    scene.write_bytes(b"saved revision remains untouched")
    manifest = tmp_path / "pie" / "current.tcruntime"
    document = FederatedSceneDocument(name="Unsaved PIE Revision")
    document.metadata["runtime_world"] = {
        "entities": [{"name": "RuntimeCamera", "camera": {"active": True}}],
    }
    monkeypatch.setattr(
        "tech_connector.game_engine.runtime.tc_player_build_service.load_federated_scene",
        lambda _path: (_ for _ in ()).throw(AssertionError("PIE reopened the saved scene")),
    )

    receipt = compile_tcscene_for_runtime(
        scene, manifest, _document=document, _blobs={},
    )

    assert receipt.scene == scene.resolve()
    assert manifest.is_file()
    assert "HUD\tUnsaved PIE Revision" in manifest.read_text(encoding="utf-8")


def test_pie_reuses_the_same_unsaved_editor_revision(tmp_path, monkeypatch):
    scene = tmp_path / "Level.tcscene"
    scene.write_bytes(b"saved revision")
    manifest = tmp_path / "pie" / "current-snapshot.tcruntime"
    document = FederatedSceneDocument(name="Unsaved")
    calls = []

    def fake_compile(scene_path, output_path, **_kwargs):
        calls.append(str(scene_path))
        output = Path(output_path); output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("TCRUNTIME\t1\n", encoding="utf-8")
        return PlayerBuildReceipt(scene=Path(scene_path), runtime_manifest=output, entities=7)

    monkeypatch.setattr(
        "tech_connector.game_engine.runtime.tc_player_build_service.compile_tcscene_for_runtime",
        fake_compile,
    )
    first = _compile_pie_document_if_changed(
        scene, manifest, document=document, snapshot_key="Level:revision-4",
    )
    second = _compile_pie_document_if_changed(
        scene, manifest, document=document, snapshot_key="Level:revision-4",
    )
    assert first.entities == second.entities == 7
    assert len(calls) == 1

    _compile_pie_document_if_changed(
        scene, manifest, document=document, snapshot_key="Level:revision-5",
    )
    assert len(calls) == 2


def test_dirty_level_enters_pie_without_synchronous_archive_save(tmp_path):
    app = QApplication.instance() or QApplication([])
    scene = tmp_path / "Assets" / "Level.tcscene"
    scene.parent.mkdir(parents=True); scene.write_bytes(b"saved")
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    database.register_asset(scene, "tc.level")

    class Lifecycle:
        dirty = True

    class DirtyViewport(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent); self._federated_scene_path = str(scene)
            self._engine_world_settings = {}; self._federated_scene_blobs = {"skin.bin": b"data"}
            self._scene_lifecycle = Lifecycle(); self.save_calls = 0

        def load_federated_scene_file(self, path: str, *, interactive: bool = True):
            self._federated_scene_path = str(path); return True, "Opened"

        def _save_federated_scene_to_path(self, path: str, **_kwargs):
            self.save_calls += 1; return True

        def build_federated_scene_document(self):
            return FederatedSceneDocument(name="Dirty Snapshot")

    window = EngineWorkspaceWindow(tmp_path, database=database, viewport_factory=DirtyViewport)
    requests = []; window.playRequested.connect(requests.append)
    try:
        assert window.load_level(scene)
        assert window.set_mode("play")
        assert window.viewport.save_calls == 0
        assert requests and requests[0]["scene_path"] == str(scene)
        assert requests[0]["document"].name == "Dirty Snapshot"
        assert requests[0]["blobs"] == {"skin.bin": b"data"}
    finally:
        window.close()
    assert app is not None


def test_player_discovery_checks_only_standard_bounded_build_outputs(tmp_path):
    native = tmp_path / "native"
    release = native / ".tech_connector" / "cmake" / "Current" / "Release" / "tc_player.exe"
    debug = native / ".tech_connector" / "cmake" / "Current" / "Debug" / "tc_player.exe"
    deeply_nested = native / ".tech_connector" / "cmake" / "Current" / "unbounded" / "nested" / "tc_player.exe"
    for path in (release, debug, deeply_nested):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"player")

    candidates = _bounded_player_executable_candidates(native, "tc_player.exe")

    assert release in candidates
    assert debug in candidates
    assert deeply_nested not in candidates


def test_scene_loader_prepares_real_playable_obj_in_background(tmp_path):
    app = QApplication.instance() or QApplication([])
    mesh = tmp_path / "Hero.obj"
    mesh.write_text(
        "v -1 0 0\nv 1 0 0\nv 0 2 0\nvt 0 0\nvt 1 0\nvt 0.5 1\nf 1/1 2/2 3/3\n",
        encoding="utf-8",
    )
    scene = tmp_path / "Playable.tcscene"
    document = FederatedSceneDocument(name="Playable")
    document.metadata["runtime_world"] = {
        "template_contract": {"template_id": "third_person"},
        "entities": [{
            "name": "Player",
            "render": {"mesh": str(mesh), "skin_binding": "hero::skin"},
        }],
    }
    save_federated_scene(scene, document)
    finished = []
    worker = FederatedSceneLoadWorker(str(scene))
    worker.finished.connect(lambda ok, payload, error, elapsed: finished.append((ok, payload, error)))
    worker.run()
    assert finished and finished[0][0] is True
    preview = finished[0][1]["runtime_preview_models"][str(mesh)]
    assert len(preview.vertices) == 3
    assert len(preview.faces) == 1
    assert app is not None


def test_external_reference_is_editor_only_until_promoted_to_tc_asset():
    external = {"name": "MayaBody", "source_link": {"provider": "maya:7001", "native_id": "|Body"}}
    assert runtime_participation(external)["play"] is False
    assert runtime_entity_copy(external) is None

    promoted = {
        **external,
        "asset_instance": {"asset_id": "tc.asset.body", "type_id": "tc.skeletal_mesh", "source": "Body.tcasset"},
        "participation": {"play": True, "build": True, "reason": "tc_asset"},
    }
    assert runtime_participation(promoted)["play"] is True
    promoted["components"] = [
        {"type": "skeletal_mesh", "enabled": True},
        {"type": "rig_control", "editor_only": True},
    ]
    runtime_copy = runtime_entity_copy(promoted)
    assert runtime_copy is not None
    assert [component["type"] for component in runtime_copy["components"]] == ["skeletal_mesh"]


def test_runtime_compiler_preserves_typed_lights_and_validated_attachments():
    light_records = _entity_records({
        "name": "Flashlight",
        "light": {
            "type": "spot", "direction": [0, -0.1, 1], "color": [1, 0.9, 0.8],
            "intensity": 8, "range": 20, "inner_cone_degrees": 18,
            "outer_cone_degrees": 30, "casts_shadow": False, "enabled": False,
        },
    }, [], [])
    assert light_records[-1] == (
        "LIGHT\tFlashlight\t0\t-0.1\t1\t1\t0.9\t0.8\t8\t0\t0.266"
        "\tspot\t20\t18\t30\t0"
    )
    attachments = _attachment_records([
        {"name": "Player"},
        {"name": "Flashlight", "attachment": {
            "parent": "Player", "position_offset": [0, 1.5, 0.25],
            "rotation_offset": [0, 10, 0],
        }},
    ])
    assert attachments == ["ATTACH\tFlashlight\tPlayer\t0\t1.5\t0.25\t0\t10\t0\t1"]
    with pytest.raises(ValueError, match="unknown parent"):
        _attachment_records([{"name": "Child", "attachment": {"parent": "Missing"}}])
    with pytest.raises(ValueError, match="cycle"):
        _attachment_records([
            {"name": "A", "attachment": {"parent": "B"}},
            {"name": "B", "attachment": {"parent": "A"}},
        ])


def test_player_profile_discards_gpu_warmup_before_percentiles(tmp_path):
    profile = tmp_path / "profile.jsonl"
    rows = [
        {
            "type": "frame", "frame_ms": value, "graph_ms": value,
            "physics_ms": value, "gpu_ms": value,
            "gpu_work_estimate_ms": value / 2.0,
        }
        for value in (50.0, 40.0, 3.0, 2.0, 1.0)
    ]
    profile.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    summary = summarize_player_profile(profile, warmup_frames=2)
    assert summary["frames"] == 3
    assert summary["warmup_frames"] == 2
    assert summary["gpu"] == {"average_ms": 2.0, "p95_ms": 3.0, "maximum_ms": 3.0}
    assert summary["gpu_work"] == {"average_ms": 1.0, "p95_ms": 1.5, "maximum_ms": 1.5}


def test_runtime_graph_booleans_compile_as_native_numeric_scalars():
    assert _graph_argument_text(True) == "1"
    assert _graph_argument_text(False) == "0"
    assert _graph_argument_text("true") == "true"


def test_navigation_projection_graph_compiles_query_and_result_bindings():
    inputs = {
        key: {"mode": "literal", "literal": value}
        for key, value in {
            "target": "Player", "x": 3.5, "y": 0, "z": -2.25,
            "search_radius": 4, "result": "CursorProjection",
        }.items()
    }
    assert _graph_arguments("navigation.project_point", {"inputs": inputs}) == [
        "Player", 3.5, 0, -2.25, 4, "CursorProjection",
    ]


def test_navigation_compilation_rejects_unbounded_grids_and_unknown_obstacles():
    entity = {"name": "Player"}
    with pytest.raises(ValueError, match="262144-cell"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-1000, -1000, 1000, 1000], "cell_size": 0.1,
        }}, [entity])
    with pytest.raises(ValueError, match="unknown entity"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10], "cell_size": 0.5,
            "obstacles": ["MissingWall"],
        }}, [entity])
    with pytest.raises(ValueError, match="tile_size_cells"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10], "tile_size_cells": 2,
        }}, [entity])


def test_navigation_compilation_emits_bounded_deterministic_cost_areas():
    records = _navigation_records({"navigation": {
        "enabled": True, "bounds": [-10, -10, 10, 10], "cell_size": 0.5,
        "areas": [
            {"name": "Water", "bounds": [-4, -2, -1, 2], "cost": 8, "priority": 2},
            {"name": "Danger", "bounds": [1, -3, 5, 3], "cost": 12, "priority": 5},
        ],
    }}, [{"name": "Player"}])
    assert records[0] == "NAVIGATION\t-10\t-10\t10\t10\t0.5\t0.35\t16"
    assert records[-2:] == [
        "NAVAREA\tDanger\t1\t-3\t5\t3\t12\t5",
        "NAVAREA\tWater\t-4\t-2\t-1\t2\t8\t2",
    ]
    with pytest.raises(ValueError, match="cost must be finite"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "areas": [{"name": "FreeBoost", "bounds": [-1, -1, 1, 1], "cost": 0.5}],
        }}, [{"name": "Player"}])
    with pytest.raises(ValueError, match="duplicated"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "areas": [
                {"name": "Mud", "bounds": [-2, -2, 0, 0], "cost": 2},
                {"name": "Mud", "bounds": [0, 0, 2, 2], "cost": 3},
            ],
        }}, [{"name": "Player"}])


def test_navigation_compilation_emits_and_validates_off_mesh_links():
    records = _navigation_records({"navigation": {
        "enabled": True, "bounds": [-10, -10, 10, 10], "cell_size": 0.5,
        "links": [
            {"name": "OneWay", "start": [-5, 0], "end": [-1, 0], "cost": 2, "bidirectional": False},
            {"name": "Bridge", "start": [1, -2], "end": [6, -2], "cost": 0.5, "bidirectional": True},
        ],
    }}, [{"name": "Player"}])
    assert records[-2:] == [
        "NAVLINK\tBridge\t1\t-2\t6\t-2\t0.5\t1\twalk\t0\t0\t0\t0\t0",
        "NAVLINK\tOneWay\t-5\t0\t-1\t0\t2\t0\twalk\t0\t0\t0\t0\t0",
    ]
    with pytest.raises(ValueError, match="outside navigation bounds"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "links": [{"name": "Outside", "start": [0, 0], "end": [11, 0]}],
        }}, [{"name": "Player"}])
    with pytest.raises(ValueError, match="traversal_mode"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "links": [{
                "name": "Fly", "start": [0, 0], "end": [2, 0],
                "traversal_mode": "fly",
            }],
        }}, [{"name": "Player"}])
    with pytest.raises(ValueError, match="positive traversal_impulse"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "links": [{
                "name": "Jump", "start": [0, 0], "end": [2, 0],
                "traversal_mode": "jump", "traversal_impulse": 0,
            }],
        }}, [{"name": "Player"}])
    with pytest.raises(ValueError, match="endpoints must be distinct"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "links": [{"name": "Zero", "start": [1, 1], "end": [1, 1]}],
        }}, [{"name": "Player"}])


def test_navigation_compilation_emits_and_validates_per_agent_filters():
    navigation = {
        "enabled": True, "bounds": [-10, -10, 10, 10], "cell_size": 0.5,
        "areas": [
            {"name": "Lava", "bounds": [-2, -2, 2, 2], "cost": 20, "priority": 5},
            {"name": "Mud", "bounds": [3, -2, 5, 2], "cost": 4, "priority": 2},
        ],
    }
    records = _navigation_records({"navigation": navigation}, [{
        "name": "Scout",
        "navigation_agent": {
            "radius": 0.2,
            "allowed_link_modes": ["walk", "jump"],
            "excluded_areas": ["Lava"],
            "area_costs": {"Mud": 1.5},
            "avoidance_horizon": 2.5,
            "avoidance_weight": 1.2,
            "avoidance_priority": 75,
            "avoidance_radius_multiplier": 1.4,
        },
    }])
    assert records[-1] == (
        "NAVAGENT\tScout\t0.2\t1\t1\t0\t1\tLava\t1\tMud\t1.5\t0\t0"
        "\t1\t2.5\t1.2\t75\t1.4"
    )
    with pytest.raises(ValueError, match="unknown link mode"):
        _navigation_records({"navigation": navigation}, [{
            "name": "Scout", "navigation_agent": {"allowed_link_modes": ["fly"]},
        }])
    with pytest.raises(ValueError, match="excludes an unknown area"):
        _navigation_records({"navigation": navigation}, [{
            "name": "Scout", "navigation_agent": {"excluded_areas": ["Ocean"]},
        }])
    with pytest.raises(ValueError, match="overrides an unknown area"):
        _navigation_records({"navigation": navigation}, [{
            "name": "Scout", "navigation_agent": {"area_costs": {"Ocean": 2}},
        }])
    with pytest.raises(ValueError, match="avoidance_horizon"):
        _navigation_records({"navigation": navigation}, [{
            "name": "Scout", "navigation_agent": {"avoidance_horizon": 0},
        }])


def test_navigation_compilation_emits_timed_climb_and_vault_links():
    records = _navigation_records({"navigation": {
        "enabled": True, "bounds": [-10, -10, 10, 10],
        "links": [
            {
                "name": "ClimbLedge", "start": [0, 0, 0], "end": [2, 3, 0],
                "traversal_mode": "climb", "traversal_duration": 1.2,
            },
            {
                "name": "VaultRail", "start": [3, 0], "end": [5, 0],
                "traversal_mode": "vault", "traversal_duration": 0.7,
                "traversal_height": 1.1,
            },
        ],
    }}, [{"name": "Player"}])
    assert records[-2:] == [
        "NAVLINK\tClimbLedge\t0\t0\t2\t0\t1\t1\tclimb\t0\t0\t3\t1.2\t0",
        "NAVLINK\tVaultRail\t3\t0\t5\t0\t1\t1\tvault\t0\t0\t0\t0.7\t1.1",
    ]
    with pytest.raises(ValueError, match="positive traversal_duration"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "links": [{
                "name": "BadClimb", "start": [0, 0], "end": [2, 0],
                "traversal_mode": "climb", "traversal_duration": 0,
            }],
        }}, [{"name": "Player"}])
    with pytest.raises(ValueError, match="positive traversal_height"):
        _navigation_records({"navigation": {
            "enabled": True, "bounds": [-10, -10, 10, 10],
            "links": [{
                "name": "BadVault", "start": [0, 0], "end": [2, 0],
                "traversal_mode": "vault", "traversal_height": 0,
            }],
        }}, [{"name": "Player"}])


def test_pie_filters_external_actors_and_authoring_controls():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        scene = root / "unified.tcscene"
        document = FederatedSceneDocument(name="Unified", metadata={"runtime_world": {"entities": [
            {
                "entity_id": "maya-ref", "name": "MayaReference",
                "source_link": {"provider": "maya:7001", "native_id": "|Rig|Body"},
                "source_reference": True,
            },
            {
                "entity_id": "tc-hero", "name": "TCHero",
                "asset_instance": {"asset_id": "tc.asset.hero", "type_id": "tc.skeletal_mesh", "source": "builtin:cube"},
                "participation": {"editor": True, "play": True, "build": True, "reason": "tc_asset"},
                "render": {"mesh": "builtin:cube", "material": "builtin:default_pbr"},
                "components": [
                    {"type": "skeletal_mesh", "enabled": True},
                    {"type": "rig_control", "editor_only": True},
                ],
            },
        ]}})
        save_federated_scene(scene, document)
        receipt = compile_tcscene_for_runtime(scene, root / "play.tcruntime")
        payload = receipt.runtime_manifest.read_text(encoding="utf-8")
        assert "TCHero" in payload
        assert "MayaReference" not in payload
        assert receipt.entities == 1
        assert any("Excluded 1 editor-only/source-reference actor" in warning for warning in receipt.warnings)


def test_runtime_compiler_emits_budgeted_world_streaming_cells(tmp_path):
    scene = tmp_path / "streaming.tcscene"
    document = FederatedSceneDocument(name="Streaming", metadata={"runtime_world": {
        "entities": [
            {"name": "NearActor", "transform": {"position": [0, 1, 0], "scale": [1, 2, 1]},
             "render": {"mesh": "builtin:cube", "material": "builtin:default_pbr",
                        "base_color": [0.2, 0.4, 0.6], "roughness": 0.3}},
            {"name": "NearActor2", "transform": {"position": [2, 0.5, 1], "scale": [2, 1, 1],
                                                   "rotation": [0, 45, 0]},
             "render": {"mesh": "builtin:cube", "material": "builtin:default_pbr",
                        "base_color": [0.6, 0.2, 0.4], "roughness": 0.7}},
            {"name": "FarActor", "transform": {"position": [100, 0, 0]}},
        ],
        "world_streaming": {
            "budgets": {
                "maximum_loaded_cells": 1, "memory_mb": 8,
                "maximum_requests": 1, "unload_hysteresis_frames": 2,
                "preload_seconds": 0.5, "loading_range": 25,
            },
            "sources": [
                {"entity": "NearActor", "loading_range": 30, "priority": 4},
                {"entity": "FarActor", "loading_range": 10, "priority": 1},
            ],
            "data_layers": [
                {"id": "Gameplay", "state": "activated"},
                {"id": "Cinematics", "state": "loaded"},
            ],
            "cells": [
                {"id": "Near", "bounds": [-5, -5, 5, 5], "memory_mb": 4,
                 "entities": ["NearActor", "NearActor2"], "generate_hlod": True,
                 "data_layers": ["Gameplay", "Cinematics"]},
                {"id": "Far", "bounds": [95, -5, 105, 5], "memory_mb": 4, "entities": ["FarActor"]},
            ],
        },
    }})
    save_federated_scene(scene, document)
    receipt = compile_tcscene_for_runtime(scene, tmp_path / "streaming.tcruntime")
    payload = receipt.runtime_manifest.read_text(encoding="utf-8")
    assert "STREAMSETTINGS\t1\t8\t1\t2\t0.5\t25" in payload
    assert "STREAMSOURCE\tNearActor\t30\t4" in payload
    assert "STREAMSOURCE\tFarActor\t10\t1" in payload
    assert "STREAMDATALAYER\tGameplay\tactivated" in payload
    assert "STREAMDATALAYER\tCinematics\tloaded" in payload
    assert "STREAMCELL\tNear\t-5\t-5\t5\t5\t4\tNearActor\tNearActor2" in payload
    assert "STREAMHLOD\tNear\t__HLOD__Near" in payload
    assert "STREAMCELLLAYER\tNear\tGameplay\tCinematics" in payload
    assert "TRANSFORM\t__HLOD__Near\t0\t0\t0\t0\t0\t0\t1\t1\t1" in payload
    hlod_asset = next(
        line.split("\t")[3] for line in payload.splitlines()
        if line.startswith("ASSET\t") and "RuntimeAssets/hlod_" in line and line.split("\t")[3].endswith(".obj")
    )
    hlod_path = receipt.runtime_manifest.parent / hlod_asset
    assert hlod_path.is_file()
    hlod_payload = hlod_path.read_text(encoding="utf-8")
    assert hlod_payload.count("\nv ") == 16
    assert hlod_payload.count("\nvt ") == 16
    assert hlod_payload.count("\nf ") == 24
    assert "/" in next(line for line in hlod_payload.splitlines() if line.startswith("f "))
    atlas_sources = [line.split("\t")[3] for line in payload.splitlines()
                     if line.startswith("ASSET\t") and "RuntimeAssets/hlod_" in line
                     and line.split("\t")[3].endswith(".bmp")]
    assert len(atlas_sources) == 3
    assert all((receipt.runtime_manifest.parent / source).read_bytes()[:2] == b"BM" for source in atlas_sources)
    base_color_source = next(source for source in atlas_sources if "base_color" in source)
    base_color_bmp = (receipt.runtime_manifest.parent / base_color_source).read_bytes()
    pixel_offset = int.from_bytes(base_color_bmp[10:14], "little")
    baked_colors = {tuple(base_color_bmp[index:index + 4])
                    for index in range(pixel_offset, len(base_color_bmp), 4)}
    assert baked_colors == {(153, 102, 51, 255), (102, 51, 153, 255)}
    assert receipt.validation["generated_hlods"] == 1
    assert receipt.validation["merged_hlod_meshes"] == 1
    assert receipt.validation["bounds_hlods"] == 0
    assert receipt.validation["extracted_scene_hlods"] == 0
    assert receipt.validation["hlod_material_atlases"] == 1
    assert receipt.validation["hlod_atlas_textures"] == 3
    assert receipt.validation["hlod_source_textures_resampled"] == 0
    assert receipt.validation["hlod_source_vertices"] == 16
    assert receipt.validation["hlod_output_vertices"] == 16
    assert receipt.validation["hlod_source_triangles"] == 24
    assert receipt.validation["hlod_output_triangles"] == 24
    assert "STREAMCELL\tFar\t95\t-5\t105\t5\t4\tFarActor" in payload


def test_runtime_compiler_preserves_pixel_canvas_and_sampling_contract(tmp_path):
    scene = tmp_path / "pixel.tcscene"
    save_federated_scene(scene, FederatedSceneDocument(name="Pixel", metadata={"runtime_world": {
        "rendering": {
            "output_width": 320, "output_height": 180, "texture_filter": "nearest",
            "integer_scale": True, "motion_blur": False, "upscaler": "native", "quality": "native",
        },
        "entities": [],
    }}))
    receipt = compile_tcscene_for_runtime(scene, tmp_path / "pixel.tcruntime")
    render_settings = next(
        line.split("\t") for line in receipt.runtime_manifest.read_text(encoding="utf-8").splitlines()
        if line.startswith("RENDERSETTINGS\t")
    )
    assert render_settings[31:] == [
        "320", "180", "nearest", "1", "0",
        "0.14", "1.05", "1.05", "1.04", "0.07",
        "1", "0.42", "0.72", "1.35", "0.018",
        "0.47", "0.5", "0.6",
    ]


def test_runtime_compiler_merges_imported_obj_and_builtin_geometry_into_hlod(tmp_path):
    imported = tmp_path / "tetra.obj"
    imported.write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\n"
        "f 1 2 3\nf -4 -2 -1\nf 1 4 2\nf 2 4 3\n",
        encoding="utf-8",
    )
    scene = tmp_path / "imported_hlod.tcscene"
    document = FederatedSceneDocument(name="ImportedHLOD", metadata={"runtime_world": {
        "entities": [
            {"name": "Imported", "transform": {"position": [2, 0, 0], "rotation": [0, 30, 0]},
             "render": {"mesh": str(imported), "material": "builtin:default_pbr"}},
            {"name": "Primitive", "transform": {"position": [-2, 0, 0]},
             "render": {"mesh": "builtin:cube", "material": "builtin:default_pbr"}},
        ],
        "world_streaming": {
            "cells": [{"id": "Mixed", "bounds": [-4, -2, 4, 2],
                       "entities": ["Imported", "Primitive"], "generate_hlod": True}],
        },
    }})
    save_federated_scene(scene, document)
    receipt = compile_tcscene_for_runtime(scene, tmp_path / "imported_hlod.tcruntime")
    manifest = receipt.runtime_manifest.read_text(encoding="utf-8")
    source = next(
        line.split("\t")[3] for line in manifest.splitlines()
        if line.startswith("ASSET\t") and "RuntimeAssets/hlod_" in line and line.split("\t")[3].endswith(".obj")
    )
    merged = (receipt.runtime_manifest.parent / source).read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("v ") for line in merged) == 12
    assert sum(line.startswith("f ") for line in merged) == 16
    assert sum(line.startswith("vn ") for line in merged) == 16
    assert all(token.count("/") == 2 for line in merged if line.startswith("f ") for token in line.split()[1:])
    assert receipt.validation == {
        "generated_hlods": 1, "merged_hlod_meshes": 1, "bounds_hlods": 0,
        "extracted_scene_hlods": 0,
        "hlod_material_atlases": 1, "hlod_atlas_textures": 3,
        "hlod_source_textures_resampled": 0,
        "hlod_source_vertices": 12, "hlod_output_vertices": 12,
        "hlod_source_triangles": 16, "hlod_output_triangles": 16,
    }


def test_runtime_compiler_resamples_obj_texture_and_preserves_uv_variation(tmp_path):
    from PIL import Image

    texture = tmp_path / "source.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255), (255, 255, 0, 255)])
    image.save(texture)
    metallic_texture = tmp_path / "metallic.png"
    Image.new("RGBA", (2, 2), (64, 64, 64, 255)).save(metallic_texture)
    roughness_texture = tmp_path / "roughness.png"
    Image.new("RGBA", (2, 2), (192, 192, 192, 255)).save(roughness_texture)
    normal_texture = tmp_path / "normal.png"
    Image.new("RGBA", (2, 2), (128, 128, 255, 255)).save(normal_texture)
    emission_texture = tmp_path / "emission.png"
    Image.new("RGBA", (2, 2), (8, 16, 32, 255)).save(emission_texture)
    mesh = tmp_path / "textured.obj"
    mesh.write_text(
        "v -1 0 -1\nv 1 0 -1\nv 1 0 1\nv -1 0 1\n"
        "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
        "f 1/1 2/2 3/3\nf 1/1 3/3 4/4\n", encoding="utf-8",
    )
    scene = tmp_path / "textured.tcscene"
    save_federated_scene(scene, FederatedSceneDocument(name="Textured", metadata={"runtime_world": {
        "entities": [{"name": "Quad", "render": {
            "mesh": str(mesh), "material": "builtin:default_pbr", "base_color_texture": str(texture),
            "metallic_texture": str(metallic_texture), "roughness_texture": str(roughness_texture),
            "normal_texture": str(normal_texture), "emission_texture": str(emission_texture),
        }}],
        "world_streaming": {"cells": [{
            "id": "Textured", "bounds": [-1, -1, 1, 1], "entities": ["Quad"],
            "generate_hlod": True, "hlod_atlas_tile_size": 8,
        }]},
    }}))
    receipt = compile_tcscene_for_runtime(scene, tmp_path / "textured.tcruntime")
    manifest = receipt.runtime_manifest.read_text(encoding="utf-8")
    obj_source = next(line.split("\t")[3] for line in manifest.splitlines()
                      if line.startswith("ASSET\t") and line.split("\t")[3].endswith(".obj"))
    uv_rows = [line for line in (receipt.runtime_manifest.parent / obj_source).read_text().splitlines()
               if line.startswith("vt ")]
    assert len(set(uv_rows)) == 4
    assert receipt.validation["hlod_source_textures_resampled"] == 5
    assert receipt.validation["hlod_atlas_textures"] == 5
    atlas_source = next(line.split("\t")[3] for line in manifest.splitlines()
                        if "hlod_base_color_" in line)
    atlas = Image.open(receipt.runtime_manifest.parent / atlas_source).convert("RGBA")
    colors = set(atlas.getdata())
    assert {(255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255), (255, 255, 0, 255)} <= colors
    for channel, expected in (("metallic", (64, 64, 64, 255)), ("roughness", (192, 192, 192, 255))):
        source = next(line.split("\t")[3] for line in manifest.splitlines()
                      if f"hlod_{channel}_" in line)
        assert expected in set(Image.open(receipt.runtime_manifest.parent / source).convert("RGBA").getdata())
    for channel, expected in (("normal", (128, 128, 255, 255)), ("emission", (8, 16, 32, 255))):
        source = next(line.split("\t")[3] for line in manifest.splitlines()
                      if f"hlod_{channel}_" in line)
        assert expected in set(Image.open(receipt.runtime_manifest.parent / source).convert("RGBA").getdata())


def test_runtime_compiler_falls_back_to_bounded_hlod_for_unsupported_geometry(tmp_path):
    imported = tmp_path / "unsupported.ply"
    imported.write_bytes(b"ply-not-a-real-model")
    scene = tmp_path / "fallback_hlod.tcscene"
    document = FederatedSceneDocument(name="FallbackHLOD", metadata={"runtime_world": {
        "entities": [{
            "name": "Imported", "transform": {"position": [0, 2, 0], "scale": [1, 4, 1]},
            "render": {"mesh": str(imported), "material": "builtin:default_pbr"},
        }],
        "world_streaming": {"cells": [{
            "id": "Fallback", "bounds": [-5, -3, 5, 3],
            "entities": ["Imported"], "generate_hlod": True,
        }]},
    }})
    save_federated_scene(scene, document)
    receipt = compile_tcscene_for_runtime(scene, tmp_path / "fallback_hlod.tcruntime")
    manifest = receipt.runtime_manifest.read_text(encoding="utf-8")
    assert "TRANSFORM\t__HLOD__Fallback\t0\t2\t0\t0\t0\t0\t10\t4\t6" in manifest
    assert not any("RuntimeAssets/hlod_" in line for line in manifest.splitlines())
    assert receipt.validation == {
        "generated_hlods": 1, "merged_hlod_meshes": 0, "bounds_hlods": 1,
        "extracted_scene_hlods": 0,
        "hlod_material_atlases": 0, "hlod_atlas_textures": 0,
        "hlod_source_textures_resampled": 0,
        "hlod_source_vertices": 0, "hlod_output_vertices": 0,
        "hlod_source_triangles": 0, "hlod_output_triangles": 0,
    }


def test_runtime_compiler_reduces_dense_hlod_geometry_deterministically(tmp_path):
    dense = tmp_path / "dense.obj"
    lines = []
    size = 6
    for z in range(size):
        for x in range(size):
            lines.append(f"v {x} 0 {z}")
    for z in range(size - 1):
        for x in range(size - 1):
            first = z * size + x + 1
            lines.extend((f"f {first} {first + 1} {first + size + 1}",
                          f"f {first} {first + size + 1} {first + size}"))
    dense.write_text("\n".join(lines) + "\n", encoding="utf-8")
    scene = tmp_path / "reduced_hlod.tcscene"
    document = FederatedSceneDocument(name="ReducedHLOD", metadata={"runtime_world": {
        "entities": [{"name": "Dense", "render": {
            "mesh": str(dense), "material": "builtin:default_pbr",
        }}],
        "world_streaming": {"cells": [{
            "id": "Reduced", "bounds": [0, 0, 5, 5], "entities": ["Dense"],
            "generate_hlod": True, "hlod_reduction_ratio": 0.4,
        }]},
    }})
    save_federated_scene(scene, document)
    first = compile_tcscene_for_runtime(scene, tmp_path / "first.tcruntime")
    second = compile_tcscene_for_runtime(scene, tmp_path / "second.tcruntime")
    assert first.validation["hlod_source_vertices"] == 36
    assert first.validation["hlod_source_triangles"] == 50
    assert 4 <= first.validation["hlod_output_vertices"] < 36
    assert 0 < first.validation["hlod_output_triangles"] < 50
    first_source = next(line.split("\t")[3] for line in first.runtime_manifest.read_text().splitlines()
                        if line.startswith("ASSET\t") and "RuntimeAssets/hlod_" in line
                        and line.split("\t")[3].endswith(".obj"))
    second_source = next(line.split("\t")[3] for line in second.runtime_manifest.read_text().splitlines()
                         if line.startswith("ASSET\t") and "RuntimeAssets/hlod_" in line
                         and line.split("\t")[3].endswith(".obj"))
    assert first_source == second_source
    assert first.validation == second.validation


def test_hlod_reduction_preserves_uv_seams_and_opposed_surface_features():
    size = 6
    plane_vertices = [(float(x), 0.0, float(z)) for z in range(size) for x in range(size)]
    plane_faces = []
    for z in range(size - 1):
        for x in range(size - 1):
            first = z * size + x + 1
            plane_faces.extend(((first, first + 1, first + size + 1),
                                (first, first + size + 1, first + size)))

    # Coincident geometry with different UV islands must remain independently addressable.
    vertex_count = len(plane_vertices)
    seam_vertices = plane_vertices + plane_vertices
    seam_faces = plane_faces + [tuple(index + vertex_count for index in face) for face in plane_faces]
    seam_uvs = [(0.0, 0.0)] * vertex_count + [(1.0, 1.0)] * vertex_count
    reduced_vertices, _, _, reduced_uvs = _simplify_hlod_geometry(
        seam_vertices, seam_faces, 0.6, [0] * len(seam_vertices), seam_uvs,
    )
    assert len(reduced_vertices) < len(seam_vertices)
    uv_sets_by_position = {}
    for vertex, uv in zip(reduced_vertices, reduced_uvs):
        uv_sets_by_position.setdefault(tuple(round(value, 6) for value in vertex), set()).add(uv)
    assert any({(0.0, 0.0), (1.0, 1.0)} <= values for values in uv_sets_by_position.values())

    # Reversed coincident surfaces model a hard normal discontinuity. If normal bands are
    # omitted from the key, each opposing pair collapses to one vertex during reduction.
    opposed_faces = plane_faces + [
        tuple(index + vertex_count for index in reversed(face)) for face in plane_faces
    ]
    feature_vertices, _, _, _ = _simplify_hlod_geometry(
        seam_vertices, opposed_faces, 0.6, [0] * len(seam_vertices), [(0.5, 0.5)] * len(seam_vertices),
    )
    assert len(feature_vertices) < len(seam_vertices)
    position_counts = {}
    for vertex in feature_vertices:
        key = tuple(round(value, 6) for value in vertex)
        position_counts[key] = position_counts.get(key, 0) + 1
    assert any(count >= 2 for count in position_counts.values())


def test_runtime_compiler_reuses_native_scene_extractor_and_geometry_cache_for_glb(tmp_path, monkeypatch):
    from tech_connector.game_engine.scene import native_fbx_service

    source = tmp_path / "source.glb"
    source.write_bytes(b"deterministic-glb-fixture")
    calls = []

    class Extracted:
        def to_scene_snapshot(self, **_kwargs):
            return {"objects": [{"geometry": {
                "vertices": [[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]],
                "faces": [[0, 1, 2, 3]],
            }}]}

    def extract(path):
        calls.append(Path(path))
        return Extracted()

    monkeypatch.setattr(native_fbx_service, "import_native_scene", extract)
    scene = tmp_path / "native_scene_hlod.tcscene"
    document = FederatedSceneDocument(name="NativeSceneHLOD", metadata={"runtime_world": {
        "entities": [{"name": "GLB", "render": {
            "mesh": str(source), "material": "builtin:default_pbr",
        }}],
        "world_streaming": {"cells": [{
            "id": "GLBCell", "bounds": [0, 0, 2, 2],
            "entities": ["GLB"], "generate_hlod": True,
        }]},
    }})
    save_federated_scene(scene, document)
    first = compile_tcscene_for_runtime(scene, tmp_path / "first_glb.tcruntime")
    assert len(calls) == 1
    assert first.validation["extracted_scene_hlods"] == 1
    assert first.validation["hlod_source_vertices"] == 4
    assert first.validation["hlod_source_triangles"] == 2

    monkeypatch.setattr(native_fbx_service, "import_native_scene", lambda _path: (_ for _ in ()).throw(AssertionError("cache miss")))
    second = compile_tcscene_for_runtime(scene, tmp_path / "second_glb.tcruntime")
    assert second.validation == first.validation


def test_selected_live_dcc_object_promotes_to_project_tc_asset_path():
    class ViewportHarness:
        promote_selected_dcc_object_to_tc_asset = ThreeDMeshPainterViewportMixin02.promote_selected_dcc_object_to_tc_asset

        def __init__(self):
            self._selected_scene_proxy = SceneProxyInstance(
                index=0, provider_id="maya:7001", native_id="|Character|Earrings_Geo", name="Earrings Geo"
            )
            self.request = None

        def execute_adaptive_scene_command(self, command, payload):
            self.request = (command, dict(payload))
            return {"started": True}

        def window(self):
            return self

    with TemporaryDirectory() as directory:
        viewport = ViewportHarness()
        result = viewport.promote_selected_dcc_object_to_tc_asset(directory)
        command, payload = viewport.request
        assert command == "scene.convert_selection_to_tc"
        assert payload["source_provider"] == "maya:7001"
        assert payload["source_native_id"] == "|Character|Earrings_Geo"
        assert Path(payload["output_path"]).relative_to(Path(directory)) == Path(
            "Assets/Converted/Maya/Earrings_Geo.tcscene"
        )
        assert result["started"] is True
        assert result["output_path"] == payload["output_path"]


def test_rig_node_proxy_uses_authoritative_snapshot_channels_not_zero_defaults():
    class RigProxyHarness:
        _scene_proxy_for_rig_node = ThreeDMeshPainterViewportMixin04._scene_proxy_for_rig_node

        def __init__(self):
            self.mesh = type("Mesh", (), {"scene_proxy_objects": [], "scene_center": (0.0, 0.0, 0.0), "scene_scale": 1.0})()
            self._dcc_scene_snapshots = {
                "maya:7001": {
                    "unit_linear": "centimeters",
                    "up_axis": "y",
                    "objects": [{
                        "native_id": "|Character|pelvis_ctrl",
                        "world_matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 14.743, 0, 0, 1],
                        "translation": [14.743, 0.0, 0.0],
                        "rotation": [0.0, 0.0, 0.0],
                        "scale": [1.0, 1.0, 1.0],
                    }],
                }
            }

    node = {
        "name": "pelvis_ctrl",
        "source_type": "transform",
        "source_ref": {"provider_id": "maya:7001", "native_id": "|Character|pelvis_ctrl"},
        "attributes": {"worldMatrix[0]": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 14.743, 0, 0, 1]},
    }
    proxy = RigProxyHarness()._scene_proxy_for_rig_node(node)
    assert proxy["name"] == "pelvis_ctrl"
    assert proxy["source_transform"]["translation"] == [14.743, 0.0, 0.0]
    assert proxy["local_transform"]["translation"] == [14.743, 0.0, 0.0]


def test_shared_details_shows_linked_dcc_name_and_authoritative_channels():
    QApplication.instance() or QApplication([])

    class Viewport:
        def __init__(self):
            self._selected_scene_proxy = SceneProxyInstance(
                index=0,
                provider_id="maya:7001",
                native_id="|Character|pelvis_ctrl",
                name="pelvis_ctrl",
                source_transform={"translation": [14.743, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
                local_transform={"translation": [14.743, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
            )

        def _runtime_entity_for_proxy(self, _proxy):
            return None

        def selected_level_actor_proxies(self):
            return []

    panel = ActorDetailsPanel(Viewport())
    assert panel.name.text() == "pelvis_ctrl"
    assert panel.position[1][0].value() == 14.743
    assert panel.promote_source.isVisibleTo(panel)
    panel.deleteLater()


def test_shared_details_treats_converted_proxy_as_embedded_tc_content():
    QApplication.instance() or QApplication([])

    class Viewport:
        def __init__(self):
            self._selected_scene_proxy = SceneProxyInstance(
                index=0,
                provider_id="tech_connector",
                native_id="tc:node:pelvis_ctrl",
                name="pelvis_ctrl",
                source_transform={"translation": [0.0, 0.0, 0.0]},
                local_transform={"translation": [0.0, 0.0, 0.0]},
            )

        def _runtime_entity_for_proxy(self, _proxy):
            return None

        def selected_level_actor_proxies(self):
            return []

    panel = ActorDetailsPanel(Viewport())
    assert panel.title.text() == "TC-native object — embedded"
    assert "without a DCC bridge" in panel.participation.text()
    assert not panel.promote_source.isVisibleTo(panel)
    panel.deleteLater()
