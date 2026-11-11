from __future__ import annotations

from pathlib import Path

from tech_connector.services.function_consolidation_service import (
    build_function_consolidation_context,
    looks_like_function_consolidation_request,
)
from tech_connector.services.project_search_service import detect_project_search_mode
from tech_connector.services.code_intelligence_service import render_code_intelligence_packet


def test_consolidation_prompt_has_a_dedicated_reasoning_lane() -> None:
    prompt = "Find similar or identical functions, replace all usages with the canonical helper, and clear out the duplicates."
    assert looks_like_function_consolidation_request(prompt)
    assert detect_project_search_mode(prompt) == "function_consolidation"


def test_context_reports_exact_bodies_callers_and_safe_removal_sequence(tmp_path: Path) -> None:
    (tmp_path / "canonical.py").write_text(
        '''\
def normalize_name(value: str) -> str:
    """Normalize a name."""
    return value.strip().casefold()
''',
        encoding="utf-8",
    )
    (tmp_path / "legacy.py").write_text(
        '''\
def clean_label(label):
    return label.strip().casefold()
''',
        encoding="utf-8",
    )
    (tmp_path / "consumer.py").write_text(
        '''\
from canonical import normalize_name
from legacy import clean_label

def use_both(value):
    return normalize_name(value), clean_label(value)
''',
        encoding="utf-8",
    )

    context = build_function_consolidation_context([tmp_path])

    assert "Structurally identical callable groups:" in context
    assert "`normalize_name`" in context
    assert "`clean_label`" in context
    assert "consumer.py" in context
    assert "import:" in context
    assert "unambiguous calls/imports/references:" in context
    assert "Replace imports, direct calls, qualified calls, tests, registrations" in context
    assert "Do not delete when dynamic or external references remain unverified" in context


def test_context_demotes_near_matches_to_review_candidates(tmp_path: Path) -> None:
    (tmp_path / "helpers.py").write_text(
        '''\
def clamp_low(value, minimum):
    return max(value, minimum)

def clamp_high(value, maximum):
    return min(value, maximum)
''',
        encoding="utf-8",
    )

    context = build_function_consolidation_context([tmp_path])

    assert "Similar callable review candidates:" in context
    assert "Treat similar bodies as review candidates, not proof of behavioral equivalence" in context


def test_keyword_only_callable_is_indexed_without_a_positional_argument(tmp_path: Path) -> None:
    (tmp_path / "options.py").write_text(
        "def configure(*, enabled=True):\n    return enabled\n",
        encoding="utf-8",
    )

    context = build_function_consolidation_context([tmp_path])

    assert "Indexed callables: 1" in context


def test_render_keeps_similar_candidate_evidence_for_consolidation_prompts() -> None:
    context = "Function consolidation evidence:\n" + ("evidence\n" * 800) + "Similar callable review candidates:\n- candidate"
    rendered = render_code_intelligence_packet({
        "mode": "function_consolidation",
        "scope": "project",
        "project_context": context,
    })
    assert "Similar callable review candidates:" in rendered
