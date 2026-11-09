from __future__ import annotations

from tech_connector.game_engine.runtime.tc_player_build_service import (
    SUPPORTED_RUNTIME_GRAPH_OPERATIONS,
    _graph_arguments,
)
from tech_connector.game_engine.authoring.engine_graph_program_service import graph_operation_definition
from tech_connector.game_engine.runtime.graph_execution_service import (
    GraphExecutionContext,
    create_default_graph_operation_registry,
)


def test_ragdoll_operations_are_packaged_runtime_operations() -> None:
    assert "character.ragdoll" in SUPPORTED_RUNTIME_GRAPH_OPERATIONS
    assert "character.recover" in SUPPORTED_RUNTIME_GRAPH_OPERATIONS


def test_ragdoll_graph_arguments_have_stable_authoring_defaults() -> None:
    assert _graph_arguments("character.ragdoll", {"inputs": {}}) == ["", "", "", ""]
    assert _graph_arguments("character.recover", {"inputs": {}}) == ["", "", "", "", "", ""]
    assert _graph_arguments(
        "character.ragdoll",
        {
            "inputs": {
                "target": {"literal": "Player"},
                "skeleton": {"literal": "HeroSkeleton"},
                "blend_seconds": {"literal": 0.2},
                "muscle_strength": {"literal": 0.15},
            }
        },
    ) == ["Player", "HeroSkeleton", 0.2, 0.15]
    assert _graph_arguments(
        "character.recover",
        {
            "inputs": {
                "target": {"literal": "Player"},
                "skeleton": {"literal": "HeroSkeleton"},
                "recovery_seconds": {"literal": 0.3},
                "get_up_seconds": {"literal": 0.5},
                "face_up_clip": {"literal": "GetUpBack"},
                "face_down_clip": {"literal": "GetUpFront"},
            }
        },
    ) == ["Player", "HeroSkeleton", 0.3, 0.5, "GetUpBack", "GetUpFront"]


def test_ragdoll_nodes_are_discoverable_and_previewable() -> None:
    enter_definition = graph_operation_definition("character.ragdoll")
    recover_definition = graph_operation_definition("character.recover")
    assert enter_definition is not None and enter_definition.display_name == "Enter Ragdoll"
    assert recover_definition is not None and recover_definition.display_name == "Recover From Ragdoll"
    registry = create_default_graph_operation_registry()
    context = GraphExecutionContext(actors={"Player": {"position": (0.0, 1.0, 0.0)}})
    registry.resolve("character.ragdoll")(
        context=context, target="Player", skeleton="HeroSkeleton", blend_seconds=0.2, muscle_strength=0.1,
    )
    assert context.metadata["ragdolls"]["HeroSkeleton"]["movement_locked"] is True
    registry.resolve("character.recover")(
        context=context, target="Player", skeleton="HeroSkeleton", recovery_seconds=0.3, get_up_seconds=0.5,
        face_up_clip="GetUpBack", face_down_clip="GetUpFront",
    )
    assert context.metadata["ragdolls"]["HeroSkeleton"]["phase"] == "recovering"
    assert context.metadata["ragdolls"]["HeroSkeleton"]["face_up_clip"] == "GetUpBack"
