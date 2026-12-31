"""Offline bridge routing tests. No user scene or live Maya commands."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import ModuleType

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import (
    build_dcc_operation_params,
    dcc_prompt_to_operation,
    maya_operation_code,
    registered_dcc_operation,
    validate_dcc_operation_arguments,
)
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


@pytest.mark.parametrize("kind,request_text", [
    ("quadruped", "Maya import the quadruped rig template into namespace Lynx"),
    ("quadruped", "In Maya reference a four-legged skeleton template with reverse-foot joints"),
    ("biped", "Load a biped skeleton template in Maya"),
    ("biped", "Maya import the two-legged rig template with RFL joints"),
])
def test_prompt_selects_anatomy_and_requires_approval(kind, request_text):
    key = f"rigging.load_{kind}_template"
    assert dcc_prompt_to_operation("maya", request_text) == key
    route = classify_prompt_route(request_text)
    assert route.target_identifier == key and route.requires_confirmation
    op = registered_dcc_operation("maya", key)
    assert op.mutates_project and op.function.endswith(f".load_{kind}_rig_template")
    assert op.optional["template_path"] == ""
    params = build_dcc_operation_params("maya", key, request_text)
    assert params.get("reference", False) == ("reference" in request_text)
    assert not validate_dcc_operation_arguments("maya", key, params)


@pytest.mark.parametrize("request_text", [
    "Maya import the biped and quadruped rig templates",
    "Maya load a rig template",
    "Maya import the vehicle rig template",
    "Maya add controls to my biped rig",
    "In Maya update the reference from a biped rig",
    "In Maya, import biped rig template and replace namespace foo",
    "Maya load a quadruped template named Ricky",
    "Maya import or reference a quadruped rig template",
    "Maya load a biped template with reference=maybe",
    "Maya import a quadruped template into namespace fox or namespace cat",
    "Maya reference a biped rig template from 'C:/clips/quadruped_rig_template.ma'",
    "Maya import a biped rig template from 'C:/one.ma' or 'C:/two.ma'",
    "Maya import a biped rig template from 'bad.ma'",
])
def test_ambiguous_writes_never_pick_a_template(request_text):
    key = dcc_prompt_to_operation("maya", request_text)
    assert key not in {"rigging.load_biped_template", "rigging.load_quadruped_template"}


@pytest.mark.parametrize("bad", [{"reference": "false"}, {"namespace": "A:B"}, {"namespace": ""},
    {"merge_namespaces_on_clash": True}, {"template_path": "relative.ma"}, {"replace": True}])
def test_direct_args_must_validate_before_generation(bad):
    for key in ("rigging.load_biped_template", "rigging.load_quadruped_template"):
        assert validate_dcc_operation_arguments("maya", key, bad)
        with pytest.raises(ValueError):
            maya_operation_code(key, bad)


def test_reference_literal_preserved():
    key = "rigging.load_quadruped_template"
    request = 'Load a quadruped template in Maya {"reference":false,"namespace":"Wolf"}'
    assert build_dcc_operation_params("maya", key, request) == {"reference": False, "namespace": "Wolf"}


def test_reference_false_does_not_become_true():
    key = "rigging.load_biped_template"
    request = "Maya load a biped template reference false"
    assert build_dcc_operation_params("maya", key, request) == {"reference": False}


def test_bridge_uses_native_loader_and_rejects_replays(monkeypatch, tmp_path):
    import maya_tools.Rigging

    calls = []
    path = tmp_path / "Rig Source.ma"
    path.write_text('setAttr ".tcRigTemplateSchema" -type "string" "tech_connector.quadruped_rig.v1";')
    maya = ModuleType("maya")
    maya.cmds = ModuleType("maya.cmds")
    maya.cmds.namespaceInfo = lambda **kwargs: ":"
    maya.cmds.namespace = lambda **kwargs: bool(calls)
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", maya.cmds)
    rig = ModuleType("rig_template")
    rig.DEFAULT_QUADRUPED_RIG_TEMPLATE = str(path)
    rig.DEFAULT_BIPED_RIG_TEMPLATE = str(path)

    def load(**kwargs):
        calls.append(kwargs)
        return {"ok": True, "joint_count": 97}

    rig.load_quadruped_rig_template = load
    rig.load_biped_rig_template = load
    monkeypatch.setattr(maya_tools.Rigging, "rig_template", rig, raising=False)
    with pytest.raises((RuntimeError, ValueError)):
        exec(maya_operation_code("rigging.load_biped_template", {}), {})
    assert not calls
    cmd = maya_operation_code("rigging.load_quadruped_template", {"namespace": "Quadruped", "reference": True})
    exec(cmd, {})
    assert len(calls) == 1 and calls[0]["reference"] and calls[0]["namespace"] == "Quadruped"
    assert not calls[0]["merge_namespaces_on_clash"]
    assert Path(calls[0]["template_path"]) == path
    with pytest.raises((RuntimeError, ValueError)):
        exec(cmd, {})
    assert len(calls) == 1


@pytest.mark.parametrize("kind", ["quadruped", "biped"])
def test_real_default_template_reaches_native_read_boundary(monkeypatch, kind):
    """Exercise dispatch and real template selection without opening Maya files."""
    import maya_tools.Rigging

    maya = ModuleType("maya")
    maya.cmds = ModuleType("maya.cmds")
    maya.cmds.namespaceInfo = lambda **kwargs: ":"
    maya.cmds.namespace = lambda **kwargs: False
    maya.cmds.ls = lambda **kwargs: []
    calls = []

    class StopBeforeLoad(Exception):
        pass

    def intercept(path, **kwargs):
        calls.append((Path(path), kwargs))
        raise StopBeforeLoad

    maya.cmds.file = intercept
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", maya.cmds)
    rig_dir = Path(__file__).resolve().parents[2] / "maya_tools" / "Rigging"
    spec = spec_from_file_location("rig_template", rig_dir / "rig_template.py")
    rig = module_from_spec(spec)
    spec.loader.exec_module(rig)
    monkeypatch.setattr(maya_tools.Rigging, "rig_template", rig, raising=False)

    if kind == "quadruped":
        path = rig_dir / "templates" / "quadruped_rig_template.ma"
    else:
        path = rig_dir.parents[2] / "ArtSource" / "Rigs" / "rig_template.ma"
        assert Path(rig.DEFAULT_BIPED_RIG_TEMPLATE) == path
        if not path.exists():
            with pytest.raises(RuntimeError, match="missing"):
                exec(maya_operation_code("rigging.load_biped_template", {}), {})
            assert calls == []
            return
    with pytest.raises(StopBeforeLoad):
        exec(maya_operation_code(f"rigging.load_{kind}_template", {}), {})
    assert len(calls) == 1 and calls[0][0] == path
    kwargs = calls[0][1]
    assert kwargs["i"] and not kwargs["mergeNamespacesOnClash"]
    assert kwargs["namespace"] == f"TC_{kind.title()}"
    other = "biped" if kind == "quadruped" else "quadruped"
    with pytest.raises(RuntimeError, match="anatomy"):
        exec(maya_operation_code(f"rigging.load_{other}_template", {"template_path": str(path)}), {})
    assert len(calls) == 1
