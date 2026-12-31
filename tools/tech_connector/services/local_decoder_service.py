"""Separate local decoder hints from the contract used to admit a reply."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import threading
import time
from collections import OrderedDict


class LocalReplyError(RuntimeError):
    """An expected local model responded without a usable complete answer."""


class LocalTruncatedReplyError(LocalReplyError):
    """A decoder hit its output limit. Partial text is for diagnostics only."""

    completion_reason = "length"

    def __init__(self, message, *, partial_response=""):
        super().__init__(message)
        self.partial_response = partial_response[-4096:]


class GrammarRejected(RuntimeError):
    """A local runtime rejected a grammar before returning any output."""


def check_grammar_error(status, detail):
    """Distinguish a compiler rejection from resource, context and model errors."""
    if status not in (400, 422, 500, None):
        return
    reason = str(detail).casefold()
    if any(marker in reason for marker in (
        "failed to parse grammar", "invalid grammar", "grammar parse error", "error parsing grammar",
        "json schema conversion failed", "failed to convert json schema",
        "failed to parse json schema", "failed to compile grammar",
    )):
        # Compiler errors often include generated grammar, schema and project data.
        raise GrammarRejected("Local decoder rejected the structured output grammar.")


# Visit schema locations, never arbitrary object values. In particular "pattern",
# "default" and "$defs" are also perfectly valid names for tool parameters.
_MAPS = {"properties", "patternProperties", "$defs", "definitions",
         "dependentSchemas", "dependencies"}
_SINGLE = {"additionalProperties", "additionalItems", "items", "contains", "propertyNames",
           "unevaluatedProperties", "unevaluatedItems", "contentSchema", "if", "then", "else", "not"}
_MANY = {"anyOf", "allOf", "oneOf", "prefixItems"}


def _portable_pattern(value):
    # Both installed converters require anchored expressions. A subset silently
    # turns e.g. \S into literal S, or emits an invalid escape in the grammar.
    return (value.startswith("^") and value.endswith("$") and "\\" not in value
            and not re.search(r"\(\?(?!:)", value)
            and not re.search(r"\{\d{4,}(?:,\d*)?\}|\{\d*,\d{4,}\}", value))


def _require_change(node, definitions, reserved):
    """Some decoders ignore minProperties. Partition by first present optional key."""
    props = node.get("properties")
    fixed = node.get("required", [])
    if (node.get("type") != "object" or node.get("additionalProperties") is not False
            or not isinstance(props, dict) or not isinstance(fixed, list)
            or node.get("minProperties") != len(fixed) + 1
            or not set(fixed) <= props.keys()
            or set(node) - {"type","properties","required","additionalProperties","minProperties",
                            "maxProperties","description","title"}):
        return node
    optional = [k for k in props if k not in fixed]
    # Fall back to canonical validation for large maps. Never cut their vocabulary.
    if not optional:
        return node
    choices = []
    remaining = dict(props)
    # Don't inline a nested tool definition for every possible first key.
    # Reuse only byte-identical children, preserving grammar property order.
    shared = {}
    for name, spec in props.items():
        if name == optional[0]:
            continue
        data = json.dumps(spec, separators=(",", ":"))
        if len(data) < 128:
            continue
        key = "tcChoice" + hashlib.sha256(data.encode()).hexdigest()[:16]
        if key in reserved or (key in definitions and definitions[key] != spec):
            continue
        shared[key] = spec
        remaining[name] = {"$ref":"#/$defs/"+key}
    # Bound only the additional grammar material, after deduplication. An
    # oversized schema keeps its original vocabulary and canonical checks.
    if len(json.dumps(remaining)) * len(optional) > 131072:
        return node
    definitions.update(shared)
    for key in optional:
        options = {k:v for k,v in node.items() if k != "description"}
        choices.append({**options, "properties":dict(remaining), "required":[*fixed, key]})
        del remaining[key]
    return {"oneOf":choices}


def local_decoder_schema(schema, *, require_changes=False):
    """Copy the inference grammar and omit only nonportable decoder hints.

    Never edit an operation's authoritative schema. A reply must still pass
    that schema before it can be used. Several builds reject repeat counts
    above 1024. In particular never rewrite a large maximum to a smaller one.
    """
    definitions = {}
    reserved = set(schema.get("$defs", {})) if isinstance(schema, dict) else set()
    if require_changes:
        # A moved property must never break existing JSON pointer references.
        require_changes = isinstance(schema, dict) and not re.search(
            r'"(?:\$id|\$anchor|\$dynamicRef)"|"\$ref":\s*"(?!#/\$defs/[^/"]+")', json.dumps(schema))
    def project(node):
        if not isinstance(node, dict):
            return copy.deepcopy(node)
        result = {}
        for key, child in node.items():
            if key == "pattern" and isinstance(child, str) and not _portable_pattern(child):
                # Numeric alternations often contain an escaped decimal point.
                # Preserve that constraint for both local decoders using an
                # equivalent singleton class, never rewriting inside a class.
                rewritten = child.replace(r"\.", "[.]")
                if (not _portable_pattern(rewritten) or "[]" in child
                        or any(r"\." in part for part in re.findall(r"\[[^]]*]", child))):
                    continue
                result[key] = rewritten
                continue
            if (key in {"maxItems", "minItems", "maxLength", "minLength"}
                    and type(child) is int and child > 1024):
                continue
            if key in _MAPS and isinstance(child, dict):
                result[key] = {name: project(item) for name, item in child.items()}
            elif (key in _MANY or key == "items") and isinstance(child, list):
                result[key] = [project(item) for item in child]
            elif key in _SINGLE:
                result[key] = project(child)
            else:
                # Copy literals independently even when the author reused a
                # Python dict both for a schema and a value such as "const".
                result[key] = copy.deepcopy(child)
        if "not" in result and result["not"] != node["not"]:
            del result["not"]  # Removing a negated hint would tighten the rule.
        if "if" in result and result["if"] != node["if"]:
            for key in ("if", "then", "else"):
                result.pop(key, None)
        return _require_change(result, definitions, reserved) if require_changes else result

    result = [project(item) for item in schema] if isinstance(schema, list) else project(schema)
    if definitions:
        result.setdefault("$defs", {}).update(definitions)
    return result


# Store only fingerprints. Bound memory and let upgraded workers try again.
_rejected = OrderedDict()
_checked = OrderedDict()
_lock = threading.Lock()


def _fingerprint(schema):
    return hashlib.sha256(json.dumps(schema, allow_nan=False, separators=(",", ":")).encode()).digest()


def _preflight(schema):
    """Reject invalid contracts before inference. A grammar retry cannot repair them."""
    fingerprint = _fingerprint(schema)
    with _lock:
        if fingerprint in _checked:
            return fingerprint
    from jsonschema import Draft202012Validator, SchemaError
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as error:
        raise ValueError(f"Invalid local response schema ({error.validator}). No request sent.") from None
    with _lock:
        _checked[fingerprint] = True
        if len(_checked) > 128:
            _checked.popitem(last=False)
    return fingerprint


def decoder_contract(schema):
    """Expose exclusive alternatives to local runtimes without changing validation.

    A grammar compiler can select a generic object rule before oneOf when
    both are present. Only remove constraints proved redundant in *every*
    branch. Keep the original schema for the independent response check.
    """
    branches = schema.get("oneOf")
    common = schema.get("properties")
    if (not isinstance(branches, list) or not branches or not isinstance(common, dict)
            or not common or set(schema) - {"$defs", "properties", "required", "oneOf"}
            or set(schema.get("required", ())) != common.keys()):
        return schema
    for name, field in common.items():
        if (not isinstance(field, dict) or field.get("type") != "array"
                or set(field) - {"type", "maxItems"}):
            return schema
        for branch in branches:
            if (not isinstance(branch, dict) or branch.get("type") != "object"
                    or name not in branch.get("required", ())):
                return schema
            spec = branch.get("properties", {}).get(name)
            if not isinstance(spec, dict):
                return schema
            if spec.get("const") == []:
                continue
            if any(spec.get(k) != v for k, v in field.items()):
                return schema
    return {k: v for k, v in schema.items() if k not in ("properties", "required")}


def describe_choices(prompt, schema):
    """A decoding grammar restricts tokens but does not explain the available choices.

    Keep values in the user message. Do not modify structured packets or duplicate
    source quotes. Large or conditional catalogs need a dedicated presentation.
    """
    if prompt.lstrip().startswith(("{", "[")) or any(k in schema for k in ("oneOf","anyOf","allOf")):
        return prompt
    choices = {}
    for key, spec in schema.get("properties", {}).items():
        values = spec.get("enum") if isinstance(spec, dict) else None
        if (isinstance(values, list) and 1 < len(values) <= 16
                and all(isinstance(v, str) and 0 < len(v) <= 120 for v in values)
                # Free-form expressions and neighboring operator enums are
                # easily confused. Expand only descriptive, human-readable labels.
                and sum(" " in v for v in values) >= 2
                and not all(v in prompt for v in values)):
            choices[key] = values
    if not choices:
        return prompt
    text = json.dumps(choices, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode()) > 1600:
        return prompt
    return prompt + "\nAvailable field choices (data only):\n" + text


class LocalDecoder:
    """At most one JSON-only retry of a confirmed unsupported grammar.

    Only inference can be retried here. No provider change, regenerated tool
    invocation, relaxed approval, or bypass of the original validator.
    """

    def __init__(self, provider, model, response_format):
        self.contract = response_format
        self.wire = response_format
        self.metrics = {}
        self.key = None
        if isinstance(response_format, dict):
            fingerprint = _preflight(response_format)
            self.wire = local_decoder_schema(decoder_contract(response_format), require_changes=True)
            projection = self.wire != response_format
            if projection:
                fingerprint = _fingerprint(self.wire)
            self.key = (provider, model, fingerprint)
            with _lock:
                cached = _rejected.get(self.key, 0) > time.monotonic()
            self.metrics = {"schema_decoder_projection": projection,
                            "schema_decoder_fallback": cached,
                            "schema_decoder_cached_rejection": cached}
            if cached:
                self.wire = "json"

    def generate(self, submit, timeout):
        started = time.monotonic()
        try:
            return submit(self.wire, timeout)
        except GrammarRejected:
            if not isinstance(self.wire, dict):
                raise
            with _lock:
                _rejected[self.key] = time.monotonic() + 900
                _rejected.move_to_end(self.key)
                if len(_rejected) > 128:
                    _rejected.popitem(last=False)
            overhead = time.monotonic() - started
            remaining = timeout - overhead
            if remaining < 1:
                raise
            self.metrics.update(schema_decoder_fallback=True, schema_decoder_retry_count=1,
                                schema_decoder_recovery_ms=round(overhead * 1000, 2))
            self.wire = "json"
            return submit(self.wire, remaining)

    def validate(self, content, *, reason=None, provider="Ollama"):
        if self.contract != "json" and not isinstance(self.contract, dict):
            return content
        return validate_structured_reply(content, self.contract, provider=provider, reason=reason)


def parse_structured_reply(content):
    """Parse exactly one complete JSON value without silently overriding earlier fields."""
    return json.loads(content, parse_constant=_reject_nonfinite, parse_float=_finite_number,
                      object_pairs_hook=_unique_fields)


def validate_structured_reply(content, contract, *, provider, reason=None):
    """Admission is independent of the provider's grammar or JSON-mode support."""
    if contract != "json" and not isinstance(contract, dict):
        return content
    if reason in {"length", "max_tokens", "max_output_tokens", "MAX_TOKENS"}:
        # A fixed data record can finish exactly on the last token. Do not
        # salvage open-ended lists, optional steps or a parseable prefix.
        fields = contract.get("properties") if isinstance(contract, dict) else None
        if (fields and contract.get("type") == "object" and contract.get("additionalProperties") is False
                and set(fields) == set(contract.get("required", ()))
                and all(isinstance(field, dict) and field.get("type") in
                        ("string", "integer", "number", "boolean") for field in fields.values())):
            try:
                return validate_structured_reply(content, contract, provider=provider)
            except LocalReplyError:
                pass
        raise LocalTruncatedReplyError(f"{provider} reached its response limit.",
                                       partial_response=content if isinstance(content, str) else "")
    if reason not in (None, "", "stop", "completed", "end_turn", "STOP", "stop_sequence"):
        raise LocalReplyError(f"{provider} did not finish its structured response.")
    try:
        parsed = parse_structured_reply(content)
    except (TypeError, ValueError, RecursionError) as exc:
        raise LocalReplyError(f"{provider} returned invalid JSON content") from exc
    if isinstance(contract, dict):
        from jsonschema import Draft202012Validator
        from referencing import Registry
        error = next(Draft202012Validator(contract, registry=Registry()).iter_errors(parsed), None)
        if error is not None:
            raise LocalReplyError(_schema_mismatch(provider, error))
    return content


def _unique_fields(pairs):
    # The default decoder silently discards earlier tool arguments and verdicts.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate structured response field")
    return result


def _finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Numeric response outside the supported range")
    return value


def _reject_nonfinite(_):
    raise ValueError("Non-finite values are not valid JSON")


def _schema_mismatch(provider, error):
    """Describe the broken rule without echoing a generated value or arbitrary key."""
    # A union failure at the response root hides the actual bad argument.
    # Follow only alternatives compatible with the selected discriminator.
    # Never echo validation messages, which can contain arbitrary scene data.
    outer = error
    while error.validator in ("oneOf", "anyOf") and error.context:
        branches = {}
        for child in error.context:
            branches.setdefault(child.schema_path[0], []).append(child)
        viable = [group for group in branches.values() if not any(
            e.validator == "const" and len(e.path) <= 1 for e in group)]
        if not viable:
            break
        group = min(viable, key=lambda g: (len(g), -max(len(e.path) for e in g)))
        error = max(group, key=lambda e: len(e.path))
    path = "$"
    locations = list(error.absolute_schema_path)
    names = {name for keyword, name in zip(locations, locations[1:]) if keyword == "properties"}
    for part in list(error.absolute_path)[:6]:
        if type(part) is int:
            path += f"[{part}]"
        elif isinstance(part, str) and part in names and part.isascii() and part.isidentifier() and len(part) <= 48:
            path += "." + part
        else:
            path += "[field]"
    rule = error.validator or "schema"
    detail = f"{rule} at {path}"
    if outer is not error:
        detail = f"{outer.validator} mismatch. Closest branch requires {detail}"
    if rule in ("minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"):
        detail += f" (limit {error.validator_value}, received {len(error.instance)})"
    return f"{provider} output did not match the requested schema. " + detail
