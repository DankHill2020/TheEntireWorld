from __future__ import annotations

from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge


def test_unreal_session_info_has_stable_exact_identity(monkeypatch) -> None:
    bridge = UnrealBridge(forced_port=12347)
    monkeypatch.setattr(
        bridge,
        "health_check",
        lambda **_kwargs: {
            "connected": True,
            "python_available": True,
            "engine_version": "5.8.4",
            "project_dir": "C:/Projects/Qualification.uproject",
            "project_name": "Qualification",
            "loaded_level": "/Game/Maps/Test",
        },
    )

    first = bridge.session_info(port=12347)
    second = bridge.session_info(port=12347)

    assert first["ok"] is True
    assert first["session_id"] == second["session_id"]
    assert first["session_id"].endswith(":12347")
    assert first["scene"] == "/Game/Maps/Test"
