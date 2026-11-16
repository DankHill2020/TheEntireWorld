import ast
from pathlib import Path


def test_workflow_maya_test_pipe_defines_callable():
    source = Path('C:\\depot\\tools\\workflows\\maya\\test_pipe.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    assert any(getattr(node, 'name', '') == 'test_pipe' for node in tree.body)
