"""Describe typed fixture inputs without supplying values or expected outputs."""
import ast

def fixture_argument_schema(annotation):
    """Translate a public annotation into a conservative JSON fixture shape."""
    if annotation is None:return {}
    if isinstance(annotation,ast.Constant) and isinstance(annotation.value,str):
        try:return fixture_argument_schema(ast.parse(annotation.value,mode='eval').body)
        except SyntaxError:return {}
    name=annotation.id if isinstance(annotation,ast.Name) else annotation.attr if isinstance(annotation,ast.Attribute) else ''
    primitive={'int':'integer','float':'number','str':'string','bool':'boolean'}
    if name in primitive:return {'type':primitive[name]}
    if isinstance(annotation,ast.Subscript):
        base=annotation.value
        name=base.id if isinstance(base,ast.Name) else base.attr if isinstance(base,ast.Attribute) else ''
        args=list(annotation.slice.elts) if isinstance(annotation.slice,ast.Tuple) else [annotation.slice]
        if name in {'Tuple','tuple'}:
            if len(args)==2 and isinstance(args[1],ast.Constant) and args[1].value is Ellipsis:
                return {'type':'array','items':fixture_argument_schema(args[0])}
            # Draft-07 tuple items are supported by the local structured decoder.
            return {'type':'array','items':[fixture_argument_schema(arg) for arg in args],'minItems':len(args),'maxItems':len(args)}
        if name in {'List','list','Sequence','Iterable','Iterator'} and len(args)==1:
            array={'type':'array','items':fixture_argument_schema(args[0])}
            if name in {'Iterable','Iterator'}:
                return {'anyOf':[array,{'type':'object','properties':{'$expr':{'type':'string'}},'required':['$expr'],'additionalProperties':False}]}
            return array
    return {}

def request_argument_schema(parameter,request):
    """Use only explicit named input-domain declarations, never candidate logic."""
    import re
    def scalar(name):
        group=r'(?:/|&|,|and)'
        subject=r'(?:[A-Za-z_]\w*\s*'+group+r'\s*)*'+re.escape(name)+r'(?:\s*'+group+r'\s*[A-Za-z_]\w*)*'
        prefix=r'\b'+subject+r'\s+(?:is|are|must be)\s+(?:(?:a|an)\s+)?(?:(?:positive|nonnegative|signed|real|finite)\s+)*'
        if re.search(prefix+r'(?:integers?|ints?)\b',request,re.I):return {'type':'integer'}
        if re.search(prefix+r'(?:numbers?|floats?)\b',request,re.I) and re.search(prefix+r'(?:real\s+)?(?:numbers?|floats?)\b',request,re.I):return {'type':'number'}
        return {}
    direct=scalar(parameter)
    if direct:return direct
    match=re.search(r'\b'+re.escape(parameter)+r'\s+(?:is|are)\s+(?:(?:an?|ordered)\s+)*(?:iterable|sequence)\s+of\s*\(([^)]+)\)\s+pairs\b',request,re.I)
    if match:
        fields=[name.strip() for name in match.group(1).split(',')]
        if len(fields)==2 and all(re.fullmatch(r'[A-Za-z_]\w*',name) for name in fields):
            item={'type':'array','items':[scalar(name) for name in fields],'minItems':2,'maxItems':2}
            return {'anyOf':[{'type':'array','items':item},{'type':'object','properties':{'$expr':{'type':'string'}},'required':['$expr'],'additionalProperties':False}]}
    return {}

def rejection_scalar_schema(parameter,clauses):
    """Constrain a rejection probe only by an explicitly named sign condition."""
    import re
    name=r'`?'+re.escape(parameter)+r'`?\b'
    text=' '.join(clauses)
    if re.search(r'\breject\w*\s+nonpositive\s+'+name,text,re.I):return {'maximum':0}
    if re.search(r'\breject\w*\s+negative\s+'+name,text,re.I):return {'exclusiveMaximum':0}
    return {}
