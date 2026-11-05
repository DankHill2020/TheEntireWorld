"""Check discarded results of explicitly requested pure state folds."""
from __future__ import annotations
import ast,re
from typing import Any

def discarded_delegate_result_errors(function: ast.FunctionDef, requirements: list[str], dependencies: list[dict[str,Any]]) -> list[str]:
    """Diagnose a bare call only when the dependency's original contract is pure.

    :param function: Proposed owner AST, not executed.
    :param requirements: Original owner instructions.
    :param dependencies: Verified signatures and original dependency requirements.
    :return: Findings for model repair; no implementation or result is generated.
    """
    requested=set(re.findall(r'\bapply\s+`?([A-Za-z_]\w*)`?\s+in\s+order\s+to\s+(?:the\s+)?running\b',' '.join(requirements),re.I))
    pure=set()
    for dependency in dependencies:
        text=' '.join(str(value) for value in dependency.get('requirements',[]))
        if (dependency.get('name') in requested and re.search(r'\breturn\s+(?:a\s+)?(?:new|fresh)\s+(?:dict|mapping|copy)\b',text,re.I)
                and re.search(r'\b(?:never|do not)\s+mutate\b',text,re.I)):pure.add(dependency['name'])
    if not pure:return []
    nodes=[]
    def visit(parent):
        for node in ast.iter_child_nodes(parent):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            nodes.append(node);visit(node)
    visit(function)
    bindings={name:name for name in pure}
    for node in nodes:
        if isinstance(node,ast.ImportFrom):
            for alias in node.names:
                if alias.name in pure:bindings[alias.asname or alias.name]=alias.name
    findings=set()
    for node in nodes:
        if not isinstance(node,ast.Expr) or not isinstance(node.value,ast.Call):continue
        target=node.value.func
        name=bindings.get(target.id) if isinstance(target,ast.Name) else target.attr if isinstance(target,ast.Attribute) and target.attr in pure else None
        if name:findings.add(name)
    return ['Discarded pure state-fold result: '+name+' is explicitly applied to running state, and its original contract returns a new mapping without mutating inputs. This bare call discards the only update. Consume the evidenced returned state according to the owner contract; do not rewrite the helper or mutate caller inputs.' for name in sorted(findings)]


def missing_verified_delegate_errors(function: ast.FunctionDef, requirements: list[str], dependencies: list[dict[str,Any]], *, module_tree=None) -> list[str]:
    """Find a mandatory verified dependency absent from all executable references.

    :param function: Proposed owner source.
    :param requirements: Original owner clauses, with optional uses excluded.
    :param dependencies: Verified dependency names and signatures.
    :return: Source findings; indirect callable use remains a runtime obligation.
    """
    from tech_connector.services.verified_delegation_guidance_service import required_delegate_names
    clauses=[text for text in requirements if not re.search(r'\b(?:may|can|could)\s+(?:(?:also|optionally)\s+)?(?:use|call|reuse)\b|\b(?:optional|optionally|allowed)\b',text,re.I)]
    signatures=' '.join(str(item.get('signature') or '') for item in dependencies)
    required=set(required_delegate_names(clauses,signatures,function.name))
    bindings={name:name for name in required}
    nodes=list(ast.walk(function))
    imports=[*nodes,*([node for node in module_tree.body if isinstance(node,ast.ImportFrom)] if module_tree is not None else [])]
    for node in imports:
        if isinstance(node,ast.ImportFrom):
            for alias in node.names:
                if alias.name in required:bindings[alias.asname or alias.name]=alias.name
    shadowed={node.id for node in ast.walk(function) if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Store)}
    shadowed.update(node.name for node in ast.walk(function) if node is not function and isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)))
    alias_values=set()
    for _ in range(2):
        for node in nodes:
            if isinstance(node,ast.Assign) and isinstance(node.value,ast.Name) and node.value.id in bindings:
                for target in node.targets:
                    if isinstance(target,ast.Name):bindings[target.id]=bindings[node.value.id];alias_values.add(target.id)
    parents={child:parent for parent in ast.walk(function) for child in ast.iter_child_nodes(parent)}
    referenced={bindings[node.id] for node in nodes if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load) and node.id in bindings
        and (node.id not in shadowed or node.id in alias_values or isinstance(parents.get(node),ast.Call) and parents[node].func is node)}
    referenced.update(node.attr for node in nodes if isinstance(node,ast.Attribute) and node.attr in required)
    return ['Verified mandatory helper is absent from executable owner: '+name+'. The original clause requires this existing dependency. Use the evidenced interface instead of duplicating its algorithm; do not redefine or edit the helper.' for name in sorted(required-referenced)]
