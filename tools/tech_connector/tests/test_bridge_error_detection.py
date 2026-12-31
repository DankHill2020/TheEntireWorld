from __future__ import annotations

import json

from tech_connector.bridges.error_detection import bridge_output_has_error


def test_completed_batch_report_is_not_failed_by_nested_error_field() -> None:
    report = {
        "passed": 2,
        "total": 2,
        "rows": [
            {"name": "first", "ok": True},
            {"name": "recovery", "ok": True, "detail": {"error_was_recovered": True}},
        ],
    }

    assert bridge_output_has_error(json.dumps(report)) is False


def test_incomplete_batch_report_is_an_error() -> None:
    assert bridge_output_has_error(json.dumps({"passed": 1, "total": 2})) is True


def test_explicit_structured_ok_takes_precedence_over_diagnostic_wording() -> None:
    assert bridge_output_has_error({"ok": True, "message": "Recovered from expected failure"}) is False
    assert bridge_output_has_error({"ok": False, "message": "No traceback text needed"}) is True
