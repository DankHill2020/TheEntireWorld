"""Regression checks for repeated first-pass release evidence."""

from tech_connector.benchmarks.code_agent.release_regression_gate import (
    CaseFloor,
    evaluate_regression_gate,
)


def _run(case_id: str, passed: int, *, eligible: bool = True) -> dict:
    return {
        "case_id": case_id,
        "eligible": eligible,
        "wall_seconds": float(passed),
        "score": {"assertions_passed": passed, "assertions_total": 11},
    }


def test_gate_reports_worst_and_median_across_three_runs() -> None:
    results = evaluate_regression_gate(
        [_run("case", value) for value in (11, 10, 11)],
        floors={"case": CaseFloor(10, 11, True)},
    )

    assert results[0].passed
    assert results[0].worst_assertions == 10
    assert results[0].median_assertions == 11
    assert results[0].worst_wall_seconds == 11
    assert results[0].median_wall_seconds == 11


def test_gate_rejects_single_good_sample() -> None:
    result = evaluate_regression_gate(
        [_run("case", 11)],
        floors={"case": CaseFloor(11, 11, True)},
    )[0]

    assert not result.passed
    assert "requires 3 repetitions" in result.violations[0]


def test_gate_rejects_assertion_or_eligibility_regression() -> None:
    result = evaluate_regression_gate(
        [
            _run("case", 11),
            _run("case", 9),
            _run("case", 11, eligible=False),
        ],
        floors={"case": CaseFloor(10, 11, True)},
    )[0]

    assert not result.passed
    assert any("below floor" in value for value in result.violations)
    assert any("all are required" in value for value in result.violations)


def test_gate_rejects_worst_case_latency_above_bound() -> None:
    rows = [_run("case", 11) for _ in range(3)]
    rows[2]["wall_seconds"] = 421.0

    result = evaluate_regression_gate(
        rows,
        floors={"case": CaseFloor(11, 11, True)},
    )[0]

    assert not result.passed
    assert any("worst wall time" in value for value in result.violations)
