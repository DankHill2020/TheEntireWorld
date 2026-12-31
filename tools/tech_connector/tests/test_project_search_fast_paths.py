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


def test_short_domain_nouns_outweigh_generic_construction_verbs():
    score = project_search_service._function_location_score
    for noun, source in (("uv", "geometry"), ("lod", "mesh"), ("ik", "controls")):
        terms = ["build", noun, source]
        converter = {"name": f"create_{noun}_from_{source}", "kind": "function"}
        source_builder = {"name": f"build_{source}", "kind": "function"}
        assert score(converter, terms) > score(source_builder, terms)
        assert score(source_builder, ["build", source]) > score(converter, ["build", source])
        full = {"name": f"create_full_{noun}", "kind": "function"}
        helper = {"name": f"create_{noun}_preview", "kind": "function"}
        assert score(full, ["create", noun]) > score(helper, ["create", noun])


def test_temporary_workspaces_do_not_beat_the_project_source():
    for directory in ("acceptance", "qualification"):
        path = f"C:/project/.tech_connector/{directory}/trial/thing.py"
        assert not project_search_service._is_user_source_row({"path": path})
    assert project_search_service._is_user_source_row({"path": "C:/project/qualification/thing.py"})


def test_maya_window_search_checks_all_base_classes_and_ignores_body_mentions(monkeypatch):
    from tech_connector.knowledge import search
    from tech_connector.services import maya_window_search as windows

    path = "D:/show/maya_tools/ui/pose.py"
    candidates = [
        {"path": path, "name": "PoseWindow", "start_line": 1,
         "source": "class PoseWindow(\n    UndoSupport,\n    QtWidgets.QMainWindow,\n):\n    pass"},
        {"path": path, "name": "History", "start_line": 7,
         "source": "class History:\n    window = QtWidgets.QMainWindow()"},
    ]
    monkeypatch.setattr(search, "search_index_classes", lambda **kwargs: candidates)
    monkeypatch.setattr(search, "search_index_symbols", lambda *args, **kwargs: [])
    monkeypatch.setattr(windows.FileIndexService, "find_python_declaration_candidates",
                        lambda *args, **kwargs: [])
    rows = windows._maya_qt_ui_evidence_rows(project_roots=["D:/show"])
    assert [row["name"] for row in rows] == ["PoseWindow"]
    assert "QtWidgets.QMainWindow" in rows[0]["base_class"]
