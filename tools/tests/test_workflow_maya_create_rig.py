import ast
from pathlib import Path


def test_workflow_maya_create_rig_defines_callable():
    source = Path('C:\\depot\\tools\\workflows\\maya\\create_rig.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    assert any(getattr(node, 'name', '') == 'create_rig' for node in tree.body)
