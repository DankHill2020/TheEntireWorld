from __future__ import annotations

from tech_connector.scripts.run_prompt_route_plan_eval import DEFAULT_FIXTURE
from tech_connector.services.prompt.prompt_route_eval_service import (
    evaluate_prompt_route_cases,
    load_prompt_route_eval_cases,
)


def test_default_prompt_route_fixture_is_checked_in_and_qualified() -> None:
    assert DEFAULT_FIXTURE.is_file()
    cases = load_prompt_route_eval_cases(DEFAULT_FIXTURE)
    assert cases
    report = evaluate_prompt_route_cases(
        cases,
        project_roots=[str(DEFAULT_FIXTURE.parents[2])],
        warmup_classifier=True,
    )
    assert report.failed == 0
    assert report.accuracy == 1.0
