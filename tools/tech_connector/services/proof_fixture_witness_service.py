"""Runtime witnesses ensure a generated test actually exercises its input state."""
import ast
import copy

MISSING_ENTRY_GUARD_SOURCE = '''def _tc_require_leaf_fixture(graph, roots, witness, label) -> dict:
    if not isinstance(graph, dict) or not isinstance(roots, (list, tuple)) or any(not isinstance(values, (list, tuple)) for values in graph.values()):
        raise RuntimeError("Disposable fixture precondition for " + label + ": use concrete mapping/list/tuple fixtures so checking coverage does not consume iterators")
    pending = list(roots)
    seen = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if node not in graph:
            witness[0] = True
            return graph
        pending.extend(graph[node])
    raise RuntimeError("Disposable fixture precondition for " + label + ": every reachable node has a graph entry. Include a reachable node whose mapping entry is deliberately absent; a fully defined graph does not test missing-entry leaf behavior")
'''


def bind_missing_entry_witness(tree: ast.Module, bindings: set[str], argument_names: list[str], test_name: str) -> list[str]:
    """Attach a state witness without computing the target's expected output.

    :param tree: One disposable method body or pre-wrapped body module.
    :param bindings: Verified spellings of the real target.
    :param argument_names: Verified mapping and roots parameter names.
    :param test_name: Exact behavior test label.
    :return: Protocol errors; the AST is otherwise instrumented in place.
    """
    if len(argument_names)<2: return ['Disposable fixture precondition needs the verified mapping/roots signature.']
    marker='_tc_leaf_witness'
    initial=ast.parse(marker+' = [False]').body[0]
    final=ast.parse('self.assertTrue('+marker+'[0], "Disposable fixture precondition: no missing-entry invocation was observed")').body[0]
    def same(left,right): return ast.dump(left,include_attributes=False)==ast.dump(right,include_attributes=False)
    tree.body=[node for node in tree.body if not same(node,initial) and not same(node,final)]
    errors=[]
    if any(isinstance(node,ast.Name) and node.id==marker and isinstance(node.ctx,ast.Store)
           or isinstance(node,ast.Subscript) and isinstance(node.ctx,ast.Store)
           and isinstance(node.value,ast.Name) and node.value.id==marker
           or isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
           and isinstance(node.func.value,ast.Name) and node.func.value.id==marker
           for node in ast.walk(tree)):
        return ['Disposable fixture precondition: the framework witness is read-only to model-authored tests.']
    class Instrument(ast.NodeTransformer):
        def visit_Call(self,node):
            self.generic_visit(node)
            if not isinstance(node.func,ast.Name) or node.func.id not in bindings: return node
            def argument(index):
                if len(node.args)>index and not isinstance(node.args[index],ast.Starred): return node.args[index]
                return next((keyword.value for keyword in node.keywords if keyword.arg==argument_names[index]),None)
            graph,roots=argument(0),argument(1)
            if graph is None or roots is None:
                errors.append('Disposable fixture precondition needs explicit mapping and roots arguments, not starred fixture unpacking.')
                return node
            if isinstance(graph,ast.Call) and isinstance(graph.func,ast.Name) and graph.func.id=='_tc_require_leaf_fixture': graph=graph.args[0]
            if not isinstance(roots,ast.Name):
                try: ast.literal_eval(roots)
                except (ValueError,TypeError):
                    errors.append('Disposable fixture precondition needs roots in a local variable or literal so its coverage check cannot repeat input side effects.')
                    return node
            checked=ast.Call(func=ast.Name(id='_tc_require_leaf_fixture',ctx=ast.Load()),
                args=[graph,copy.deepcopy(roots),ast.Name(id=marker,ctx=ast.Load()),ast.Constant(value=test_name)],keywords=[])
            if node.args: node.args[0]=checked
            else:
                for keyword in node.keywords:
                    if keyword.arg==argument_names[0]: keyword.value=checked
            return node
    tree=Instrument().visit(tree)
    tree.body.insert(0,initial); tree.body.append(final)
    ast.fix_missing_locations(tree)
    return errors
