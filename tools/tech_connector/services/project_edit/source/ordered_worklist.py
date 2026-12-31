"""Bind a model's work-item layout to a separate ordering specification."""
import ast
import json
import keyword
import textwrap


def frame(plan, parameters):
    fields = ast.parse(plan["state_per_item"], mode="eval").body
    if not isinstance(fields,ast.Tuple) or not all(isinstance(n,ast.Name) for n in fields.elts):
        raise ValueError("Expected a tuple of local field names")
    ids = [n.id for n in fields.elts]
    if (set(ids) & (set(parameters) | {"pending","entry","len"}) or len(set(ids)) != len(ids)
            or any(keyword.iskeyword(name) for name in ids)):
        raise ValueError("Conflicting work item names")
    priority = ast.parse(plan["priority_fields_in_order"],mode="eval").body
    terms = priority.elts if isinstance(priority, ast.Tuple) else [priority]

    def bind(node):
        if isinstance(node, ast.Name) and node.id in ids:
            return f"entry[{ids.index(node.id)}]"
        if (isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=="len"
                and len(node.args)==1 and not node.keywords and isinstance(node.args[0],ast.Name)):
            return "len(" + bind(node.args[0]) + ")"
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,ast.USub):
            return "-(" + bind(node.operand) + ")"
        raise ValueError("Unbound worklist criterion")
    if not terms:
        raise ValueError("Empty priority")
    order = ", ".join(map(bind,terms))
    return ids, ("while pending:\n"
                 f"    pending.sort(key=lambda entry: ({order}))\n"
                 f"    {', '.join(ids)} = pending.pop(0)")


def relative_block(text, depth):
    """Handle continuations whose first line has already consumed the outer indent."""
    code = textwrap.dedent(text).strip()
    try:
        ast.parse(code)
        return code
    except IndentationError:
        # Only remove a shared outer indentation. Do not guess where a
        # nested statement belongs if multiple layouts are possible.
        lines = code.splitlines()
        if not depth or any(line.strip() and not line.startswith(" " * depth)
                            for line in lines[1:]):
            raise
        corrected = textwrap.dedent(" " * depth + code)
        ast.parse(corrected)
        return corrected


def build(fn, request, plan, shapes, write):
    """The controller owns ordering and removal, the planner owns domain semantics."""
    from .input_coverage import complete_body
    try:
        fields, loop = frame(plan, [a.arg for a in fn.args.posonlyargs+fn.args.args])
    except (KeyError,ValueError,SyntaxError,TypeError):
        return None
    if len(shapes) != 1:
        return None
    keys = ["initialize","process_one","expand_one","exhausted"]
    spec = {"type":"object", "required":keys,"additionalProperties":False,
            "properties":dict.fromkeys(keys,{"type":"string","minLength":1})}
    signature = ast.unparse(fn).split("\n")[0]
    # Input names can be Python keywords or conflict with state fields.
    # Give the writer legal, non-shadowing bindings for each record.
    reserved = set(fields) | {arg.arg for arg in fn.args.posonlyargs + fn.args.args}
    loops = []
    for name, columns in shapes.items():
        locals_ = []
        for column in columns:
            identifier = "row_" + column
            while identifier in reserved:
                identifier = "_" + identifier
            reserved.add(identifier)
            locals_.append(identifier)
        loops.append(f"for {', '.join(locals_)} in {name}:")
    skeleton = ("pending = []\n# initialize\n" + loop + "\n    # process_one\n    "
                + loops[0] + "\n        # expand_one\n# exhausted")
    packet = "\n\n".join([request, "pending stores tuples (" + ", ".join(fields) + ")",
                             signature + "\n" + textwrap.indent(skeleton,"    ")])
    raw = write(packet,
        "Write the four missing Python blocks marked by comments. Return each as multiline "
        "code using normal relative indentation. initialize: handle guards, create private state "
        "and append the initial tuple to pending. process_one: the body AFTER pop. Check "
        "termination and return a completed result. Use stable hashable identifiers to avoid "
        "repeated work. expand_one: inside the provided for loop test one row for eligibility "
        "against current state and all exclusions, then append one new tuple to pending "
        "using the supplied field names. No additional loops. exhausted: return the "
        "fallback result when no more work remains. Only use parameters and initialized variables. "
        "Do not repeat the supplied code. No imports, def, comments or examples.",spec)
    try:
        parts = json.loads(raw)
        setup, advance, expand, fallback = [relative_block(parts[k], depth)
                                            for k,depth in zip(keys,(0,4,8,0))]
        body = "\n".join(["pending = []", setup, loop, textwrap.indent(advance,"    "),
                          "    " + loops[0], textwrap.indent(expand,"        "), fallback])
        tree = ast.parse(body)
        if not isinstance(tree.body[-1],ast.Return):
            return None
        for node in ast.walk(tree):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and (
                    isinstance(node.func.value,ast.Name) and node.func.value.id=="pending"
                    and node.func.attr=="append"):
                if (len(node.args)!=1 or not isinstance(node.args[0],ast.Tuple)
                        or len(node.args[0].elts)!=len(fields)):
                    return None
        return complete_body(fn,"",ast.unparse(tree))
    except (ValueError,KeyError,SyntaxError,TypeError,AttributeError):
        return None
