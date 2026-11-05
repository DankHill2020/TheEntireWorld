"""Determine when literal fixtures cannot represent an approved input protocol."""
from __future__ import annotations
import ast,re


def needs_callable_fixture_body(function: ast.FunctionDef, request: str) -> bool:
    """Route callable-valued inputs to normal test-body authoring, never unsafe literals."""
    for argument in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]:
        annotation=argument.annotation
        if annotation is not None:
            if any((isinstance(node,ast.Name) and node.id=='Callable') or (isinstance(node,ast.Attribute) and node.attr=='Callable') for node in ast.walk(annotation)):return True
            if isinstance(annotation,ast.Constant) and isinstance(annotation.value,str) and re.search(r'\bCallable\b',annotation.value):return True
        if re.search(r'\b'+re.escape(argument.arg)+r'\b[^.;\n]{0,120}\b(?:callables?|callback functions?)\b',request,re.I):return True
    return False


def callable_fixture_guidance(function: ast.FunctionDef, request: str) -> str:
    """Give Python fixture mechanics without supplying domain expectations.

    :param function: Verified public signature for the current proof owner.
    :param request: Original requirement used to identify callback-valued inputs.
    :return: Generic fixture advice only when literal-only probes cannot work.
    """
    if not needs_callable_fixture_body(function, request):
        return ''
    return ('\nCALLABLE INPUT FIXTURES: Mock and MagicMock are available for input '
            'callbacks; these are caller-owned fixtures, not project mocks. Use '
            'lambda with the actual callback parameter shape for simple values. '
            'Python lambda cannot contain a raise statement. To make a callback '
            'raise, create an exception instance and use Mock(side_effect=that_instance). '
            'Observe callback calls, side effects and exception identity according '
            'to the original clause. Keep each test fixture fresh; never invoke a '
            'callback yourself to calculate an expected value before calling target. '
            'Do not define nested functions or classes. Write your own expectations '
            'from the original request; no callback implementation is supplied here.')
