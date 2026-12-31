"""Read registered wrapper argument types without importing vendor modules."""
from __future__ import annotations

import ast
import copy
from functools import lru_cache
from pathlib import Path

from tech_connector.models.constants import TOOLS_ROOT
from tech_connector.services.engine_editor_operation_service import _parameter_schema


@lru_cache(maxsize=128)
def _source_arguments(path, stamp, size):
    # The cache key includes source revision. Reading annotations never imports
    # a host or executes wrapper defaults. Parse each module once per revision
    # and retain only the argument nodes, not entire function bodies.
    if size > 2_000_000:
        return {}
    tree = ast.parse(Path(path).read_text(encoding='utf-8-sig'))
    declarations = {}
    def collect(body, prefix=()):
        for node in body:
            if isinstance(node, ast.ClassDef):
                collect(node.body, (*prefix, node.name))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                declarations[(*prefix, node.name)] = node.args
    collect(tree.body)
    return declarations


@lru_cache(maxsize=1024)
def _source_signature(path, stamp, size, declaration):
    args = _source_arguments(path, stamp, size).get(declaration)
    if args is None:
        return {}
    positional = args.posonlyargs + args.args
    required = [arg.arg for arg in positional[:len(positional) - len(args.defaults)]]
    required.extend(arg.arg for arg, default in zip(args.kwonlyargs, args.kw_defaults) if default is None)
    return {
        "types": {arg.arg: _parameter_schema(arg.annotation) for arg in args.args + args.kwonlyargs},
        "required": required, "var_keywords": args.kwarg is not None,
        "positional": [arg.arg for arg in positional], "var_positional": args.vararg is not None,
        "positional_only": [arg.arg for arg in args.posonlyargs],
    }


def wrapper_signature(operation):
    root = Path(TOOLS_ROOT).resolve()
    parts = operation.function.split('.')
    for boundary in range(len(parts) - 1, 0, -1):
        path = root.joinpath(*parts[:boundary]).with_suffix('.py').resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        try:
            stat = path.stat()
            return _source_signature(str(path), stat.st_mtime_ns, stat.st_size, tuple(parts[boundary:]))
        except (OSError, SyntaxError, UnicodeError):
            break
    return {}


def wrapper_contract_status(operation, *, signature=None):
    """Check keyword dispatch without importing a vendor SDK or executing a tool."""
    if signature is None:
        signature = wrapper_signature(operation)
    if not signature:
        return {"status": "unresolved", "findings": []}
    defaults = set(operation.optional)
    schema = operation.input_schema or {}
    guaranteed = set(schema.get("required", operation.required)) | defaults
    advertised = set(schema.get("properties", {})) | set(operation.required) | defaults
    missing = set(signature["required"]) - guaranteed
    unsupported = set() if signature["var_keywords"] else advertised - signature["types"].keys()
    findings = []
    if missing:
        findings.append("Missing wrapper parameters: " + ", ".join(sorted(missing)))
    if unsupported:
        findings.append("Unsupported wrapper keywords: " + ", ".join(sorted(unsupported)))
    if set(signature["positional_only"]) & set(signature["required"]):
        findings.append("Required positional-only parameters cannot be dispatched as keywords.")
    return {"status": "mismatch" if findings else "keyword_compatible", "findings": findings}


def _declared_count(params, source, target):
    count = params.get(target, source.get("const", source.get("default")))
    if isinstance(count, (list, tuple)):
        return len(count)
    return count if type(count) is int else None


def complete_trailing_nulls(params, schema, *, explicit_prefix=True):
    """Expand an opt-in planning shorthand before review, never at dispatch.

    Literal plans only. A missing item in the middle cannot be inferred.
    A caller explicitly providing a prefix may opt into the shorthand.
    A model-generated list without that guarantee can only be padded
    when every cell is empty and the missing positions are immaterial.
    Never truncate user data, choose values, resize from a reference or
    accept a model-supplied schema. Canonical validation still runs.
    """
    completed = {}
    properties = schema.get("properties") or {}
    for name, items in tuple(params.items()):
        field = properties.get(name) or {}
        if not isinstance(items, list) or field.get("x-pad-trailing-nulls") is not True:
            continue
        if not explicit_prefix and any(item is not None for item in items):
            continue
        target = field.get("x-count-from")
        if not isinstance(target, str) or target not in properties or target == name:
            continue
        count = _declared_count(params, properties[target], target)
        if count is None or not len(items) < count <= min(4096, field.get("maxItems", 4096)):
            continue
        from jsonschema import Draft202012Validator
        from referencing import Registry
        validator = Draft202012Validator(field.get("items", {}), registry=Registry())
        if not validator.is_valid(None):
            continue
        params[name] = [*items, *([None] * (count - len(items)))]
        completed[name] = {"supplied": len(items), "count": count, "count_from": target}
    return completed


def dependent_length_findings(params, spec, path):
    """Validate counts shared by sibling inputs, including arrays of unresolved references.

    Only registered relationships are used. A default applies only to an
    omitted sibling. An unresolved producer must be checked at dispatch.
    """
    properties = spec.get("properties") or {}
    for name, items in params.items():
        if not isinstance(items, (list, tuple)):
            continue
        target = properties.get(name, {}).get("x-count-from")
        if not target:
            continue
        if not isinstance(target, str) or target not in properties or target == name:
            yield f"{path}.{name}: invalid count dependency in the registered schema."
            continue
        count = _declared_count(params, properties[target], target)
        if count is not None and len(items) != count:
            omit = (f" Omit {name} if no initial entries are required."
                    if name not in spec.get("required", ()) else "")
            detail = ""
            if properties[name].get("x-pad-trailing-nulls") is True and any(v is not None for v in items):
                occupied = [i for i, v in enumerate(items, 1) if v is not None]
                detail = (f" Occupied positions (one-based): {occupied[:32]}. "
                          "Include null for each empty position. Check positions against the request.")
                omit = ""
            yield (f"Invalid argument {path}.{name}: received {len(items)} entries. "
                   f"Expected exactly {count} to match {target}.{omit}{detail}")


def _id_values(value, parts, path):
    """Traverse literal object fields and array wildcards, never evaluate a model expression."""
    if isinstance(value, dict) and value.keys() == {"from_action", "result_path"}:
        # The dispatcher rechecks the actual value after resolving the link.
        yield path, None
    elif not parts:
        if type(value) in (str, int):
            yield path, value
    elif parts[0] == "*":
        if isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                yield from _id_values(item, parts[1:], f"{path}[{index}]")
    elif isinstance(value, dict) and parts[0] in value:
        yield from _id_values(value[parts[0]], parts[1:], path + "." + parts[0])


def declared_id_findings(params, spec, path):
    """Require unique ID declarations and valid references within one registered object.

    Each key declares an ID collection. Its values are paths relative to
    that same object. Ordinary schema validation owns type and presence.
    """
    relations = spec.get("x-id-references")
    if relations is None:
        return
    if not isinstance(relations, dict):
        yield f"{path}: invalid ID relationships in the registered schema."
        return
    for source, uses in relations.items():
        if not isinstance(uses, list) or not all(
                isinstance(key, str) and key and len(key.split(".")) <= 32
                and all(part for part in key.split(".")) for key in (source, *uses)):
            yield f"{path}: invalid ID paths in the registered schema."
            continue
        ids = set()
        unresolved = False
        for location, identifier in _id_values(params, source.split("."), path):
            if identifier is None:
                unresolved = True
            elif identifier in ids:
                yield f"Invalid argument {location}: IDs in {source} must be unique."
                break
            else:
                ids.add(identifier)
        if unresolved:
            continue
        for use in uses:
            for location, identifier in _id_values(params, use.split("."), path):
                if identifier is not None and identifier not in ids:
                    yield f"Invalid argument {location}: reference an ID declared in {path}.{source}."
                    break


@lru_cache(maxsize=1)
def deferred_input_validator():
    """JSON Schema for a draft with unresolved outputs. Dispatch uses the full schema."""
    from jsonschema import Draft202012Validator, validators

    def pending(value):
        if isinstance(value, dict):
            return set(value) == {"from_action", "result_path"} or any(map(pending, value.values()))
        return isinstance(value, list) and any(map(pending, value))

    def defer(keyword, validate):
        def check(validator, constraint, value, schema):
            if isinstance(value, dict) and set(value) == {"from_action", "result_path"}:
                return
            # A branch or comparison involving unresolved data is provisional.
            # Still require a possible branch and check independent siblings.
            if keyword in {"oneOf", "not", "if", "const", "enum", "contains", "uniqueItems"} and pending(value):
                if keyword == "oneOf":
                    yield from Draft202012Validator.VALIDATORS["anyOf"](validator, constraint, value, schema)
                return
            yield from validate(validator, constraint, value, schema)
        return check

    return validators.extend(Draft202012Validator, {
        key: defer(key, handler) for key, handler in Draft202012Validator.VALIDATORS.items()
    })


def _editor_method_signature(operation):
    """Resolve the method behind the editor's dynamic call_* dispatch, without opening it."""
    from .engine_editor_operation_service import _SOURCE
    prefix = "tech_connector.services.engine_editor_operation_service.call_"
    if not operation.function.startswith(prefix):
        return {}
    name = operation.function[len(prefix):]
    if operation.key != "editor." + name:
        return {}
    try:
        stat = _SOURCE.stat()
        signature = _source_signature(str(_SOURCE), stat.st_mtime_ns, stat.st_size, ("TCEditorAPI", name))
    except (OSError, SyntaxError, UnicodeError):
        return {}
    if signature.get("positional", [])[:1] not in (["self"], ["cls"]):
        return signature
    receiver = signature["positional"][0]
    return {**signature, "types": {k:v for k,v in signature["types"].items() if k != receiver},
            **{key: [k for k in signature[key] if k != receiver]
               for key in ("positional", "required", "positional_only")}}


def executable_argument_contract(host, operation):
    """Supply both discovery and dispatch from the same source-backed signature."""
    signature = _editor_method_signature(operation) if host == "tech_connector" else wrapper_signature(operation)
    schema = operation_argument_schema(operation, signature=signature)
    # A callable wrapper can only explain a manual step. Its signature
    # cannot turn a delegated action into an executable operation.
    if not signature or getattr(operation, "execution_mode", "") == "user_delegated":
        from .transport_contracts import transport_contract
        try:
            binding = transport_contract(host, operation)
        except (OSError, UnicodeError, SyntaxError, ValueError, AttributeError, KeyError):
            binding = None
        if binding:
            return schema, binding
    return schema, wrapper_contract_status(operation, signature=signature)


def operation_argument_schema(operation, *, signature=None):
    """Prefer explicit contracts; otherwise use actual source annotations.

    Literal catalog defaults supply a type only when the annotation is absent.
    A host can declare contracts for otherwise untyped required arguments.
    Never guess types from names or override a wrapper's intentional union.
    """
    from .host_parameter_types import complete_argument_schema

    if operation.input_schema:
        return complete_argument_schema(operation, copy.deepcopy(operation.input_schema))
    if signature is None:
        signature = wrapper_signature(operation)
    types = signature.get("types", {})
    declared = getattr(operation, "untyped_required_schemas", {})
    properties = {}
    for name in dict.fromkeys([*operation.required, *operation.optional]):
        spec = copy.deepcopy(types.get(name) or {})
        default = operation.optional.get(name)
        if not spec and default is not None:
            kind = {bool:'boolean', int:'integer', float:'number', str:'string',
                    list:'array', tuple:'array', dict:'object'}.get(type(default))
            if kind:
                spec = {'type':kind}
        if not spec and name in operation.required and name in declared:
            spec = copy.deepcopy(declared[name])
        properties[name] = spec
    return complete_argument_schema(operation, {
        "type": "object", "required": list(operation.required), "properties": properties,
        "additionalProperties": False,
    })
