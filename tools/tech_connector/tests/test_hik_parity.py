"""Offline parity checks. No DCC process is created and no host scripts run."""

import ast
import json
import re

import pytest

from tech_connector.game_engine.authoring.rigging_workspace_service import RiggingWorkspaceController
from tech_connector.game_engine.integration.rigging_host_adapter_service import (
    MAYA_CAPABILITY_STATUS,
    MOTIONBUILDER_CAPABILITY_STATUS,
    PythonHostRiggingAdapter,
)
from tech_connector.scripts import audit_hik_parity as audit


def test_inventory_accounts_for_each_declared_control_and_signal():
    functions, controls = audit.inventory()
    by_site = {(item.source.path, item.line) for item in controls}
    bound = {(item.source.path, line) for item in controls for _, line, _ in item.signals}
    for path in {fn.path for fn in functions}:
        for call in audit.calls(audit.parse(path)):
            if isinstance(call.func, ast.Attribute):
                if call.func.attr in audit.CONTROLS:
                    assert (path, call.lineno) in by_site
                if call.func.attr == "connect":
                    assert (path, call.lineno) in bound
    assert {item.label for item in controls if item.kind == "addTab"} >= {
        "Human IK", "Rigging", "Mesh", "Skinning", "Facial FACS", "Vehicle",
    }
    assert any("LeftArm" in item.variants and "RightArm" in item.variants for item in controls)
    assert any("Quadruped / Right Hind Leg" in item.variants for item in controls)
    assert any("Face / Brows (Left)" in item.variants for item in controls)
    assert set(audit.RELATED.values()) <= set(audit.RIGGING_CAPABILITIES)


def test_disconnected_button_and_host_specific_gates():
    source = '''
def build(self):
    btn = QtWidgets.QPushButton("Apply")
    btn.clicked.connect(lambda: self.apply())
    btn = QtWidgets.QPushButton("Unwired")
    if self.host_mode != "maya":
        btn.hide()
    lock = QtWidgets.QCheckBox("Lock")
    lock.setEnabled(self.host_mode == "maya")
'''
    fn = audit.Function(audit.MOCAP / "example.py", "Test", ast.parse(source).body[0])
    apply, unwired, lock = audit.controls(fn, {}, {})
    assert apply.signals == [("clicked", 4, ["apply"])]
    assert not apply.tc
    assert audit._ui_status(unwired, [], [], {}) == ("Hidden", "Untraced")
    assert lock.tc == "Disabled"


def test_facade_keyword_comparison_ignores_explicit_maya_branches():
    tree = ast.parse('''
def target(self, meshes, *, overwrite=False):
    pass
def call(self):
    if MAYA_HOST:
        skinning_utils.target([], rename=True)
    else:
        skinning_utils.target([], overwrite=True)
    skinning_utils.target([], unsupported=True, overwrite=False)
    if self.host_mode != "maya":
        return
    skinning_utils.target([], maya_only=True)
''')
    fn = audit.Function(audit.MOCAP / "example.py", "Test", tree.body[1])
    rows = list(audit._keyword_mismatches(fn, {"skinning_utils.target": tree.body[0]}))
    assert [row[-1] for row in rows] == ["unsupported"]


def test_matrix_links_all_registered_operations_and_facade_targets():
    report = audit.render()
    for key in audit.RIGGING_CAPABILITIES:
        assert f"| {key} |" in report
    for host in audit.HOSTS:
        path = audit._RIGGING_ADAPTER_PATHS[host]
        assert report.count(path + "#L") >= len(audit.RIGGING_CAPABILITIES)
    assert "| setup_hik.place_joints | [place_joints]" in report
    assert "| create_rig.create_space_switch | [create_space_switch]" in report
    assert "rig_space_switches.py#L" in report
    assert "Build Auto-Detected Rig" in report
    assert "Build Quadruped Modules" in report
    assert "Unresolved | Unresolved" not in report
    assert "LeftArm / edit" in report and "RightArm / edit" in report
    files = {}
    for target, line in re.findall(r"\]\((\.\./[^)#]+)#L(\d+)\)", report):
        path = audit.REPORT.parent / target
        if target not in files:
            files[target] = len(path.read_text(encoding="utf-8-sig").splitlines())
        assert 1 <= int(line) <= files[target], (target, line)


@pytest.mark.parametrize("host, profile", [
    ("maya", MAYA_CAPABILITY_STATUS), ("motionbuilder", MOTIONBUILDER_CAPABILITY_STATUS),
])
@pytest.mark.parametrize("key, field", [
    ("retarget.create_definition", "mapping"), ("retarget.validate_definition", "definition"),
])
def test_wire_payload_matches_registered_keys_and_audit_flags_incompatible_aliases(host, profile, key, field):
    sent = []

    def capture(script, _timeout):
        # Read the serializer's JSON literal without executing the host script.
        loads, = [n for n in audit.calls(ast.parse(script)) if ast.unparse(n.func) == "json.loads"]
        sent.append(json.loads(ast.literal_eval(loads.args[0])))
        return False, "Captured locally"

    adapter = PythonHostRiggingAdapter(host, capture, "unused", profile)
    controller = RiggingWorkspaceController(adapter)
    wrong = "mapping" if field == "definition" else "definition"
    assert not controller.run(key, **{wrong: {"Hips": "root"}}).ok
    assert not sent
    payload = {field: {"Hips": "root"}}
    controller.run(key, **payload)
    assert sent == [{"capability": key, "payload": payload}]
    locations = audit._rigging_handler_locations(host)
    gaps = audit._contract_gaps(host, locations)
    name = "_op_" + key.replace(".", "_")
    alias = "_op_definition_import" if field == "mapping" else "_op_definition_validate"
    if locations[name] == locations[alias]:
        assert gaps[key] == wrong
        assert gaps[key] not in sent[0]["payload"]
    else:
        assert key not in gaps
