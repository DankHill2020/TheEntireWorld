"""Build disposable unittest scaffolds from exact-name structured model output."""
import ast
import json
import textwrap

def decode_structured_proof(response: str, required_names: list[str]) -> str:
    """Decode test bodies; reject missing names, executable headers, and bad syntax."""
    payload=json.loads(response)
    if not isinstance(payload,dict) or not isinstance(payload.get('tests'),dict):
        raise ValueError('Structured proof must contain a tests object')
    tests=payload['tests']
    if any(name not in tests for name in required_names):
        raise ValueError('Structured proof omitted required test names')
    imports=payload.get('imports','')
    if not isinstance(imports,str):
        raise ValueError('Structured proof imports must be source text')
    header=ast.parse(imports)
    if any(not isinstance(node,(ast.Import,ast.ImportFrom)) for node in header.body):
        raise ValueError('Structured proof header may contain only imports')
    parts=['import unittest',imports,'class GeneratedProof(unittest.TestCase):']
    for name,body in tests.items():
        if required_names and name not in required_names:
            continue
        if isinstance(body,list):
            owners=[alias.asname or alias.name for node in header.body if isinstance(node,ast.ImportFrom) for alias in node.names]
            if len(owners)!=1 or not body:
                raise ValueError('Data proofs require one verified public owner and nonempty fixtures')
            statements=['import copy']
            for index,case in enumerate(body):
                if not isinstance(case,dict) or not isinstance(case.get('args'),list) or 'expected' not in case:
                    raise ValueError('Data proof fixture requires args and expected')
                arguments=[]
                for position,value in enumerate(case['args']):
                    variable=f'_case_{index}_arg_{position}'
                    statements.append(variable+' = '+repr(value))
                    arguments.append(variable)
                preserved=case.get('unchanged',False)
                if preserved: statements.append(f'_before_{index} = copy.deepcopy([{", ".join(arguments)}])')
                call=owners[0]+'('+', '.join(arguments)+')'
                exception=case.get('raises','')
                if exception:
                    if exception not in {'ValueError','TypeError','KeyError','RuntimeError'}:
                        raise ValueError('Unsupported fixture exception')
                    statements.extend([f'with self.assertRaises({exception}):','    '+call])
                else:
                    expected=case['expected']
                    if payload.get('tuple_result') and isinstance(expected,list): expected=tuple(expected)
                    statements.extend([f'_result_{index} = '+call,f'self.assertEqual(_result_{index}, {expected!r})'])
                if preserved: statements.append(f'self.assertEqual([{", ".join(arguments)}], _before_{index})')
            body='\n'.join(statements)
        if not isinstance(name,str) or not name.isidentifier() or not name.startswith('test_') or not isinstance(body,str) or not body.strip():
            raise ValueError('Structured proof contains an invalid test body')
        body_source=textwrap.dedent(body).strip()
        for attempt in range(3):
            try:
                parsed_body=ast.parse(body_source)
                break
            except SyntaxError as exc:
                if exc.msg != "unmatched ')'" or not exc.lineno or not exc.offset:
                    raise
                lines=body_source.splitlines(keepends=True)
                position=sum(len(line) for line in lines[:exc.lineno-1])+exc.offset-1
                if attempt==2 or body_source[position:position+1]!=')':
                    raise
                body_source=body_source[:position]+body_source[position+1:]
        if len(parsed_body.body)==1 and isinstance(parsed_body.body[0],ast.FunctionDef) and parsed_body.body[0].name==name:
            # A complete matching declaration is unambiguous presentation noise.
            body_source='\n'.join(ast.unparse(statement) for statement in parsed_body.body[0].body)
        method=f'def {name}(self):\n'+textwrap.indent(body_source,'    ')
        node=ast.parse(method).body[0]
        if len(node.body)==1 and isinstance(node.body[0],ast.Pass):
            raise ValueError('Structured proof contains a placeholder')
        parts.append(textwrap.indent(method,'    '))
    source='\n'.join(parts)+'\n'
    compile(source,'<structured_proof>','exec')
    return source
