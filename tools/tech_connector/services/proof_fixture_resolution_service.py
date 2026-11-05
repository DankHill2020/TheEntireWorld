"""Resolve literal proof fixtures at the call that observes them."""
from __future__ import annotations
import ast

class CallSiteFixtureResolver:
    """Keep later reassignments from changing earlier static input witnesses."""
    def __init__(self, scope: ast.AST) -> None:
        self.assignments: dict[str,list[tuple[tuple[int,int],ast.expr]]]={}
        for node in ast.walk(scope):
            if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
                self.assignments.setdefault(node.targets[0].id,[]).append((self.binding_position(node),node.value))
            elif isinstance(node,ast.AnnAssign) and isinstance(node.target,ast.Name) and node.value is not None:
                self.assignments.setdefault(node.target.id,[]).append((self.binding_position(node),node.value))
    @staticmethod
    def position(node: ast.AST) -> tuple[int,int]:
        """Return the source position without evaluating any code."""
        return int(getattr(node,'lineno',0)),int(getattr(node,'col_offset',0))
    @staticmethod
    def binding_position(node: ast.AST) -> tuple[int,int]:
        """An assignment binds after its RHS, including calls on that RHS."""
        return int(getattr(node,'end_lineno',None) or getattr(node,'lineno',0)),int(getattr(node,'end_col_offset',None) or getattr(node,'col_offset',0))

    def at_call(self, value: ast.expr | None, call: ast.Call) -> ast.expr | None:
        """Resolve name aliases against the latest preceding assignment only.

        :param value: Explicit call argument, possibly referring to local fixtures.
        :param call: Actual owner invocation supplying the lookup cutoff.
        :return: Its source expression, never a computed expected result.
        """
        cutoff=self.position(call);seen=set()
        while isinstance(value,ast.Name) and value.id not in seen:
            seen.add(value.id)
            candidates=[item for item in self.assignments.get(value.id,[]) if item[0]<cutoff]
            if not candidates:break
            cutoff,value=max(candidates,key=lambda item:item[0])
        return value
