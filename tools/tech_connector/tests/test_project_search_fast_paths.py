from __future__ import annotations

from tech_connector.services import project_search_service


def test_exact_callers_prefers_indexed_definition_over_repository_scan(
    monkeypatch, tmp_path
):
    definition_path = tmp_path / "owner.py"
    definition_path.write_text(
        "def build_project_edit_agent_request(prompt):\n    return prompt\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        project_search_service,
        "_indexed_exact_symbol_definitions",
        lambda *_args, **_kwargs: [
            {
                "path": str(definition_path),
                "name": "build_project_edit_agent_request",
                "qualname": "build_project_edit_agent_request",
                "kind": "function",
                "signature": "build_project_edit_agent_request(prompt)",
                "start_line": 1,
                "source": definition_path.read_text(encoding="utf-8"),
            }
        ],
    )
    monkeypatch.setattr(
        project_search_service,
        "_find_exact_symbol_definitions",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("repository declaration scan should not run")
        ),
    )
    monkeypatch.setattr(
        project_search_service,
        "_find_symbol_callers",
        lambda *_args, **_kwargs: ["consumer.py:7 (in run)"],
    )

    answer = project_search_service.answer_exact_symbol_callers_question(
        "List callers of build_project_edit_agent_request.",
        project_roots=[str(tmp_path)],
    )

    assert "consumer.py:7" in answer
    assert "build_project_edit_agent_request(prompt)" in answer
