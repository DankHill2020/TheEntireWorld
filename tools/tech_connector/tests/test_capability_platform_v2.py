from __future__ import annotations

from base64 import b64encode
from dataclasses import replace
from pathlib import Path
import zipfile
import sqlite3

import pytest

from tech_connector.services.capability_platform import (
    CanonicalCapabilityRegistry,
    CapabilityCompileError,
    CapabilityConfigurationComposer,
    CapabilityDependency,
    CapabilityPackageManager,
    CapabilityPlatform,
    CapabilityPort,
    CapabilityPromotionLedger,
    CapabilitySpec,
    CreatorIdentity,
    RevocationRegistry,
    UsageLedger,
    benchmark_program,
    is_indexable_source,
)
from tech_connector.services.capability_platform.package import generate_signing_keypair
from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
from reasoning_runtime.engine.request_context import RequestContext


def _add_spec() -> CapabilitySpec:
    return CapabilitySpec(
        id="math.add", name="Add", entrypoint="tests.fake:add",
        inputs=(CapabilityPort("left", "number"), CapabilityPort("right", "number")),
        outputs=(CapabilityPort("value", "number"),), effects=("read",), tags=("math",),
    )


def test_spec_is_stable_and_versioned() -> None:
    spec = _add_spec()
    assert spec.schema == "tech_connector.capability.v2"
    assert spec.digest == CapabilitySpec.from_dict(spec.to_dict()).digest
    with pytest.raises(ValueError, match="semantic version"):
        replace(spec, version="latest")


def test_registry_filters_environment_noise_and_tracks_dependencies(tmp_path: Path) -> None:
    registry = CanonicalCapabilityRegistry(tmp_path / "registry.sqlite3")
    base = _add_spec()
    dependent = CapabilitySpec(
        id="math.double", name="Double", entrypoint="tests.fake:double",
        inputs=(CapabilityPort("value", "number"),),
        outputs=(CapabilityPort("value", "number"),),
        dependencies=(CapabilityDependency("math.add"),), effects=("read",),
    )
    assert registry.upsert(base)
    assert registry.upsert(dependent)
    assert registry.get("math.add") == base
    assert registry.dependents("math.add") == ["math.double"]
    assert not is_indexable_source(r"C:\repo\.venv\Lib\site-packages\noise.py")
    assert is_indexable_source(r"C:\repo\tech_connector\feature.py")


def test_program_compiles_and_executes_with_output_references(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path)
    add = _add_spec()
    double = CapabilitySpec(
        id="math.double", name="Double", entrypoint="tests.fake:double",
        inputs=(CapabilityPort("value", "number"),),
        outputs=(CapabilityPort("value", "number"),), effects=("read",),
    )
    platform.registry.upsert(add)
    platform.registry.upsert(double)
    platform.bind("math.add", lambda left, right: left + right)
    platform.bind("math.double", lambda value: value * 2)
    receipt = platform.execute({
        "id": "sum-and-double",
        "steps": [
            {"id": "sum", "capability_id": "math.add", "arguments": {"left": 2, "right": 3}},
            {"id": "double", "capability_id": "math.double",
             "depends_on": ["sum"], "arguments": {"value": "$steps.sum.value"}},
        ],
    })
    assert receipt.status == "completed"
    assert receipt.results[-1]["outputs"] == {"value": 10}


def test_compiler_rejects_missing_capabilities_and_cycles(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path)
    with pytest.raises(CapabilityCompileError, match="Unknown capability"):
        platform.compile({"id": "bad", "steps": [{"id": "x", "capability_id": "missing"}]})
    with pytest.raises(CapabilityCompileError, match="cycle"):
        platform.compile({"id": "cycle", "steps": [
            {"id": "a", "capability_id": "missing", "depends_on": ["b"]},
            {"id": "b", "capability_id": "missing", "depends_on": ["a"]},
        ]})


def test_mutation_requires_approval(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path)
    spec = CapabilitySpec(
        id="file.write", name="Write", entrypoint="tests.fake:write",
        inputs=(CapabilityPort("content", "string"),), effects=("filesystem_write",),
        permissions=("workspace.write",),
    )
    platform.registry.upsert(spec)
    platform.bind(spec.id, lambda content: content)
    receipt = platform.execute({"id": "write", "steps": [
        {"id": "write", "capability_id": spec.id, "arguments": {"content": "safe"}}
    ]})
    assert receipt.status == "approval_required"


def test_runtime_fails_closed_on_preconditions_and_validators(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path)
    spec = replace(_add_spec(), preconditions=("selection_is_current",), validators=("sum_is_positive",))
    platform.registry.upsert(spec)
    platform.bind(spec.id, lambda left, right: left + right)
    program = {"id": "checked", "steps": [
        {"id": "sum", "capability_id": spec.id, "arguments": {"left": 2, "right": 3}}
    ]}
    assert platform.execute(program).status == "precondition_failed"
    platform.bind_precondition("selection_is_current", lambda values: values["left"] == 2)
    assert platform.execute(program).status == "validation_failed"
    platform.bind_validator("sum_is_positive", lambda values: values["value"] > 0)
    assert platform.execute(program).status == "completed"


def test_target_lock_blocks_wrong_file_and_timeline_records_result(tmp_path: Path) -> None:
    from tech_connector.services.capability_platform import target_lock_fingerprint

    platform = CapabilityPlatform(tmp_path / "state")
    platform.registry.upsert(_add_spec())
    platform.bind("math.add", lambda left, right: left + right)
    locked = target_lock_fingerprint({"file": "expected.py", "symbol": "build"})
    program = {
        "id": "locked", "metadata": {"target_lock": locked},
        "steps": [{"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}],
    }
    receipt = platform.execute(program, context={"target": {"file": "other.py", "symbol": "build"}})
    assert receipt.status == "target_changed"
    assert platform.timeline.events(program_id="locked")[-1]["status"] == "target_changed"


def test_runtime_surfaces_native_undo_tokens(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path / "state")
    platform.registry.upsert(_add_spec())
    platform.bind("math.add", lambda left, right: {"value": left + right, "undo_token": "undo-123"})
    receipt = platform.execute({
        "id": "undoable", "steps": [
            {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}
        ],
    })
    assert receipt.undo == ({"step_id": "sum", "capability_id": "math.add", "token": "undo-123"},)
    health = platform.health()
    assert health["registered_capabilities"] == 1
    assert health["completed"] == 1
    assert health["success_rate"] == 1.0


def test_promotion_is_fail_closed_and_resumable(tmp_path: Path) -> None:
    registry = CanonicalCapabilityRegistry(tmp_path / "registry.sqlite3")
    ledger = CapabilityPromotionLedger(tmp_path / "promotions.json")
    staged = ledger.stage(_add_spec(), {"prompt": "add two values"})
    with pytest.raises(ValueError, match="failing receipt"):
        ledger.record_validation(staged.candidate_id, {"ok": False})
    validated = ledger.record_validation(staged.candidate_id, {"ok": True, "tests": 4})
    with pytest.raises(PermissionError):
        ledger.approve_and_promote(staged.candidate_id, "wrong", registry)
    promoted = ledger.approve_and_promote(staged.candidate_id, validated.approval_token, registry)
    assert promoted.state == "promoted"
    assert promoted.original_request["prompt"] == "add two values"
    assert ledger.resumable_request(staged.candidate_id)["prompt"] == "add two values"
    assert registry.get("math.add") is not None


def test_signed_package_detects_tampering_and_revocation(tmp_path: Path) -> None:
    manager = CapabilityPackageManager()
    private_key, public_key = generate_signing_keypair()
    creator = CreatorIdentity("creator-1", "Creator", b64encode(public_key).decode("ascii"))
    package = manager.create(
        tmp_path / "math.tccap", package_id="creator.math", version="1.0.0",
        creator=creator, private_key=private_key, specs=[_add_spec()], license_id="MIT",
        compensation_hook="https://example.invalid/creator-1",
    )
    inspection = manager.inspect(package)
    assert inspection.trusted
    assert manager.load_specs(package)[0].id == "math.add"
    receipt = manager.usage_receipt(inspection, "math.add", "event-1")
    assert receipt.creator_id == "creator-1"
    import hashlib
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    assert not manager.inspect(package, revoked_digests=[digest]).trusted

    tampered = tmp_path / "tampered.tccap"
    tampered.write_bytes(package.read_bytes())
    with zipfile.ZipFile(tampered, "a") as archive:
        archive.writestr("unexpected.py", "raise RuntimeError()")
    assert not manager.inspect(tampered).trusted
    compatible, errors = manager.compatible(inspection, {"tech_connector": "2.1.0"})
    assert compatible and not errors


def test_revocation_and_usage_ledgers_are_durable_and_idempotent(tmp_path: Path) -> None:
    revocations = RevocationRegistry(tmp_path / "revocations.json")
    revocations.revoke("abc123", reason="compromised key", authority="tech-connector")
    assert revocations.is_revoked("abc123")
    assert RevocationRegistry(tmp_path / "revocations.json").digests() == ("abc123",)

    manager = CapabilityPackageManager()
    private_key, public_key = generate_signing_keypair()
    creator = CreatorIdentity("creator-1", "Creator", b64encode(public_key).decode("ascii"))
    package = manager.create(
        tmp_path / "usage.tccap", package_id="creator.usage", version="1.0.0",
        creator=creator, private_key=private_key, specs=[_add_spec()], license_id="MIT",
        compensation_hook="creator://creator-1",
    )
    usage = UsageLedger(tmp_path / "usage.json")
    callbacks = []
    receipt = manager.usage_receipt(manager.inspect(package), "math.add", "event-1")
    usage.record(receipt, callbacks.append)
    usage.record(receipt, callbacks.append)
    assert usage.creator_usage("creator-1") == 1
    assert callbacks == [receipt]


def test_prompt_dispatch_uses_deterministic_program_route(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path / "state")
    platform.registry.upsert(_add_spec())
    platform.bind("math.add", lambda left, right: left + right)
    progress = []
    result = PromptDispatchService().dispatch(
        {"route": "chat", "execution_route": "llm.chat"},
        RequestContext(
            text="Add these values",
            project_roots=(str(tmp_path),),
            extras={
                "capability_platform": platform,
                "capability_program": {"id": "add", "steps": [
                    {"id": "sum", "capability_id": "math.add", "arguments": {"left": 4, "right": 5}}
                ]},
            },
        ),
        progress.append,
    )
    assert result.metadata["engine_path"] == "capability_platform"
    assert result.metadata["capability_receipt"]["results"][0]["outputs"]["value"] == 9
    assert result.metadata["capability_experience"]["headline"] == "Add"
    assert [event.stage for event in progress].count("capability_step") == 2


def test_prompt_dispatch_can_return_context_rich_preview(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path / "state")
    mutating = replace(_add_spec(), effects=("project_write",), permissions=("project.write",))
    platform.registry.upsert(mutating)
    result = PromptDispatchService().dispatch(
        {"route": "chat", "execution_route": "llm.chat"},
        RequestContext(
            text="Do this here", project_roots=(str(tmp_path),),
            extras={
                "capability_platform": platform,
                "capability_preview_only": True,
                "active_application": "Maya",
                "active_file": "setup_hik.py",
                "active_symbol": "set_t_pose_quadruped",
                "active_target_lock": {"file": "setup_hik.py", "symbol": "set_t_pose_quadruped"},
                "capability_program": {"id": "preview", "steps": [
                    {"id": "sum", "capability_id": "math.add", "arguments": {"left": 4, "right": 5}}
                ]},
            },
        ), lambda _event: None,
    )
    card = result.metadata["capability_experience"]
    assert result.action == "answer"
    assert card["requires_approval"]
    assert card["apply_label"] == "Review & Apply"
    assert {chip["kind"] for chip in card["context_chips"]} >= {"application", "project", "file", "symbol"}
    assert card["target_lock"]
    from tech_connector.services.interaction_quality_service import render_structured_interaction_summary
    summary = render_structured_interaction_summary(result.metadata)
    assert "Capability Preview" in summary
    assert "Target lock: active" in summary


def test_prompt_dispatch_turns_missing_capability_into_recovery_choices(tmp_path: Path) -> None:
    result = PromptDispatchService().dispatch(
        {"route": "chat", "execution_route": "llm.chat"},
        RequestContext(
            text="Do the missing thing", project_roots=(str(tmp_path),),
            extras={
                "capability_platform": CapabilityPlatform(tmp_path / "state"),
                "capability_program": {"id": "missing", "steps": [
                    {"id": "missing", "capability_id": "not.installed", "arguments": {}}
                ]},
            },
        ), lambda _event: None,
    )
    assert result.action == "clarify"
    assert result.metadata["result_type"] == "capability_acquisition_required"
    assert [item["action"] for item in result.metadata["recovery_options"]] == [
        "choose_capability", "acquire_capability", "cancel",
    ]


def test_project_registry_migration_excludes_environment_noise(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(legacy) as connection:
        connection.execute("""CREATE TABLE capabilities(
            name TEXT, app TEXT, inputs_json TEXT, outputs_json TEXT, requires_json TEXT,
            risk TEXT, source_file TEXT, docstring TEXT, tags_json TEXT)""")
        connection.executemany(
            "INSERT INTO capabilities VALUES(?,?,?,?,?,?,?,?,?)",
            [
                ("create_actor", "Unreal", '[{"name":"name","type":"string"}]', '[]', '[]',
                 "medium", r"C:\repo\tech_connector\actor.py", "Create an actor", '["actor"]'),
                ("vendor_helper", "General", '[]', '[]', '[]', "low",
                 r"C:\repo\.venv\Lib\site-packages\vendor.py", "Noise", '[]'),
            ],
        )
    registry = CanonicalCapabilityRegistry(tmp_path / "canonical.sqlite3")
    report = registry.migrate_project_sqlite(legacy)
    assert report.imported == 1
    assert report.skipped_noise == 1
    migrated = registry.search("create_actor")
    assert migrated[0].permissions == ("workspace.write",)
    assert migrated[0].compatibility.hosts == ("unreal",)


def test_capability_benchmark_tracks_latency_and_peak_memory(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path / "state")
    platform.registry.upsert(_add_spec())
    platform.bind("math.add", lambda left, right: left + right)
    result = benchmark_program(platform, {
        "id": "benchmark", "steps": [
            {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}
        ],
    }, iterations=25)
    assert result.completed == 25
    assert result.failed == 0
    assert result.p95_ms < 100
    assert result.peak_memory_bytes < 5_000_000


def test_registry_resolves_semver_and_compiler_enforces_dependencies(tmp_path: Path) -> None:
    registry = CanonicalCapabilityRegistry(tmp_path / "registry.sqlite3")
    registry.upsert(replace(_add_spec(), version="1.2.0"))
    registry.upsert(replace(_add_spec(), version="1.10.0"))
    assert registry.get("math.add").version == "1.10.0"
    assert registry.get("math.add", "^1.3.0").version == "1.10.0"
    consumer = CapabilitySpec(
        id="math.consumer", name="Consumer", entrypoint="tests.fake:consume",
        dependencies=(CapabilityDependency("missing.required", ">=2.0.0"),), effects=("read",),
    )
    registry.upsert(consumer)
    composer = CapabilityConfigurationComposer(registry)
    with pytest.raises(CapabilityCompileError, match="Unsatisfied dependencies"):
        composer.compile("consumer", [{"capability_id": "math.consumer"}])


def test_configuration_composer_requires_unambiguous_capabilities(tmp_path: Path) -> None:
    registry = CanonicalCapabilityRegistry(tmp_path / "registry.sqlite3")
    registry.upsert(_add_spec())
    composer = CapabilityConfigurationComposer(registry)
    program = composer.compose("configured", [{"name": "Add", "inputs": {"left": 1, "right": 2}}])
    assert program.steps[0].capability_id == "math.add"
    with pytest.raises(CapabilityCompileError, match="0 candidates"):
        composer.compose("missing", [{"name": "does-not-exist"}])


def test_public_api_registers_searches_and_compiles(tmp_path: Path) -> None:
    from tech_connector import api

    state = tmp_path / "api-state"
    registered = api.register_capability_spec(_add_spec().to_dict(), state_directory=state)
    assert registered["ok"]
    assert api.search_capabilities("math.add", state_directory=state)[0]["id"] == "math.add"
    compiled = api.compile_capability_program({
        "id": "api-program", "steps": [
            {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}
        ],
    }, state_directory=state)
    assert compiled["capability_ids"] == ["math.add"]
    assert not compiled["requires_approval"]
    preview = api.preview_capability_program({
        "id": "api-preview", "steps": [
            {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}
        ],
    }, context={"application": "Editor", "target": {"file": "active.py"}}, state_directory=state)
    assert preview["headline"] == "Add"
    assert preview["target_lock"]


def test_legacy_workflow_composer_never_generates_missing_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    from tech_connector.project_analysis import workflow_composer

    monkeypatch.setattr(workflow_composer, "find_capabilities", lambda *args, **kwargs: [])
    with pytest.raises(CapabilityCompileError, match="explicitly promote"):
        workflow_composer.WorkflowComposer().compose("Missing", ["not_registered"])


def test_existing_native_and_dcc_catalogs_bootstrap_into_canonical_registry(tmp_path: Path) -> None:
    platform = CapabilityPlatform(tmp_path / "bootstrap")
    report = platform.bootstrap_existing_catalogs(hosts=("maya", "unreal"))
    assert report.native_operations > 500
    assert report.dcc_operations > 100
    assert platform.registry.get("native.create_gameplay_class") is not None
    maya = platform.registry.search("Maya List Joints", category="dcc_operation", limit=5)
    assert any(spec.compatibility.hosts == ("maya",) for spec in maya)
    from tech_connector import api
    api_report = api.bootstrap_capability_catalogs(hosts=["maya"], state_directory=tmp_path / "api-bootstrap")
    assert api_report["native_operations"] == report.native_operations
    assert api_report["dcc_operations"] > 0
    suggestions = api.discover_capabilities(
        "list joints", host="maya", state_directory=tmp_path / "bootstrap", limit=5
    )
    assert suggestions
    assert suggestions[0]["host"] == "maya"
    assert suggestions[0]["trust"] == "verified_internal"


def test_registry_releases_handles_after_reads_writes_and_failed_batches(tmp_path, monkeypatch):
    import sqlite3
    from tech_connector.services.capability_platform.registry import CanonicalCapabilityRegistry

    opened = []
    connect = CanonicalCapabilityRegistry._connect

    def record_connection(self):
        db = connect(self)
        opened.append(db)
        return db

    monkeypatch.setattr(CanonicalCapabilityRegistry, "_connect", record_connection)
    registry = CanonicalCapabilityRegistry(tmp_path / "registry.sqlite3")
    assert registry.upsert(_add_spec())
    assert registry.get("math.add") is not None

    def broken_batch():
        yield replace(_add_spec(), id="math.other")
        raise ValueError("interrupted batch")

    with pytest.raises(ValueError, match="interrupted batch"):
        registry.upsert_many(broken_batch())
    assert registry.get("math.other") is None
    assert opened
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def _program_with_write(tmp_path):
    platform = CapabilityPlatform(tmp_path)
    platform.registry.upsert(_add_spec())
    write = CapabilitySpec(
        id="asset.save", name="Save", entrypoint="tests.fake:save",
        inputs=(CapabilityPort("data", "object"),), effects=("filesystem_write",),
        outputs=(CapabilityPort("path", "string"),),
    )
    platform.registry.upsert(write)
    calls = []
    platform.bind("math.add", lambda left, right: left + right)
    platform.bind(write.id, lambda data: calls.append(data) or {"path": "saved"})
    return platform, calls


def _save_step(name="save", **extra):
    return {"id": name, "capability_id": "asset.save", "arguments": {"data": {}}, **extra}


def test_compiler_preserves_order_and_infers_nested_dependencies(tmp_path):
    platform, calls = _program_with_write(tmp_path)
    total = {"id": "total", "capability_id": "math.add", "arguments": {"left": 3, "right": 4}}
    steps = [_save_step("z"), _save_step("y", depends_on=["z"]), _save_step("a"),
             _save_step("export", arguments={"data": {"ids": ["$steps.total.value"]}}), total]
    plan = platform.compile({"steps": steps})
    assert [step.id for step in plan.ordered_steps] == ["z", "y", "a", "total", "export"]
    assert plan.ordered_steps[-1].depends_on == ("total",)
    result = platform.execute({"steps": steps}, approval_granted=True)
    assert result.status == "completed" and calls == [{}, {}, {}, {"ids": [7]}]


@pytest.mark.parametrize("reference", ["$steps.missing.path", "$steps.a.unknown", "$steps.b.path", "$steps.a"])
def test_unresolvable_nested_references_block_before_writes(tmp_path, reference):
    platform, calls = _program_with_write(tmp_path)
    steps = [_save_step("a"), _save_step("b", arguments={"data": {"ids": [reference]}})]
    with pytest.raises(CapabilityCompileError):
        platform.execute({"steps": steps}, approval_granted=True)
    assert calls == []


@pytest.mark.parametrize("value", [False, True, "false", 1])
def test_condition_uses_only_actual_boolean_results(tmp_path, value):
    platform, calls = _program_with_write(tmp_path)
    platform.registry.upsert(replace(_add_spec(), outputs=(CapabilityPort("value"),)))
    platform.bind("math.add", lambda **_: value)
    steps = [_save_step(when="$steps.ready.value"),
             {"id": "ready", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}]
    result = platform.execute({"steps": steps}, approval_granted=True)
    assert result.results[0]["step_id"] == "ready"
    assert (result.status == "completed") is (value is True)
    assert len(calls) == int(value is True)


def test_false_condition_is_never_an_unconditional_write(tmp_path):
    platform, calls = _program_with_write(tmp_path)
    steps = [_save_step(when=False)]
    composed = CapabilityConfigurationComposer(platform.registry).compose("review", steps)
    for program in (composed, {"steps": steps}):
        assert platform.execute(program, approval_granted=True).status == "condition_not_met"
    with pytest.raises(CapabilityCompileError):
        platform.execute({"steps": [_save_step("a"), _save_step(when="run()")]}, approval_granted=True)
    assert not calls


@pytest.mark.parametrize("raw", [
    False, None, {"ok": "false"}, {"verified": False}, {"status": "queued"},
    {"ok": True, "result": {"success": False}}, {"ok": True, "preview_only": True},
    {"ok": True}, {"ok": True, "path": 3}, {"error": "write failed"},
])
def test_failed_or_ambiguous_writes_keep_evidence_and_block_dependents(tmp_path, raw):
    platform, calls = _program_with_write(tmp_path)
    if isinstance(raw, dict):
        raw = {"undo_token": "restore", **raw}
    platform.bind("asset.save", lambda data: calls.append(data) or raw)
    steps = [_save_step("a"), _save_step("b", depends_on=["a"])]
    result = platform.execute({"steps": steps}, approval_granted=True)
    assert len(calls) == len(result.results) == 1 and result.status != "completed"
    assert result.results[0]["requires_reconciliation"] and not result.results[0]["retryable"]
    if isinstance(raw, dict):
        assert result.undo[0]["token"] == "restore"


def test_preflight_rejects_approval_strings_and_missing_validators_before_first_write(tmp_path):
    platform, calls = _program_with_write(tmp_path)
    assert platform.execute({"steps": [_save_step()]}, approval_granted="false").status == "approval_required"
    platform.registry.upsert(replace(_add_spec(), validators=("check_sum",)))
    steps = [_save_step(), {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}]
    assert platform.execute({"steps": steps}, approval_granted=True).status == "validation_failed"
    assert not calls


@pytest.mark.parametrize("check", [None, {"ok": False}, {"ok": True, "result": {"ok": False}}])
def test_validator_requires_positive_evidence(tmp_path, check):
    platform, calls = _program_with_write(tmp_path)
    platform.registry.upsert(replace(_add_spec(), validators=("check_sum",)))
    platform.bind_validator("check_sum", lambda _: check)
    steps = [{"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}, _save_step()]
    assert platform.execute({"steps": steps}, approval_granted=True).status == "validation_failed"
    assert not calls


def test_missing_optional_reference_preserves_prior_receipts_even_if_observer_fails(tmp_path):
    platform, calls = _program_with_write(tmp_path)
    platform.registry.upsert(replace(_add_spec(), outputs=(CapabilityPort("value", required=False),)))
    platform.bind("math.add", lambda **_: {})
    steps = [_save_step("one"), {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}},
             _save_step("two", arguments={"data": {"id": "$steps.sum.value"}})]

    def broken_callback(_):
        raise RuntimeError("window closed")

    result = platform.execute({"steps": steps}, approval_granted=True, progress=broken_callback)
    assert [row["ok"] for row in result.results] == [True, True, False]
    assert "$steps.sum.value" in result.results[-1]["error"]
    assert len(calls) == 1


@pytest.mark.parametrize("wrong", [False, "2", float("inf")])
def test_number_ports_reject_non_numeric_and_non_finite_inputs_before_writes(tmp_path, wrong):
    platform, calls = _program_with_write(tmp_path)
    steps = [_save_step(), {"id": "sum", "capability_id": "math.add", "arguments": {"left": wrong, "right": 2}}]
    with pytest.raises(CapabilityCompileError):
        platform.execute({"steps": steps}, approval_granted=True)
    assert not calls


def test_reviewed_program_rejects_contract_drift_before_mutation(tmp_path):
    platform, calls = _program_with_write(tmp_path)
    dispatch = PromptDispatchService()
    decision = {"route": "chat", "execution_route": "llm.chat"}
    context = RequestContext(text="Save the selected asset", project_roots=(str(tmp_path),),
                             extras={"capability_platform": platform, "capability_preview_only": True,
                                     "capability_program": {"steps": [_save_step()]}})
    preview = dispatch.dispatch(dict(decision), context, lambda _: None)
    program = preview.metadata["capability_program"]
    apply = replace(context, extras={"capability_platform": platform, "capability_program": program,
                                     "capability_approval_granted": True})
    spec = platform.registry.get("asset.save")
    platform.registry.upsert(replace(spec, permissions=("other.write",)))
    blocked = dispatch.dispatch(dict(decision), apply, lambda _: None)
    assert blocked.metadata["capability_receipt"]["status"] == "contract_changed"
    assert calls == []
    platform.registry.upsert(spec)
    executed = dispatch.dispatch(dict(decision), apply, lambda _: None)
    assert executed.metadata["capability_receipt"]["status"] == "completed"
    assert executed.metadata["execution_verified"] is False
    assert calls == [{}]


@pytest.mark.parametrize("edge", [{"when": "$steps.sum.value"}, {"arguments": {"data": "$steps.sum.value"}}])
def test_incompatible_declared_dependencies_prevent_earlier_writes(tmp_path, edge):
    platform, calls = _program_with_write(tmp_path)
    steps = [_save_step("first"), _save_step("second", **edge),
             {"id": "sum", "capability_id": "math.add", "arguments": {"left": 1, "right": 2}}]
    with pytest.raises(CapabilityCompileError, match="supplies number"):
        platform.execute({"steps": steps}, approval_granted=True)
    assert calls == []


@pytest.mark.parametrize("replacement", ["operation", "guard", "validator", "different_tool"])
def test_approval_pins_only_the_registered_handlers_that_were_reviewed(tmp_path, replacement):
    platform, calls = _program_with_write(tmp_path)
    spec = replace(platform.registry.get("asset.save"), preconditions=("ready",), validators=("checked",))
    platform.registry.upsert(spec)
    platform.bind_precondition("ready", lambda _: True)
    platform.bind_validator("checked", lambda _: True)
    dispatch = PromptDispatchService()
    context = RequestContext(text="Save", project_roots=(str(tmp_path),), extras={
        "capability_platform": platform, "capability_program": {"steps": [_save_step()]},
        "capability_preview_only": True,
    })
    decision = {"route": "chat", "execution_route": "llm.chat"}
    preview = dispatch.dispatch(dict(decision), context, lambda _: None)
    program = preview.metadata["capability_program"]
    if replacement == "operation":
        platform.bind("asset.save", lambda data: calls.append("changed") or {"path": "elsewhere"})
    elif replacement == "guard":
        platform.bind_precondition("ready", lambda _: True)
    elif replacement == "validator":
        platform.bind_validator("checked", lambda _: True)
    else:
        platform.bind("unrelated", lambda: None)
    apply = replace(context, extras={"capability_platform": platform, "capability_program": program,
                                     "capability_approval_granted": True})
    result = dispatch.dispatch(dict(decision), apply, lambda _: None)
    unchanged = replacement == "different_tool"
    assert result.metadata["capability_receipt"]["status"] == ("completed" if unchanged else "binding_changed")
    assert calls == ([{}] if unchanged else [])


def test_execution_keeps_the_same_checks_after_progress_callback(tmp_path):
    platform, calls = _program_with_write(tmp_path)
    spec = replace(platform.registry.get("asset.save"), preconditions=("ready",), validators=("checked",))
    platform.registry.upsert(spec)
    platform.bind_precondition("ready", lambda _: True)
    platform.bind_validator("checked", lambda _: False)

    def during_execution(event):
        platform.bind_precondition("ready", lambda _: False)
        platform.bind_validator("checked", lambda _: True)

    result = platform.execute({"steps": [_save_step()]}, approval_granted=True, progress=during_execution)
    assert result.status == "validation_failed" and calls == [{}]


@pytest.mark.parametrize("change", ["same", "database", "project", "implementation"])
def test_native_review_allows_fresh_adapter_only_for_same_operation_and_database(tmp_path, monkeypatch, change):
    from tech_connector.game_engine.integration import native_editor_operation_service as native
    from tech_connector.services.capability_platform import bind_native_catalog_runtime

    platform, calls = _program_with_write(tmp_path)
    monkeypatch.setattr(native, "native_editor_operation_catalog", lambda: {"asset.save": object()})

    def save(root, database, key, arguments):
        calls.append((root, database, key, arguments))
        return {"path": "saved"}

    monkeypatch.setattr(native, "execute_native_editor_operation", save)
    database = type("Database", (), {})()
    root = str(tmp_path)
    program = {"steps": [_save_step()]}
    bind_native_catalog_runtime(platform, root, database)
    program["metadata"] = {"reviewed_bindings": platform.runtime.review_bindings(platform.compile(program))}
    platform = CapabilityPlatform(tmp_path)
    if change == "implementation":
        monkeypatch.setattr(native, "execute_native_editor_operation", lambda *args: save(*args))
    bind_native_catalog_runtime(platform, root + ("-other" if change == "project" else ""),
                                object() if change == "database" else database)
    result = platform.execute(program, approval_granted=True)
    assert result.status == ("completed" if change == "same" else "binding_changed")
    assert calls == ([(root, database, "asset.save", {"data": {}})] if change == "same" else [])


def test_loaded_entrypoint_change_blocks_reviewed_call(tmp_path, monkeypatch):
    import sys
    from types import ModuleType

    platform = CapabilityPlatform(tmp_path)
    spec = replace(_add_spec(), entrypoint="loaded_plugin:add", effects=("project_write",))
    platform.registry.upsert(spec)
    plugin = ModuleType("loaded_plugin")
    plugin.add = lambda left, right: left + right
    monkeypatch.setitem(sys.modules, plugin.__name__, plugin)
    program = {"steps": [{"id": "sum", "capability_id": spec.id, "arguments": {"left": 1, "right": 2}}]}
    program["metadata"] = {"reviewed_bindings": platform.runtime.review_bindings(platform.compile(program))}
    plugin.add = lambda left, right: left - right
    assert platform.execute(program, approval_granted=True).status == "binding_changed"


def test_opaque_binding_stays_valid_without_pinning_a_project(tmp_path):
    import weakref
    import gc

    class Callback:
        __slots__ = ()

        def __call__(self, data):
            return {"path": "saved"}

    platform, calls = _program_with_write(tmp_path)
    callback = Callback()
    platform.bind("asset.save", callback)
    program = {"steps": [_save_step()]}
    program["metadata"] = {"reviewed_bindings": platform.runtime.review_bindings(platform.compile(program))}
    platform.bind("asset.save", callback)
    assert platform.execute(program, approval_granted=True).status == "completed"
    handler = lambda data: {"path": "alternate"}
    reference = weakref.ref(handler)
    platform.bind("asset.save", handler)
    platform.runtime.review_bindings(platform.compile(program))
    platform.bind("asset.save", callback)
    del handler
    gc.collect()
    assert reference() is None
    assert platform.execute(program, approval_granted=True).status == "binding_changed"
