"""Diagnose explicit single-pass inputs consumed by validation before processing."""
from __future__ import annotations
import ast,re

def single_pass_precheck_errors(function: ast.FunctionDef, requirements: list[str]) -> list[str]:
    """Check one unambiguous validation-then-loop pattern without running code.

    :param function: Proposed standalone owner AST.
    :param requirements: Original requirements declaring generator/iterator use once.
    :return: Source findings only; no replacement algorithm or outputs.
    """
    parameters={arg.arg for arg in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    protected={name for name in parameters if any(re.search(r'\b'+re.escape(name)+r'\b',clause) and re.search(r'\b(?:generator|iterator|single[- ]pass)\b',clause,re.I) and re.search(r'\bonce\b|single[- ]pass',clause,re.I) for clause in requirements)}
    if not protected:return []
    nodes=[]
    def visit(parent):
        for node in ast.iter_child_nodes(parent):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            nodes.append(node);visit(node)
    visit(function)
    rebound={node.id for node in nodes if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Store)}
    protected-=rebound
    shadowed=parameters|rebound|{node.name for node in function.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
    shadowed.update(alias.asname or alias.name for node in nodes if isinstance(node,(ast.Import,ast.ImportFrom)) for alias in node.names)
    findings=set()
    for index,statement in enumerate(function.body):
        if not isinstance(statement,ast.If) or statement.orelse or len(statement.body)!=1 or not isinstance(statement.body[0],ast.Raise):continue
        for call in ast.walk(statement.test):
            if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id in {'all','any'}-shadowed and len(call.args)==1 and isinstance(call.args[0],ast.GeneratorExp)):continue
            generator=call.args[0]
            if len(generator.generators)!=1 or not isinstance(generator.generators[0].iter,ast.Name):continue
            name=generator.generators[0].iter.id
            if name not in protected:continue
            if any(isinstance(later,ast.For) and isinstance(later.iter,ast.Name) and later.iter.id==name for later in function.body[index+1:]):findings.add(name)
    return ['Explicit single-pass validation consumes input before processing: '+name+'. A builtin all/any generator precheck advances this unchanged input before its later loop. Preserve the once-only iterable contract by validating and transforming once or materializing once; ask for a model repair, not fabricated outputs.' for name in sorted(findings)]


def single_pass_precheck_targets(function: ast.FunctionDef, source: str, requirements: list[str]) -> list[dict[str,str]]:
    """Bind a model repair to a diagnosed precheck; do not manufacture snapshot code.

    :param function: Exact independent reference owner.
    :param source: Independent source used to locate the original validation block.
    :param requirements: Original once-only traversal contract.
    :return: Exact precheck statements and later consumer facts, without replacements.
    """
    names=set(re.findall(r'Explicit single-pass validation consumes input before processing: ([A-Za-z_]\w*)', ' '.join(single_pass_precheck_errors(function,requirements))))
    lines=source.splitlines();targets=[]
    for index,node in enumerate(function.body):
        if not isinstance(node,ast.If) or node.orelse or len(node.body)!=1 or not isinstance(node.body[0],ast.Raise):continue
        used=set()
        for call in ast.walk(node.test):
            if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id in {'all','any'} and len(call.args)==1 and isinstance(call.args[0],ast.GeneratorExp):
                for generator in call.args[0].generators:
                    if isinstance(generator.iter,ast.Name) and generator.iter.id in names:used.add(generator.iter.id)
        if len(used)!=1:continue
        name=next(iter(used));old='\n'.join(lines[node.lineno-1:node.end_lineno])
        if source.count(old)!=1:continue
        targets.append({'old':old,'single_pass_input_parameter':name,'later_consumer_binding':name,'preserve_required_validation':'Do not discard an explicitly required validation. If materializing, bind the snapshot to the parameter used by the later loop, not an unused alias.'})
    return targets
