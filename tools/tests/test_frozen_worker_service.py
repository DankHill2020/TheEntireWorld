from __future__ import annotations

import sys
from types import ModuleType

import pytest

from tech_connector.services.frozen_worker_service import (
    module_worker_command,
    parse_frozen_worker_request,
    run_requested_frozen_worker,
)


MODULE = "tech_connector.knowledge.build_knowledge_index_v2"


def test_development_worker_uses_python_module_invocation():
    assert module_worker_command(
        MODULE,
        ["--root", "C:/project"],
        executable="python.exe",
        frozen=False,
    ) == [
        "python.exe", "-X", "faulthandler", "-u", "-m", MODULE,
        "--root", "C:/project",
    ]


def test_frozen_worker_uses_explicit_dispatch_instead_of_python_flags():
    assert module_worker_command(
        MODULE,
        ["--no-graph"],
        executable="TechConnector.exe",
        frozen=True,
    ) == [
        "TechConnector.exe", "--tech-connector-worker", MODULE, "--", "--no-graph",
    ]


def test_frozen_worker_parser_rejects_unapproved_modules():
    with pytest.raises(ValueError, match="unsupported"):
        parse_frozen_worker_request(
            ["--tech-connector-worker", "arbitrary.module", "--"],
            frozen=True,
        )


def test_frozen_worker_dispatch_calls_module_main(monkeypatch):
    received = []
    fake = ModuleType(MODULE)
    fake.main = lambda args: received.append(args) or 0
    monkeypatch.setitem(sys.modules, MODULE, fake)
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    code = run_requested_frozen_worker([
        "--tech-connector-worker", MODULE, "--", "--root", "C:/project",
    ])

    assert code == 0
    assert received == [["--root", "C:/project"]]
