from __future__ import annotations

from types import SimpleNamespace

import tech_connector.game_engine.integration.dcc_host_qualification_service as service


class _MultiSessionMayaBridge:
    info = SimpleNamespace(protocol="socket-json")

    def find_ports(self):
        return [7001, 7003]

    def session_info(self, *, port: int, timeout: float):
        return {
            "ok": True,
            "port": port,
            "pid": 1000 + port,
            "session_id": f"maya:{1000 + port}:untitled",
            "scene": "",
        }


def test_explicit_session_selection_overrides_saved_preference(monkeypatch) -> None:
    monkeypatch.setattr(service, "preferred_session_port", lambda _host: 7001)

    receipt = service.probe_dcc_host(
        "maya",
        bridge=_MultiSessionMayaBridge(),
        requested_ports=(7003,),
        install_recovery_verified=True,
    )

    assert receipt.status == "qualified"
    assert receipt.preferred_session_honored is None
    assert "preferred_session_readback" not in receipt.missing_gates
    assert receipt.responding_sessions[0]["port"] == 7003
