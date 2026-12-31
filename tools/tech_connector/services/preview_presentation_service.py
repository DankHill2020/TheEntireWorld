"""Reuse official presentation formatting without changing executable ASTs."""
from __future__ import annotations
import ast,re


def equivalent_preview_presentation(files: list[tuple[str,str,str]]) -> tuple[list[tuple[str,str,str]],list[str]]:
    """Preserve executable ASTs; permit whitespace-only reflow of plain prose docs."""
    from tech_connector.services.project_edit.source import formatting as official_format
    result=[];notes=[]
    for path,original,source in files:
        try:
            before=_presentation_fingerprint(source)
            formatted,_=official_format.format_project_edit_generated_python([(path,original,source)])
            candidate=formatted[0][2]
            if _presentation_fingerprint(candidate)!=before:
                candidate=source
                for formatter in (official_format._format_generated_docstring_layout,
                        official_format._format_generated_function_signatures,
                        official_format._format_generated_long_signature_annotations,
                        official_format._format_generated_long_constant_mappings,
                        official_format._format_generated_long_statements,
                        official_format._format_generated_long_call_prefixes):
                    candidate=formatter(candidate)
            from tech_connector.services.expression_layout_service import reflow_expression_lines
            candidate = reflow_expression_lines(candidate)
            if _presentation_fingerprint(candidate)!=before:candidate=source
        except (SyntaxError,ValueError,IndexError):candidate=source
        result.append((path,original,candidate))
        if candidate!=source:notes.append(_path_label(path)+': AST-checked presentation formatting')
    return result,notes


def _path_label(path: str) -> str:
    """Return a display-only filename without resolving or accessing the filesystem."""
    return path.replace('\\','/').rsplit('/',1)[-1]


def _presentation_fingerprint(source: str) -> str:
    """Ignore only prose doc whitespace; retain data literals and example blocks exactly."""
    tree=ast.parse(source)
    for owner in ast.walk(tree):
        if not isinstance(owner,(ast.Module,ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)) or not owner.body:continue
        first=owner.body[0]
        if not isinstance(first,ast.Expr) or not isinstance(first.value,ast.Constant) or not isinstance(first.value.value,str):continue
        value=first.value.value
        if '>>>' in value or '```' in value or '::\n' in value:continue
        first.value.value=re.sub(r'\s+',' ',value.strip())
    return ast.dump(tree,include_attributes=False)
