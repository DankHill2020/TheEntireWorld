from __future__ import annotations

import threading
from types import SimpleNamespace

import tech_connector.game_engine.integration.dcc_release_qualification_runner as runner


def test_public_dcc_api_exposes_durable_release_readiness() -> None:
    from tech_connector.api import DccAPINamespace

    report = DccAPINamespace(object()).release_readiness("maya")

    assert report["schema"] == "tech_connector.dcc_release_readiness.v1"
    assert report["summary"]["host_count"] == 1
    assert [row["host"] for row in report["hosts"]] == ["maya"]


def test_release_runner_passes_supported_cancellation_token(monkeypatch, tmp_path) -> None:
    host_receipt = SimpleNamespace(
        responding_sessions=({"port": 7021},),
        to_dict=lambda: {"host": "blender", "status": "qualified"},
    )
    workflow_receipt = SimpleNamespace(
        status="verified",
        to_dict=lambda: {"status": "verified"},
    )
    received: dict[str, object] = {}

    monkeypatch.setattr(runner, "bridge_for_host", lambda _host: object())
    monkeypatch.setattr(runner, "probe_dcc_host", lambda *_args, **_kwargs: host_receipt)
    monkeypatch.setattr(runner, "store_qualification_receipt", lambda _receipt: None)
    monkeypatch.setattr(
        runner, "qualify_dcc_source_parity",
        lambda *_args, **_kwargs: {"status": "qualified"},
    )
    monkeypatch.setattr(runner, "store_source_parity_receipt", lambda _receipt: None)
    monkeypatch.setattr(runner, "store_workflow_receipt", lambda _receipt: None)
    monkeypatch.setattr(runner, "qualification_ledger", lambda: {"receipts": {}})
    monkeypatch.setattr(runner, "source_parity_ledger", lambda: {"receipts": {}})
    monkeypatch.setattr(runner, "workflow_receipt_ledger", lambda: {"receipts": {}})
    monkeypatch.setattr(
        runner, "audit_dcc_release_readiness",
        lambda **_kwargs: {"hosts": [{"host": "blender", "status": "release_ready"}]},
    )

    def execute(*_args, **kwargs):
        received.update(kwargs)
        return workflow_receipt

    monkeypatch.setattr(runner, "execute_dcc_workflow", execute)
    cancellation = threading.Event()

    result = runner.qualify_dcc_release_host(
        "blender",
        workspace=tmp_path,
        session_port=7021,
        confirm_mutating=True,
        cancellation_event=cancellation,
    )

    assert result["status"] == "release_ready"
    assert received["cancel_token"] is cancellation
    assert "cancellation_event" not in received
