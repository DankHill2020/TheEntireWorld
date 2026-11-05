"""Schedule independent proof authoring by verified Python import dependencies."""
import ast
from pathlib import Path

def dependency_ordered_proof_batches(batches, files):
    owners={};module_trees={}
    for path,_,source in files:
        try:tree=ast.parse(source)
        except SyntaxError:continue
        key=str(Path(path).resolve())
        module_trees[key]=tree
        for node in tree.body:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):owners[(key,node.name)]=node
    dependencies={key:set() for key in owners}
    for key,function in owners.items():
        imports=[n for n in module_trees[key[0]].body if isinstance(n,ast.ImportFrom)]
        imports.extend(n for n in ast.walk(function) if isinstance(n,ast.ImportFrom))
        for node in imports:
            if node.level or not node.module:continue
            parts=tuple(node.module.split('.'))
            providers=[path for path in module_trees if tuple(Path(path).with_suffix('').parts[-len(parts):])==parts]
            if len(providers)!=1:continue
            for alias in node.names:
                provider=(providers[0],alias.name)
                if provider in owners and provider!=key:dependencies[key].add(provider)
    batch_owners=[]
    for batch in batches:
        batch_owners.append({(str(Path(owner.get('path','')).resolve()),str(owner.get('callable_name') or owner.get('symbol') or '')) for row in batch for owner in row.get('production_owners',[])})
    prerequisites=[]
    for index,keys in enumerate(batch_owners):
        needed=set().union(*(dependencies.get(key,set()) for key in keys)) if keys else set()
        prerequisites.append({other for other,other_keys in enumerate(batch_owners) if other!=index and needed&other_keys})
    result=[];pending=list(range(len(batches)));done=set()
    while pending:
        ready=next((i for i in pending if prerequisites[i]<=done),None)
        if ready is None:
            # Cycles/ambiguous owners cannot justify discarding an obligation.
            result.extend(batches[i] for i in pending);break
        result.append(batches[ready]);done.add(ready);pending.remove(ready)
    return result
