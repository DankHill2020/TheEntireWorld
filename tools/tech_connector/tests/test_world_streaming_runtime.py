from tech_connector.game_engine.runtime.world_streaming_runtime_service import (
    StreamingSource,
    WorldStreamingRuntime,
)


def test_editor_world_streaming_matches_native_data_layer_and_hlod_states():
    runtime = WorldStreamingRuntime.from_manifest({
        "budgets": {
            "maximum_loaded_cells": 1,
            "memory_mb": 8,
            "maximum_requests": 1,
            "unload_hysteresis_frames": 0,
            "preload_seconds": 0,
        },
        "data_layers": [{"id": "Gameplay", "state": "loaded"}],
        "cells": [{
            "id": "Near", "bounds": [-1, -1, 1, 1], "memory_mb": 4,
            "members": [{"asset_id": "Actor"}], "data_layers": ["Gameplay"],
            "hlod_entity": "__HLOD__Near",
        }],
    })
    source = StreamingSource("Player", (0, 0), 5, priority=100)
    loaded = runtime.tick([source])
    assert loaded.loaded == ("Near",)
    assert loaded.resident == ("Near",)
    assert loaded.active == ()
    assert loaded.hlod_visible == ()

    runtime.set_data_layer_state("Gameplay", "activated")
    activated = runtime.tick([source])
    assert activated.activated == ("Near",)
    assert activated.active == ("Near",)

    runtime.set_data_layer_state("Gameplay", "unloaded")
    unloaded = runtime.tick([source])
    assert unloaded.unloaded == ("Near",)
    assert unloaded.deactivated == ("Near",)
    assert unloaded.hlod_visible == ()
    assert runtime.diagnostics()["data_layers"] == {"Gameplay": "unloaded"}


def test_editor_world_streaming_preserves_source_priority_and_motion_prediction():
    runtime = WorldStreamingRuntime.from_manifest({
        "budgets": {"maximum_loaded_cells": 1, "memory_mb": 8, "maximum_requests": 1,
                    "preload_seconds": 1},
        "cells": [
            {"id": "Near", "bounds": [0, -1, 1, 1], "memory_mb": 4},
            {"id": "Priority", "bounds": [10, -1, 11, 1], "memory_mb": 4},
        ],
    })
    receipt = runtime.tick([
        StreamingSource("Player", (0, 0), 2, priority=0),
        StreamingSource("Cinematic", (0, 0), 1, priority=10, velocity=(10, 0)),
    ])
    assert receipt.loaded == ("Priority",)
    assert receipt.resident == ("Priority",)
    assert receipt.dropped_requests == 1


def test_hysteresis_never_spends_the_incoming_cell_budget():
    from tech_connector.game_engine.runtime.world_streaming_runtime_service import StreamingCellState
    for count, memory in [(1, 16), (3, 4)]:
        runtime = WorldStreamingRuntime([
            StreamingCellState("old", (0, 0, 1, 1), 4),
            StreamingCellState("incoming", (5, 0, 6, 1), 4),
        ], maximum_loaded_cells=count, memory_mb=memory, unload_hysteresis_frames=8)
        assert runtime.tick([StreamingSource("player", (.5, .5), 0)]).resident == ("old",)
        result = runtime.tick([StreamingSource("player", (5.5, .5), 0)])
        assert result.resident == ("incoming",) and result.unloaded == ("old",)
        assert result.memory_mb == 4
