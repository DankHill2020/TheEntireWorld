from tech_connector.game_engine.authoring.rigging_workspace_service import RIGGING_CAPABILITIES
from tech_connector.game_engine.integration import dcc_capability_audit_service as audit
from tech_connector.game_engine.integration.dcc_capability_audit_service import (
    AUDITED_HOSTS,
    _callable_contract_exists,
    audit_dcc_capabilities,
    audit_dcc_host,
)
from tech_connector.game_engine.integration.rigging_host_adapter_service import (
    BLENDER_CAPABILITY_STATUS,
    HOUDINI_CAPABILITY_STATUS,
    MOTIONBUILDER_CAPABILITY_STATUS,
)
from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS


def test_partial_rigging_adapter_cannot_claim_whole_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_workspace_root", lambda: tmp_path)
    path = tmp_path / audit._RIGGING_ADAPTER_PATHS["maya"]
    path.parent.mkdir(parents=True)
    assert not audit._bridged_rigging_evidence("maya").executable_operations
    source = '''
raise RuntimeError("Never import a host SDK during the audit")
def execute(capability, payload):
    handler = globals().get("_op_" + capability.replace(".", "_"))
    return handler(payload)
def _op_definition_auto_map(payload):
    return dict(payload)
_op_definition_assign_slot = _op_definition_auto_map
_op_definition_clear_slot = _op_definition_auto_map
_op_definition_clear_slot = None
def _op_rig_build_module(payload, extra):
    return dict(payload)
def _op_rig_remove_module(payload):
    """Not implemented yet."""
    ...
def _op_rig_rebuild_module(payload):
    return None
def _op_rig_create_control(payload):
    def helper():
        return dict(payload)
'''
    path.write_text(source, encoding="utf8")
    evidence = audit._bridged_rigging_evidence("maya")
    assert evidence.status == "partial"
    assert set(evidence.executable_operations) == {"definition.auto_map", "definition.assign_slot"}
    assert "rig.build_module" in evidence.missing_operations
    path.write_text(source.replace("handler", "operation"), encoding="utf8")
    assert audit._bridged_rigging_evidence("maya").executable_operations == evidence.executable_operations
    for broken in ("def execute(:", source.replace("handler(payload)", "dict(payload)"),
                   source.replace("handler(payload)", "handler()")):
        path.write_text(broken, encoding="utf8")
        assert not audit._rigging_handler_locations("maya")


def test_tc_rigging_audit_checks_concrete_handlers() -> None:
    report = audit_dcc_host("tech_connector")
    assert report.status == "native"
    assert report.executable_operation_count == len(RIGGING_CAPABILITIES)
    assert not report.departments[0].missing_operations


def test_3dsmax_audit_requires_a_concrete_operation_registry() -> None:
    report = audit_dcc_host("3dsmax")
    assert report.status == "translated"
    assert report.executable_operation_count >= 12
    assert report.executable_operation_count == report.declared_operation_count


def test_maya_and_motionbuilder_are_audited_against_their_host_profiles() -> None:
    maya = audit_dcc_host("maya")
    mobu = audit_dcc_host("motionbuilder")
    maya_rigging = next(row for row in maya.departments if row.department == "rigging")
    mobu_rigging = next(row for row in mobu.departments if row.department == "rigging")
    assert maya_rigging.status == "translated"
    assert not maya_rigging.missing_operations
    assert mobu.status == "translated"
    assert mobu_rigging.status == "translated"
    assert not mobu_rigging.missing_operations
    assert "rig.create_ribbon" in mobu_rigging.out_of_scope_operations
    assert set(mobu_rigging.out_of_scope_operations) == {
        key for key, status in MOTIONBUILDER_CAPABILITY_STATUS.items() if status == "unsupported"
    }


def test_blender_rigging_is_audited_against_its_native_host_profile() -> None:
    report = audit_dcc_host("blender")
    rigging = next(row for row in report.departments if row.department == "rigging")
    assert rigging.status == "translated"
    assert not rigging.missing_operations
    assert not rigging.delegated_operations
    assert "rig.build_full" in rigging.executable_operations
    assert "rig.create_ik_fk_limb" in rigging.executable_operations
    assert set(rigging.out_of_scope_operations) == {
        key for key, status in BLENDER_CAPABILITY_STATUS.items() if status == "unsupported"
    }


def test_houdini_kinefx_rigging_covers_the_shared_contract() -> None:
    report = audit_dcc_host("houdini")
    rigging = next(row for row in report.departments if row.department == "rigging")
    assert rigging.status == "translated"
    assert set(rigging.executable_operations) == set(RIGGING_CAPABILITIES)
    assert not rigging.missing_operations
    assert not rigging.delegated_operations
    assert not rigging.out_of_scope_operations
    assert all(status == "translated" for status in HOUDINI_CAPABILITY_STATUS.values())


def test_delegated_host_ui_operations_are_not_counted_as_executable() -> None:
    report = audit_dcc_host("substance_painter")
    lookdev = next(row for row in report.departments if row.department == "lookdev")

    assert report.status == "partial"
    assert any("material.apply" in limitation for limitation in report.limitations)
    assert lookdev.delegated_operations == ("material.apply",)
    assert "material.apply" not in lookdev.executable_operations
    assert "material.apply" not in lookdev.missing_operations

    unreal = audit_dcc_host("unreal")
    unreal_blueprints = next(row for row in unreal.departments if row.department == "scene_automation")
    assert "blueprint.open_graph" in unreal_blueprints.delegated_operations
    assert "blueprint.create_variable" in unreal_blueprints.executable_operations
    assert "blueprint.add_component" in unreal_blueprints.executable_operations
    assert "blueprint.create_variable" not in unreal_blueprints.missing_operations
    for operation in unreal_blueprints.delegated_operations:
        handoff = UNREAL_OPERATIONS[operation].delegation
        assert handoff["surface"]
        assert handoff["action"]
        assert handoff["verification"]


def test_workspace_callable_audit_checks_the_named_attribute_without_importing_host_sdks() -> None:
    assert _callable_contract_exists(
        "motionbuilder_tools.character.plot_animation",
        host="motionbuilder",
    )
    assert not _callable_contract_exists(
        "motionbuilder_tools.character.missing_plot_animation",
        host="motionbuilder",
    )


def test_full_audit_exposes_honest_summary() -> None:
    audit = audit_dcc_capabilities()
    assert audit["schema"].endswith(".v1")
    assert not audit["summary"]["unsupported_hosts"]
    assert audit["summary"]["operational_hosts"] == audit["summary"]["host_count"]
    assert set(AUDITED_HOSTS) == {
        "tech_connector", "maya", "blender", "unreal", "unity", "3dsmax",
        "motionbuilder", "houdini", "substance_painter", "photoshop", "gimp", "godot",
    }
    assert audit["summary"]["host_count"] == 12
    assert audit["summary"]["delegated_operations"] == 5
    assert audit["summary"]["structurally_executable_operations"] > 0
