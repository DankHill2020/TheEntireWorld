"""Check model-authored fixture coherence without loading candidate modules."""
from __future__ import annotations
import ast
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from tech_connector.services.executable_reference_service import REFERENCE_NAMESPACE
from tech_connector.services.proof_collaborator_service import verified_function_import_aliases

_ALLOWED = {'unittest','copy','typing','collections','functools','math','itertools','re','builtins','json','inspect','__future__'}


def reference_fixture_preflight(source: str, files: list[tuple[str,str,str]]) -> list[str]:
    """Run a disposable test against its independent reference before candidate use.

    :param source: Already validated model-written proof containing a reference namespace.
    :param files: Candidate interfaces, read only to verify imported owner aliases.
    :return: Fixture-authoring errors; production is neither imported nor modified.
    """
    if REFERENCE_NAMESPACE not in source:return []
    try:tree=ast.parse(source)
    except SyntaxError:return []
    aliases=verified_function_import_aliases(tree,files)
    if not aliases:return []
    if any(isinstance(node,ast.Call) and (
        isinstance(node.func,ast.Name) and node.func.id in {'patch','patch_object'}
        or isinstance(node.func,ast.Attribute) and node.func.attr in {'patch','object'}
        and 'patch' in ast.unparse(node.func)) for node in ast.walk(tree)):
        return []
    body=[]
    for node in tree.body:
        if isinstance(node,ast.If) and isinstance(node.test,ast.Compare) and isinstance(node.test.left,ast.Name) and node.test.left.id=='__name__':
            continue
        if isinstance(node,ast.ImportFrom):
            verified=[item for item in node.names if (item.asname or item.name) in aliases]
            if verified:
                if len(verified)!=len(node.names):return []
                continue
            if (node.module or '').split('.')[0] not in _ALLOWED:return []
        if isinstance(node,ast.Import) and any(item.name.split('.')[0] not in _ALLOWED for item in node.names):return []
        body.append(node)
    bindings=[ast.Assign(targets=[ast.Name(id=name,ctx=ast.Store())],value=ast.Subscript(
        value=ast.Name(id=REFERENCE_NAMESPACE,ctx=ast.Load()),slice=ast.Constant(value=owner),ctx=ast.Load()))
        for name,owner in aliases.items()]
    index=next((i for i,node in enumerate(body) if isinstance(node,ast.ClassDef)
                and any(isinstance(child,ast.FunctionDef) and child.name.startswith('test_') for child in node.body)),None)
    if index is None:return []
    body[index:index]=bindings
    module=ast.fix_missing_locations(ast.Module(body=body,type_ignores=[]))
    rendered=ast.unparse(module)
    # No project path is supplied to this isolated interpreter; every approved
    # project import above has been replaced by a reference-only binding.
    script=(rendered+'\nimport io\n_tc_stream=io.StringIO()\n'
            '_tc_suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(value) '
            'for value in list(globals().values()) if isinstance(value,type) and '
            'issubclass(value,unittest.TestCase) and value is not unittest.TestCase)\n'
            '_tc_result=unittest.TestResult()\n_tc_suite.run(_tc_result)\n'
            'import json as _tc_fixture_json\n'
            'print(_tc_fixture_json.dumps({"errors":[{"test":str(test),"message":trace.strip().splitlines()[-1]} '
            'for test,trace in [*_tc_result.errors,*_tc_result.failures]]}))\n'
            'raise SystemExit(0 if _tc_result.wasSuccessful() else 1)\n')
    try:
        with tempfile.TemporaryDirectory(prefix='tc_reference_fixture_') as folder:
            script_path=Path(folder)/'fixture.py'
            script_path.write_text(script,encoding='utf-8')
            result=subprocess.run([sys.executable,'-I',str(script_path)],cwd=folder,
                capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=5)
    except subprocess.TimeoutExpired:
        return ['Independent reference fixture preflight exceeded five seconds; simplify the fixture.']
    except OSError:
        traceback.print_exc()
        return ['Independent reference fixture preflight could not start.']
    if result.returncode:
        return ['Independent reference fixture preflight: the test fails against the candidate-blind '
                'reference before production is loaded. Correct the fixture or assertion from the '
                'original request; do not repair production to fit it. An accepted reference input '
                'must not be expected to raise, and exception messages are not specified unless '
                'the original request says so.\n'+(result.stdout+result.stderr)[-2500:]]
    return []
