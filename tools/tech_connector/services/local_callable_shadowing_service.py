"""Diagnose self-shadowing callable assignments without changing source."""
import ast

def local_callable_shadowing_errors(function):
    external=set()
    class Declarations(ast.NodeVisitor):
        def visit_Global(self,node):external.update(node.names)
        def visit_Nonlocal(self,node):external.update(node.names)
        def visit_FunctionDef(self,node):pass
        visit_AsyncFunctionDef=visit_FunctionDef
        visit_ClassDef=visit_FunctionDef
        visit_Lambda=visit_FunctionDef
    visitor=Declarations()
    for statement in function.body:visitor.visit(statement)
    bound={a.arg for a in function.args.posonlyargs+function.args.args+function.args.kwonlyargs}
    if function.args.vararg:bound.add(function.args.vararg.arg)
    if function.args.kwarg:bound.add(function.args.kwarg.arg)
    errors=[]
    def assigned(node):
        names=set()
        class Bindings(ast.NodeVisitor):
            def visit_Name(self,n):
                if isinstance(n.ctx,ast.Store):names.add(n.id)
            def visit_Import(self,n):names.update(a.asname or a.name.split('.')[0] for a in n.names)
            def visit_ImportFrom(self,n):names.update(a.asname or a.name for a in n.names)
            def visit_FunctionDef(self,n):names.add(n.name)
            visit_AsyncFunctionDef=visit_FunctionDef
            visit_ClassDef=visit_FunctionDef
            def visit_Lambda(self,n):pass
            def visit_ListComp(self,n):pass
            visit_SetComp=visit_ListComp
            visit_DictComp=visit_ListComp
            visit_GeneratorExp=visit_ListComp
        Bindings().visit(node)
        return names
    def scan(statements, visible):
        for statement in statements:
            if isinstance(statement,(ast.Assign,ast.AnnAssign)) and isinstance(statement.value,ast.Call) and isinstance(statement.value.func,ast.Name):
                name=statement.value.func.id
                targets=statement.targets if isinstance(statement,ast.Assign) else [statement.target]
                if any(isinstance(t,ast.Name) and t.id==name for t in targets) and name not in visible|external:
                    errors.append('Callable local binding conflict: '+name+' is assigned its own call result at line '+str(statement.lineno)+'. Python makes it local throughout this function, so this call reads it before any visible local binding. A module import cannot initialize that local. Preserve the collaborator binding and use a distinct result name; do not duplicate its implementation.')
            if isinstance(statement,(ast.For,ast.AsyncFor)):
                scan(statement.body,visible|assigned(statement.target))
            # Ambiguous earlier conditional bindings conservatively suppress a finding.
            visible=visible|assigned(statement)
    scan(function.body,bound)
    return errors
