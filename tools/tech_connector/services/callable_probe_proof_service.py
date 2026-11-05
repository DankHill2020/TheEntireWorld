"""Compile model-selected callable fixtures, never production behavior or expected outputs."""
from __future__ import annotations
import ast
import builtins
import hashlib
import textwrap

_FIXTURE_SOURCE = r"""import builtins as _tc_builtins
from copy import copy as _tc_copy, deepcopy as _tc_deepcopy
from collections.abc import Iterator as _TcIteratorType
class throws:
    def __init__(self, name, message='fixture exception'):
        self.exception = getattr(_tc_builtins, name)(message)
    def __call__(self, *args, **kwargs):
        raise self.exception
class _TcCallbackSpy:
    def __init__(self, callee, events, index):
        self.callee, self.events, self.index = callee, events, index
    def __call__(self, *args, **kwargs):
        self.events.append((self.index, _tc_deepcopy(args), _tc_deepcopy(kwargs)))
        try:
            return self.callee(*args, **kwargs)
        except BaseException as error:
            self.raised = error
            raise
class _TcIteratorFixture:
    def __init__(self, value, wrap): self.value, self.wrap = value, wrap
    def __iter__(self): return self
    def __next__(self): return self.wrap(next(self.value))
class _TcIterableFixture:
    def __init__(self, value, wrap): self.value, self.wrap = value, wrap
    def __iter__(self): return (self.wrap(item) for item in self.value)
def _tc_callable_context(values, callback_parameters, positional_only):
    events, spies = [], []
    def wrap(value):
        if callable(value):
            spy = _TcCallbackSpy(value, events, len(spies)); spies.append(spy); return spy
        if isinstance(value, list): return [wrap(item) for item in value]
        if isinstance(value, tuple): return tuple(wrap(item) for item in value)
        if isinstance(value, dict): return {key: wrap(item) for key, item in value.items()}
        if isinstance(value, _TcIteratorType): return _TcIteratorFixture(value, wrap)
        if not isinstance(value, (str, bytes)) and hasattr(value, '__iter__'):
            return _TcIterableFixture(value, wrap)
        return value
    for name in callback_parameters: values[name] = wrap(values[name])
    before = {name: (_tc_copy(value) if name in callback_parameters else _tc_deepcopy(value)) for name, value in values.items()}
    return {'value': None, 'error': None, 'events': events, 'spies': spies, 'arguments': values, 'before': before,
            'positional': [values[name] for name in positional_only],
            'keywords': {name: value for name, value in values.items() if name not in positional_only}}

"""

def scaffold_callable_probes(probes: dict, specifications: dict) -> str:
    """Use independently constructed fixtures and reference-derived observations.

    :param probes: Exact model-selected input fixtures and original-clause properties.
    :param specifications: Verified owner signature and reference code.
    :return: Unittest source or an explicit protocol rejection; no guessed answer.
    """
    from tech_connector.services.fixture_probe_proof_service import validate_fixture_expression, _SINGLE_PASS_SOURCE
    from tech_connector.services.executable_reference_service import reference_fixture_source
    if len(specifications)!=1:
        return '__TECH_CONNECTOR_PROOF_ERROR__: Compile callable probe groups separately.'
    name,spec=next(iter(specifications.items())); rows=probes.get(name)
    if not isinstance(rows,list) or not 1<=len(rows)<=12:
        return '__TECH_CONNECTOR_PROOF_ERROR__: Supply one to twelve concrete probes.'
    required=spec.get('required_rejections') or []
    if required and not any(isinstance(row,dict) and row.get('raises') in required for row in rows):
        return '__TECH_CONNECTOR_PROOF_ERROR__: Include the explicitly required exception probe: '+str(required)
    parameters=spec['parameters']; callbacks=spec.get('callback_parameters') or []
    alias='_tc_callable_owner_'+hashlib.sha256((spec['module']+'.'+spec['owner']).encode()).hexdigest()[:12]
    statements=[]
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'arguments','raises','unchanged','fresh_from','same_as','observe_helper'}:
            return '__TECH_CONNECTOR_PROOF_ERROR__: Return only the six exact probe fields.'
        args=row['arguments']
        if not isinstance(args,dict) or set(args)!=set(parameters) or not all(validate_fixture_expression(value,allow_callables=True) for value in args.values()):
            return '__TECH_CONNECTOR_PROOF_ERROR__: Use safe literals, unary literal/identity lambdas, throws("ExceptionType", "message"), and supported iterator constructors only.'
        for parameter,expression in args.items():
            tree=ast.parse(expression,mode='eval')
            has_callable=any(isinstance(node,ast.Lambda) or isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='throws' for node in ast.walk(tree))
            if has_callable and parameter not in callbacks:
                return '__TECH_CONNECTOR_PROOF_ERROR__: Callable constructors belong only in verified callback-valued parameters.'
        allowed=spec.get('exceptions') or []
        if row['raises'] not in ['',*allowed] or row['observe_helper'] is not False:
            return '__TECH_CONNECTOR_PROOF_ERROR__: Use only the original permitted exception and no unapproved helper observation.'
        policy=spec.get('observation_policy') or {}
        for field in ('unchanged','fresh_from','same_as'):
            if not isinstance(row[field],list) or any(p not in parameters for p in row[field]):
                return '__TECH_CONNECTOR_PROOF_ERROR__: Observations must name verified parameters.'
            if field!='unchanged' and row[field] and not policy.get(field):
                return '__TECH_CONNECTOR_PROOF_ERROR__: Do not invent output identity requirements.'
        if row['raises'] and (row['fresh_from'] or row['same_as']):
            return '__TECH_CONNECTOR_PROOF_ERROR__: Rejected calls have no result identity.'
        for parameter in row['unchanged']:
            if parameter in callbacks and not isinstance(ast.parse(args[parameter],mode='eval').body,(ast.List,ast.Tuple,ast.Dict,ast.Set)):
                return '__TECH_CONNECTOR_PROOF_ERROR__: Use a literal callback collection for unchanged-state observations, not an iterator or scalar callback.'
        values='{'+', '.join(repr(p)+': '+ast.unparse(ast.parse(args[p],mode='eval').body) for p in parameters)+'}'
        tail=', '+repr(callbacks)+', '+repr(spec.get('positional_only') or [])+')'
        statements.extend(['_tc_expected = _tc_callable_context('+values+tail,
                           '_tc_actual = _tc_callable_context('+values+tail])
        for variable,callable_name in (('_tc_expected', '_tc_model_reference['+repr(spec['owner'])+']'), ('_tc_actual', alias)):
            invocation=callable_name+'(*'+variable+'["positional"], **'+variable+'["keywords"])'
            if row['raises']:
                statements.extend(['with self.assertRaises('+row['raises']+') as _tc_exception:',
                    '    '+invocation, variable+'["error"] = _tc_exception.exception'])
            else:
                statements.extend(['try:', '    '+variable+'["value"] = '+invocation,
                    'except BaseException as _tc_error:', '    '+variable+'["error"] = _tc_error'])
        if row['raises']:
            statements.extend(['self.assertIsInstance(_tc_expected["error"], '+row['raises']+')',
                               'self.assertIsInstance(_tc_actual["error"], '+row['raises']+')'])
            if spec.get('compare_exception_message'):
                statements.append('self.assertEqual(str(_tc_actual["error"]), str(_tc_expected["error"]))')
            if spec.get('compare_exception_cause'):
                statements.extend(['self.assertIsNotNone(_tc_actual["error"].__cause__)',
                    'self.assertTrue(any(_tc_actual["error"].__cause__ is getattr(spy, "raised", None) for spy in _tc_actual["spies"]))'])
        else:
            statements.extend(['self.assertIsNone(_tc_expected["error"])','self.assertIsNone(_tc_actual["error"])',
                               'self.assertEqual(_tc_actual["value"], _tc_expected["value"])'])
        if spec.get('compare_callback_order'):
            statements.append('self.assertEqual(_tc_actual["events"], _tc_expected["events"])')
        statements.extend('self.assertEqual(_tc_actual["arguments"]['+repr(p)+'], _tc_actual["before"]['+repr(p)+'])' for p in row['unchanged'])
        statements.extend('self.assertIsNot(_tc_actual["value"], _tc_actual["arguments"]['+repr(p)+'])' for p in row['fresh_from'])
        statements.extend('self.assertIs(_tc_actual["value"], _tc_actual["arguments"]['+repr(p)+'])' for p in row['same_as'])
    return ('import unittest\nfrom copy import deepcopy\nfrom '+spec['module']+' import '+spec['owner']+' as '+alias+'\n'+reference_fixture_source(spec['reference_source'])+'\n'+_SINGLE_PASS_SOURCE+'\n'+_FIXTURE_SOURCE+
            '\nclass GeneratedProof(unittest.TestCase):\n    def '+name+'(self):\n'+textwrap.indent('\n'.join(statements),'        ')+'\n')
