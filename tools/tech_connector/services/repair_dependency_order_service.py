"""Order already-selected failing repairs by verified local import dependencies."""
import ast
from pathlib import Path
from typing import Any


def order_selected_repairs(targets: list[dict[str, Any]], files: list[tuple[str,str,str]]) -> tuple[list[dict[str,Any]], set[tuple[str,str]]]:
    """Place a failing provider before its selected failing consumer.

    :param targets: Existing failed-owner selection; no owners are added.
    :param files: Current source overlay and original import evidence.
    :return: Stable dependency order and provider keys needing revalidation after repair.
    """
    def key(target): return (str(target.get('path') or ''),str(target.get('symbol') or ''))
    def normalized(path): return str(Path(path).resolve()).casefold()
    trees={}
    for path,original,source in files:
        try: current_tree=ast.parse(source)
        except SyntaxError: continue
        try: original_tree=ast.parse(original)
        except SyntaxError: original_tree=ast.Module(body=[],type_ignores=[])
        trees[normalized(path)]=(original_tree,current_tree)
    selected={key(target):target for target in targets}
    dependencies={item:set() for item in selected}
    def matches(module,level,path,consumer):
        parts=tuple((module or '').split('.')) if module else ()
        if level:
            base=Path(consumer).parent
            for _ in range(level-1): base=base.parent
            return normalized(base.joinpath(*parts).with_suffix('.py'))==normalized(path)
        return bool(parts and tuple(Path(path).with_suffix('').parts[-len(parts):])==parts)
    def dotted(node):
        return node.id if isinstance(node,ast.Name) else dotted(node.value)+'.'+node.attr if isinstance(node,ast.Attribute) else ''
    for consumer in selected:
        if '.' in consumer[1] or normalized(consumer[0]) not in trees: continue
        original,tree=trees[normalized(consumer[0])]
        owner=next((node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==consumer[1]),None)
        if owner is None: continue
        calls={dotted(node.func) for node in ast.walk(owner) if isinstance(node,ast.Call)}
        imports=[node for source in (original,tree) for node in ast.walk(source) if isinstance(node,(ast.Import,ast.ImportFrom))]
        for provider in selected:
            if provider==consumer or '.' in provider[1]: continue
            provider_tree=trees.get(normalized(provider[0]),(None,None))[1]
            if provider_tree is None or not any(isinstance(node,ast.FunctionDef) and node.name==provider[1] for node in provider_tree.body): continue
            linked=normalized(provider[0])==normalized(consumer[0]) and provider[1] in calls
            for statement in imports:
                if isinstance(statement,ast.ImportFrom):
                    for alias in statement.names:
                        local=alias.asname or alias.name
                        linked |= alias.name==provider[1] and local in calls and matches(statement.module,statement.level,provider[0],consumer[0])
                        module='.'.join(part for part in (statement.module,alias.name) if part)
                        linked |= local+'.'+provider[1] in calls and matches(module,statement.level,provider[0],consumer[0])
                else:
                    for alias in statement.names:
                        linked |= (alias.asname or alias.name)+'.'+provider[1] in calls and matches(alias.name,0,provider[0],consumer[0])
            if linked: dependencies[consumer].add(provider)
    providers=set().union(*dependencies.values()) if dependencies else set()
    remaining=list(selected); ordered=[]
    while remaining:
        ready=[item for item in remaining if not dependencies[item].intersection(remaining)]
        if not ready: ordered.extend(remaining); break
        ordered.extend(ready)
        remaining=[item for item in remaining if item not in ready]
    return [selected[item] for item in ordered],providers


def expand_proof_dependency_paths(files: list[tuple[str,str,str]], selected_paths: set[str]) -> set[str]:
    """Include transitive local imports when hashing a caller's behavioral proof.

    :param files: Generated overlay; external modules are not read.
    :param selected_paths: Initial owned source paths.
    :return: Owned paths plus evidenced local import dependencies.
    """
    def normalized(path): return str(Path(path).resolve()).casefold()
    by_path={normalized(path):(path,source) for path,_,source in files}
    selected={normalized(path) for path in selected_paths}; pending=list(selected)
    while pending:
        item=pending.pop()
        if item not in by_path: continue
        path,source=by_path[item]
        try: tree=ast.parse(source)
        except SyntaxError: continue
        for node in ast.walk(tree):
            if not isinstance(node,(ast.Import,ast.ImportFrom)): continue
            modules=[alias.name for alias in node.names] if isinstance(node,ast.Import) else [
                node.module or '',*('.'.join(part for part in (node.module,alias.name) if part) for alias in node.names)]
            for module in modules:
                parts=tuple(module.split('.')) if module else ()
                for provider,(provider_path,_) in by_path.items():
                    if isinstance(node,ast.ImportFrom) and node.level:
                        base=Path(path).parent
                        for _ in range(node.level-1): base=base.parent
                        matches=normalized(base.joinpath(*parts).with_suffix('.py'))==provider
                    else:
                        matches=bool(parts and tuple(Path(provider_path).with_suffix('').parts[-len(parts):])==parts)
                    if matches and provider not in selected:
                        selected.add(provider); pending.append(provider)
    return {by_path[path][0] for path in selected if path in by_path}
