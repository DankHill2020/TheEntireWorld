from tech_connector.game_engine.integration import cloud_model_parity_qualification_service as service
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import build_unreal_parity_scorecard
from tech_connector.services.authenticated_provider_service import ProviderAccountStatus


def test_cloud_preview_defaults_to_three_lanes_without_dispatch(monkeypatch, tmp_path):
    from types import SimpleNamespace

    loaded = []
    monkeypatch.setattr(
        service,
        "_load_cases",
        lambda path, _filters: loaded.append(path) or [
            SimpleNamespace(id="safe_case", prompt="Inspect this", expected_route="project_search")
        ],
    )
    monkeypatch.setattr(
        service,
        "_preview_case_without_execution",
        lambda *_args, **_kwargs: {
            "route": "project_search",
            "route_ok": True,
            "deterministic_action": "ProjectSearchProvider",
            "result_type": "",
            "target_paths": [],
            "evidence": "No host dispatch performed.",
        },
    )

    result = service.preview_cloud_model_prompt_parity(
        tmp_path / "preview", project_root=tmp_path, minimum_cases=1,
    )

    assert result["status"] == "ready"
    assert loaded and loaded[0].endswith("prompt_eval_cases_three_lanes.json")
    assert result["provider_contacted"] is False


def test_cloud_preview_redacts_secrets_and_bounds_payloads(monkeypatch, tmp_path):
    from types import SimpleNamespace

    secret = "sk-super-secret-value-123456789"
    monkeypatch.setattr(service, "_load_cases", lambda *_args: [
        SimpleNamespace(
            id="safe_case", prompt="Inspect this api_key=" + secret + (" x" * 20_000),
            expected_route="project_search",
        )
    ])
    monkeypatch.setattr(service, "_preview_case_without_execution", lambda *_args, **_kwargs: {
        "route": "project_search", "route_ok": True,
        "deterministic_action": "ProjectSearchProvider", "result_type": "",
        "target_paths": [], "evidence": "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
    })

    result = service.preview_cloud_model_prompt_parity(
        tmp_path / "preview", project_root=tmp_path, minimum_cases=1,
    )

    payload = result["cases"][0]["payload"]
    assert secret not in payload
    assert "abcdefghijklmnopqrstuvwxyz" not in payload
    assert "[REDACTED]" in payload
    assert result["cases"][0]["payload_bytes"] <= service.MAXIMUM_CLOUD_PAYLOAD_BYTES
    assert result["checks"]["all_payloads_bounded"] is True


def test_cloud_evidence_ranking_prefers_host_and_exact_ui_owner():
    rows = [
        {
            "path": "C:/depot/tools/houdini_tools/Rigging/rigging_host_adapter.py",
            "signature": "_control(name)",
            "source": "create a control",
            "start_line": 10,
        },
        {
            "path": "C:/depot/tools/maya_tools/Rigging/rigging_host_adapter.py",
            "signature": "_op_rig_create_control(payload)",
            "source": "create a Maya animator control",
            "start_line": 428,
        },
        {
            "path": "C:/depot/tools/tech_connector/benchmarks/results/run/workspace/pipeline.py",
            "signature": "filter_tools()",
            "source": "pipeline filter",
            "start_line": 1,
        },
        {
            "path": "C:/depot/tools/tech_connector/ui/pipeline_node_view.py",
            "signature": "_filtered_tool_symbols_for_context_menu(text)",
            "source": "filter the right click pipeline tool list",
            "start_line": 1462,
        },
    ]

    maya = service._rank_lightweight_rows(
        "What Maya functions create a control?",
        ["Maya", "control", "create_control"],
        rows,
    )
    pipeline = service._rank_lightweight_rows(
        "The pipeline node view right click tool filter is slow",
        ["pipeline", "node", "filter"],
        rows,
    )

    assert "maya_tools" in maya[0]["path"]
    assert pipeline[0]["path"].endswith("pipeline_node_view.py")


def test_cloud_evidence_direct_host_fallback_reads_current_source(tmp_path):
    source = tmp_path / "maya_tools" / "Rigging" / "adapter.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "def _op_rig_create_control(payload):\n"
        "    return payload\n",
        encoding="utf-8",
    )

    rows = service._direct_host_symbol_rows(
        "What Maya functions create a control?",
        ["rig_create_control"],
        tmp_path,
    )

    assert len(rows) == 1
    assert rows[0]["path"] == str(source.resolve())
    assert rows[0]["start_line"] == 1


def test_three_lane_route_regressions_are_resolved_without_execution():
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    cases = {
        "In Unreal, inspect BP_LesterPhoenix and list graphs, variables, components, and compile status. Do not edit.": "unreal_capability",
        "Plan how the mobile app should show Jobs and Output logs while reusing the existing desktop job/pipeline systems. Do not create code yet.": "target_discovery",
        "A user asks to move pelvis_ctrl, but the rig may not exist while the skeleton does. Explain the prerequisite approval flow the tool should follow.": "action_graph",
        "Improve documentation and error reporting quality so multi-step operations report files changed, validation, warnings, and rollback status. Propose the code path and tests.": "target_discovery",
    }

    for prompt, expected in cases.items():
        decision = classify_prompt_route(prompt, project_roots=["C:/depot/tools"])
        assert decision.route == expected
        assert decision.requires_execution is False


def test_cloud_model_context_boundary_rejects_paths_outside_authorized_root(tmp_path):
    root = tmp_path / "fixture"
    root.mkdir()
    allowed = root / "active.py"
    outside = tmp_path / "private" / "secret.py"

    assert service._external_context_references(
        f"File: `{allowed}`", [f"best:{allowed}"], root,
    ) == []
    blocked = service._external_context_references(
        f"File: `{outside}`", [f"best:{outside}"], root,
    )
    assert str(outside) in blocked


def test_cloud_model_parity_qualifies_connected_read_only_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(
        service, "provider_account_status",
        lambda *_args, **_kwargs: ProviderAccountStatus("openai", "codex", True, True, "Connected"),
    )
    monkeypatch.setattr(
        service, "query_account_provider",
        lambda _provider, _model, prompt, *_args, **_kwargs: (
            "**Evidence:** Grounded project facts and targets follow.\n" + prompt +
            "\n**Recommendation:** Use the validated target.\n**Validation:** Keep execution read-only."
        ),
    )

    result = service.qualify_cloud_model_prompt_parity(
        tmp_path / "qualification", project_root="C:/depot",
        cases_path="C:/depot/tools/tech_connector/scripts/prompt_eval_cases.json",
        approved_external_data_transfer=True,
    )

    assert result["status"] == "passed"
    assert result["metrics"]["case_count"] == 15
    assert result["metrics"]["passed_count"] == 15
    assert result["blockers"] == []
    assert result["failed_checks"] == []
    for artifact in result["receipt"]["artifacts"]:
        assert tmp_path in service.Path(artifact).parents
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    prompt = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "prompt_driven")
    gate = next(gate for gate in prompt["gates"] if gate["gate_id"] == "prompt.cloud_models")
    assert gate["status"] == "passed"
    assert prompt["score"] == 45


def test_cloud_model_parity_fails_closed_when_provider_is_disconnected(monkeypatch, tmp_path):
    monkeypatch.setattr(
        service, "provider_account_status",
        lambda *_args, **_kwargs: ProviderAccountStatus("openai", "codex", True, False, "Sign in required"),
    )

    result = service.qualify_cloud_model_prompt_parity(
        tmp_path / "qualification", project_root="C:/depot/tools",
    )

    assert result["status"] == "failed"
    assert "provider_not_connected" in result["blockers"]
    assert result["metrics"]["case_count"] == 0


def test_cloud_model_parity_requires_explicit_external_transfer_approval(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        service, "provider_account_status",
        lambda *_args, **_kwargs: ProviderAccountStatus("openai", "codex", True, True, "Connected"),
    )
    monkeypatch.setattr(service, "query_account_provider", lambda *_args, **_kwargs: calls.append(True))

    result = service.qualify_cloud_model_prompt_parity(
        tmp_path / "qualification", project_root="C:/depot/tools",
    )

    assert result["status"] == "failed"
    assert "external_transfer_not_approved" in result["blockers"]
    assert calls == []
    assert result["checks"]["external_transfer_explicitly_approved"] is False


def test_required_file_fact_is_grounded_by_a_validated_target_path():
    target = r"C:\depot\tools\tech_connector\app\main_window.py"

    assert service._required_facts_grounded(
        ["file"], f"Inspect `{target}` before changing the UI thread.", [target],
    ) is True
    assert service._required_facts_grounded(
        ["file"], "Inspect the likely owner before changing the UI thread.", [target],
    ) is False


def test_function_question_assessment_allows_intervening_host_name():
    usability, notes = service._assess_output(
        "Use create_joint_controls() in maya_tools/Rigging/create_rig_core.py.",
        "What Maya functions create a control?",
    )

    assert usability == "mixed"
    assert "answers_function_query" in notes


def test_cloud_model_preview_and_qualification_are_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    catalog = native_editor_operation_catalog()
    assert catalog["native.preview_cloud_model_parity"].mutates_project is False
    assert catalog["native.qualify_cloud_model_parity"].mutates_project is False
    assert native_editor_operation_from_text(
        "Preview the cloud model prompt payloads"
    ) == "native.preview_cloud_model_parity"
    assert native_editor_operation_from_text(
        "Run the cloud model parity qualification"
    ) == "native.qualify_cloud_model_parity"
