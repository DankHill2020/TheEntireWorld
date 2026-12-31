"""Constrain plan generation using operation contracts. No user text or vendor SDKs."""
from __future__ import annotations

from dataclasses import dataclass, field
import copy
import json
import re

from ..local_decoder_service import LocalReplyError


def planning_field_guide(schema, *, visible_text, room):
    """Expose missing schema choices to the model without changing the reply contract.

    Grammar-constrained generation does not tell a model which fields come next.
    Show a compact inventory of stable fields, never defaults, arbitrary source
    strings, or a misleading union of incompatible operation signatures.
    """
    if room <= 0 or not isinstance(schema, dict):
        return {}
    grouped = {}
    size = 0

    def visit(node, path, nesting):
        nonlocal size
        if nesting > 8 or not isinstance(node, dict) or size > room:
            return
        if any(k in node for k in ("$ref", "oneOf", "anyOf", "allOf", "if", "const")):
            return
        if node.get("type") == "array":
            visit(node.get("items"), path + "[]", nesting + 1)
            return
        children = node.get("properties")
        if isinstance(children, dict):
            for key, child in children.items():
                if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", key):
                    visit(child, f"{path}.{key}" if path else key, nesting + 1)
            return
        if not path:
            return
        values = node.get("enum")
        if (isinstance(values, list) and len(values) > 1
                and all(isinstance(item, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9-]{0,63}", item)
                        for item in values)):
            if path in visible_text and all(item in visible_text for item in values):
                return
            kind = " | ".join(values)
        elif node.get("type") in ("integer", "number"):
            lo, hi = node.get("minimum"), node.get("maximum")
            if type(lo) not in (int, float) or type(hi) not in (int, float):
                return
            kind = f"{node['type']} [{lo}, {hi}]"
        else:
            return
        if kind not in grouped:
            size += len(kind)
            grouped[kind] = []
        grouped[kind].append(path)
        size += len(path)

    visit(schema, "", 0)
    if size > room:
        return {}
    out = {", ".join(names): options for options, names in grouped.items()}
    return out if len(json.dumps(out, separators=(",", ":"))) <= room else {}


class RepeatedTarget(LocalReplyError):
    """A partial generation violated a declared uniqueness constraint."""


def _identity(value):
    if isinstance(value, dict):
        return frozenset((k, _identity(v)) for k, v in value.items())
    if isinstance(value, list):
        return tuple(map(_identity, value))
    # JSON booleans and numbers are different types, even though 1 == True.
    return ("bool", value) if type(value) is bool else value


def declare_collections(props, rule):
    """Carry registered row identities to the grammar, independently of the prompt."""
    payload = props.get(rule["payload"], {}).get("properties", {})
    for group, key in rule.get("unique_collections", {}).items():
        update = rule.get("update_collections", {}).get(group)
        for name in (group, update):
            if name and name in payload:
                payload[name]["x-tc-unique-by"] = key
                payload[name]["uniqueItems"] = True


def _calls(schema):
    for branch in schema.get("oneOf", [schema]):
        items = branch
        for k in ("properties", "calls", "items"):
            if not isinstance(items, dict):
                break
            items = items.get(k)
        if isinstance(items, dict):
            yield from items.get("oneOf", ())


_UNBOUND = object()


def _only_value(spec):
    """A default, an example and a high-ranked choice are never facts."""
    if not isinstance(spec, dict) or "$ref" in spec:
        return _UNBOUND
    if "const" in spec:
        return spec["const"]
    if len(spec.get("enum", ())) == 1:
        return spec["enum"][0]
    if spec.get("type") == "object" and spec.get("additionalProperties") is False:
        props = spec.get("properties", {})
        if props and set(props) == set(spec.get("required", ())):
            values = {k:_only_value(v) for k,v in props.items()}
            if all(v is not _UNBOUND for v in values.values()):
                return values
    return _UNBOUND


def bind_required_inputs(schema):
    """Factor single-valued inputs out of a private, already grounded wire grammar."""
    from jsonschema import Draft202012Validator
    groups = {}
    for branch in _calls(schema):
        props = branch.get("properties", {})
        op = props.get("op", {}).get("const")
        if isinstance(op, str):
            groups.setdefault(op, []).append(props)
    bindings = {}
    for op, branches in groups.items():
        if len(branches) != 1:
            continue
        fields = branches[0]
        args = fields.get("args", {})
        if (args.get("additionalProperties") is not False or args.get("type") != "object"
                or args.keys() - {"type", "description", "title", "required", "properties",
                                  "additionalProperties", "minProperties", "maxProperties"}):
            continue
        fixed = {}
        for key in args.get("required", ()):
            spec = args.get("properties", {}).get(key)
            value = _only_value(spec)
            if value is not _UNBOUND and Draft202012Validator(spec).is_valid(value):
                fixed[key] = copy.deepcopy(value)
        if not fixed or len(fixed) > args.get("maxProperties", len(fixed)):
            continue
        bindings[op] = fixed
        rest = {k:v for k,v in args["properties"].items() if k not in fixed}
        fields["args"] = {**args, "properties":rest,
                          "required":[k for k in args["required"] if k not in fixed]}
        for limit in ("minProperties", "maxProperties"):
            if limit in args:
                fields["args"][limit] = max(0, args[limit] - len(fixed))
    return bindings


def restore_required_inputs(answer, bindings):
    for call in answer.get("calls", ()):
        fixed = bindings.get(call["op"])
        if fixed:
            args = call.setdefault("args", {})
            if args.keys() & fixed.keys():
                raise ValueError("The proposal supplied a controller-owned input.")
            args.update(copy.deepcopy(fixed))


def input_instructions(bound):
    if not bound:
        return ""
    return (" These inputs are supplied automatically by operation ID. "
            "Omit them from args. Use {} if no choices remain. " +
            json.dumps(bound, separators=(",", ":")))


def compact_runs(value, schema):
    """Compile only explicitly mergeable constant-state intervals. Never merge events."""
    if not isinstance(schema, dict):
        return value
    if isinstance(value, dict):
        props = schema.get("properties", {})
        return {k:compact_runs(v, props[k]) if k in props else v for k,v in value.items()}
    if not isinstance(value, list) or not value:
        return value
    item = schema.get("items", {})
    rows = [compact_runs(row, item) for row in value]
    rule = schema.get("x-tc-run-length")
    if not rule or not all(isinstance(row, dict) for row in rows):
        return rows
    from jsonschema import Draft202012Validator
    key = rule["duration"]
    if any(type(row.get(key)) is not int or row[key] < 1 for row in rows):
        raise ValueError(f"Expected positive integer durations in {key}.")
    if sum(row[key] for row in rows) > rule["total"]:
        raise ValueError(f"Sum of {key} durations exceeds {rule['total']}.")
    validator = Draft202012Validator(item)
    result = []
    previous = None
    for row in rows:
        state = _run_state(row, key, rule.get("defaults", {}))
        if result and previous == state:
            merged = {**result[-1], key:result[-1][key] + row[key]}
            if validator.is_valid(merged):
                result[-1] = merged
                continue
        result.append(row)
        previous = state
    return result if Draft202012Validator(schema).is_valid(result) else rows


def _run_state(row, key, defaults):
    return _identity({**defaults, **{k:v for k,v in row.items() if k != key}})


def keyed_updates(schema):
    """Project finite, order-independent updates to object slots in a private grammar.

    Each target can be chosen at most once. Canonical validation still runs
    on the original row representation before any plan can be accepted.
    """
    slots = {}
    for branch in _calls(schema):
        fields = branch.get("properties", {})
        op = fields.get("op", {}).get("const")
        if not isinstance(op, str):
            continue
        for name, parent in fields.get("args", {}).get("properties", {}).items():
            if not isinstance(parent, dict):
                continue
            for group, array in parent.get("properties", {}).items():
                key = array.get("x-tc-keyed-update") if isinstance(array, dict) else None
                if not key:
                    continue
                item = array["items"]
                row = {k:v for k,v in item["properties"].items() if k != key}
                choices = item["properties"][key]["enum"]
                change = {**item, "properties":row,
                          "required":[k for k in item.get("required", ()) if k != key],
                          "minProperties":max(0, item.get("minProperties", 1)-1)}
                parent["properties"][group] = {
                    "type":"object", "additionalProperties":False,
                    "properties":dict.fromkeys(choices, change),
                    "required":array.get("x-tc-all-targets", []),
                    "minProperties":array.get("minItems", 0),
                    "maxProperties":min(len(choices), array.get("maxItems", len(choices)))}
                slots[op, name, group] = key
    return slots


def restore_updates(answer, slots):
    for call in answer.get("calls", ()):
        for (op, name, group), key in slots.items():
            if call.get("op") != op:
                continue
            payload = call.get("args", {}).get(name, {})
            if group in payload:
                payload[group] = [{**values, key:target} for target, values in payload[group].items()]


def document_updates(encoded, slots):
    """Use the same wire shape in documentation and the constrained decoder."""
    packet = json.loads(encoded)
    for doc in packet.get("tools", ()):
        for (op, name, group), key in slots.items():
            if doc["id"] != op:
                continue
            schema = doc.get("argument_contract", {}).get(name, {})
            props = schema.get("properties", {})
            if group not in props or not isinstance(props[group].get("items"), dict):
                continue
            array = props[group]
            row = array["items"]
            props[group] = {"type":"object", "description":
                f"Key by the exact existing {key}. Omit unchanged targets. One update per target.",
                "additionalProperties":{"type":"object","additionalProperties":False,
                    "properties":{k:v for k,v in row.get("properties", {}).items() if k != key},
                    "minProperties": max(0, row.get("minProperties",1)-1)}}
    return json.dumps(packet, separators=(",",":"), ensure_ascii=False)


def replay_extension(field, prior, documents):
    """A resettable observer can replay a prefix plus new inputs. Never continue a write."""
    op = prior["op"]
    doc = documents.get(op, {})
    key = (doc.get("observation") or {}).get("replay_from_start")
    inputs = prior.get("args", {})
    if not (doc.get("read_only") is True and key and isinstance(inputs.get(key), list) and inputs[key]):
        return None
    options = [v for v in field.get("items", {}).get("oneOf", ())
               if v.get("properties", {}).get("op", {}).get("const") == op]
    if len(options) != 1 or field.get("minItems", 0) > 1:
        return None
    spec = options[0]["properties"]["args"]
    seq = spec["properties"].get(key, {})
    if seq.get("type") != "array" or key not in spec.get("required", ()):
        return None
    count = len(inputs[key])
    if seq.get("maxItems", count+1) <= count:
        return None
    extra = {**seq,"minItems":1}
    if "maxItems" in seq:
        extra["maxItems"] -= count
    # No editable target, revision, flag or unrelated option in the delta.
    options[0]["properties"]["args"] = {"type":"object","additionalProperties":False,
                                           "properties":{key:extra},"required":[key]}
    field["items"]["oneOf"] = options
    field["maxItems"] = 1
    return key


def extend_probe(prior, call, key):
    if prior["op"] != call["op"] or set(call.get("args", {})) != {key}:
        raise ValueError("Only new replay inputs may extend the selected observation")
    inputs = prior["args"]
    return {**call,"args":{**inputs,key:inputs[key]+call["args"][key]}}


def snapshot_table(rows, key):
    """Keep all observed fields, including absent versus explicit null, outside the write syntax."""
    columns = [key, *sorted({k for row in rows for k in row if k != key})]
    return {"columns":columns, "records":[[row.get(k, {"absent":True}) for k in columns] for row in rows]}


def projected_delta(call, bindings, projections):
    """Filter provable no-ops from one independent update of a new, known object."""
    rule = bindings[call["op"]].get("generated_input") or {}
    args = call.get("args", {})
    source = args.get(rule.get("parameter"))
    patch = args.get(rule.get("payload"))
    if not isinstance(source, dict) or not isinstance(patch, dict):
        return call, 0
    state = projections.get(source.get("from_action"), {})
    for group, update in rule.get("update_collections", {}).items():
        if update not in patch or group not in state:
            continue
        if set(patch) - {update} and (group not in rule.get("independent_appends", ())
                                      or set(patch) - {update, group} or not patch.get(group)):
            continue
        key = rule["unique_collections"][group]
        before = {row[key]:row for row in state[group] if key in row}
        rows = patch[update]
        changed = []
        count = 0
        for row in rows:
            base = before.get(row.get(key))
            if base is None or len(row) <= 1:
                changed.append(row)
                continue
            diff = {k:v for k,v in row.items()
                    if k == key or k not in base or _identity(base[k]) != _identity(v)}
            if len(diff) < len(row):
                count += 1
            if len(diff) > 1:
                changed.append(diff)
        if count:
            reduced = dict(patch)
            if changed:
                reduced[update] = changed
            else:
                del reduced[update]
            if not reduced:
                return None, count
            return {**call,"args":{**args, rule["payload"]:reduced}}, count
    return call, 0


def unchanged_source(call, bindings, projections):
    """Find a pending producer for a value-only edit with no observable delta.

    Only a declared independent collection on newly generated state is
    eligible. No commands, additional arguments, assertions or existing
    assets may be silently discarded. Coverage still requires review.
    """
    binding = bindings[call["op"]]
    rule = binding.get("generated_input") or {}
    args = call.get("args", {})
    source = args.get(rule.get("parameter"))
    patch = args.get(rule.get("payload"))
    if (set(call) - {"op","args","why"} or binding.get("fixed_values")
            or set(args) != {rule.get("parameter"),rule.get("payload")}
            or not isinstance(source, dict) or set(source) != {"from_action","result_path"}
            or not isinstance(patch, dict) or len(patch) != 1):
        return None
    target = source["from_action"]
    state = projections.get(target)
    for group in rule.get("independent_appends", ()):
        update = rule.get("update_collections", {}).get(group)
        if state and state.get(group) and patch.get(update):
            delta, skipped = projected_delta(call, bindings, projections)
            if delta is None and skipped:
                return target
    return None


def repair_remainder(batch, bindings, projections):
    """Keep conflict-free independent rows in an unexecuted draft for the same target.

    Sequence-dependent records, ambiguous rows, scripts and mixed tool batches
    cannot be merged. The revised draft still needs full validation and review.
    """
    if len(batch) != 1:
        return {}
    call = batch[0]
    rule = bindings[call["op"]].get("generated_input")
    if not isinstance(rule, dict):
        return {}
    args = call.get("args", {})
    source = args.get(rule["parameter"])
    if not isinstance(source, dict) or not isinstance(source.get("from_action"), str):
        return {}
    state = projections.get(source["from_action"], {})
    payload = args.get(rule["payload"], {})
    kept = {}
    for group in rule.get("independent_appends", ()):
        key = rule["unique_collections"][group]
        if group not in state:
            continue
        before = {str(row[key]).casefold() for row in state[group] if key in row}
        rows = payload.get(group, ())
        ids = [str(row[key]).casefold() for row in rows if key in row]
        if len(set(ids)) != len(rows):
            continue
        safe = [row for row,name in zip(rows, ids) if name not in before]
        if safe:
            kept[group] = safe
    return kept


def isolate_row_delta(field, call, bindings, projections, retained):
    """Expose only the update slot for an unambiguous append collision.

    Never infer edits for a pre-existing asset. Only an explicitly selected
    output of a pending creation with declared independent records is eligible.
    """
    rule = bindings[call["op"]].get("generated_input") or {}
    if not rule.get("independent_appends"):
        return {}
    args = call["args"]
    source = args[rule["parameter"]]["from_action"]
    state = projections.get(source)
    if not state:
        return {}
    payload = args[rule["payload"]]
    for group in rule["independent_appends"]:
        update = rule.get("update_collections", {}).get(group)
        if not update or not payload.get(group) or set(payload) - {group, update}:
            continue
        key = rule["unique_collections"][group]
        names = {row[key] for row in state.get(group, ())}
        missing = [row for row in payload[group] if row[key] in names]
        targets = [row[key] for row in missing]
        prior = [row[key] for row in payload.get(update, ())]
        if (not targets or len(set(targets + prior)) != len(targets + prior)
                or not set(prior) <= names
                or len(missing) + len(retained.get(group, ())) != len(payload[group])):
            continue
        variants = field["items"]["oneOf"]
        if len(variants) != 1:
            return {}
        spec = variants[0]["properties"]["args"]["properties"][rule["payload"]]
        slot = spec["properties"][update]
        if slot.get("x-tc-keyed-update") != key:
            return {}
        spec.update(properties={update:slot}, required=[update])
        slot["items"]["properties"][key]["enum"] = targets
        slot["minItems"] = slot["maxItems"] = len(targets)
        slot["x-tc-all-targets"] = targets
        if prior:
            retained[update] = payload[update]
        return {"field":update,"targets":{row[key]:{k:v for k,v in row.items() if k!=key} for row in missing},
                "rule":"Return only changes on these targets. Other independent rows are preserved. "
                       "If the requested edit cannot be expressed, report a blocker."}
    return {}


def combine_repair(batch, original, bindings, kept):
    if not kept or len(batch) != 1 or batch[0]["op"] != original["op"]:
        return batch
    call = batch[0]
    rule = bindings[call["op"]]["generated_input"]
    args = call.get("args", {})
    target, payload = rule["parameter"], rule["payload"]
    if args.get(target) != original["args"][target] or not isinstance(args.get(payload), dict):
        return batch
    updated = dict(args[payload])
    for group, rows in kept.items():
        source_group = next((k for k,v in rule.get("update_collections", {}).items() if v == group), group)
        key = rule["unique_collections"][source_group]
        changes = updated.get(group, [])
        replaced = {str(row[key]).casefold() for row in changes}
        updated[group] = [row for row in rows if str(row[key]).casefold() not in replaced] + changes
    return [{**call, "args":{**args, payload:updated}}]


@dataclass
class _Frame:
    value: dict | list
    schema: dict
    key: str | None = None
    seen: set = field(default_factory=set)
    elapsed: int = 0
    existing: set | None = None

    def check_append(self, key, value):
        rule = self.schema.get("x-tc-append")
        if not rule or key != rule["identity"] or not isinstance(value, str):
            return
        if self.existing is None:
            self.existing = {v.casefold() for v in rule["existing"]}
        if value.casefold() in self.existing:
            raise RepeatedTarget(
                f"{key} {value!r} already exists. Use {rule['update']} for changes only. "
                "Omit unchanged members and append only new members.")

    def check_run(self, row):
        """Only for runs whose contract explicitly makes adjacent equal states mergeable."""
        rule = self.schema.get("x-tc-run-length")
        if not isinstance(rule, dict) or not isinstance(row, dict):
            return
        key = rule.get("duration")
        total = rule.get("total")
        defaults = rule.get("defaults", {})
        if (not isinstance(key, str) or type(total) is not int or not isinstance(defaults, dict)
                or type(row.get(key)) is not int or row[key] <= 0):
            return
        self.elapsed += row[key]
        if self.elapsed > total:
            raise RepeatedTarget(f"Sum of {key} durations exceeds {total}. Supply durations, never indexes.")
        def state(item):
            return _run_state(item, key, defaults)
        if len(self.value) >= 3 and self.schema.get("minItems", 0) <= 1:
            tail = self.value[-3:]
            if all(isinstance(v, dict) and v.get(key) == row[key] and state(v) == state(row)
                   for v in tail):
                from jsonschema import Draft202012Validator
                combined = {**row, key:row[key] * 4}
                if Draft202012Validator(self.schema.get("items", {})).is_valid(combined):
                    raise RepeatedTarget(f"Repeated unchanged input. Combine equal states by adding {key} "
                                         "durations. Preserve the full requested time and all state changes.")
        # A counter in the duration field expands quadratically, even though
        # the simulated input never changes. Ordinary time series are exempt.
        if len(self.value) >= 2:
            a, b = self.value[-2:]
            if (isinstance(a, dict) and isinstance(b, dict) and a.get(key) == row[key]-2
                    and b.get(key) == row[key]-1 and state(a) == state(b) == state(row)):
                raise RepeatedTarget(f"Unchanged inputs with increasing {key}. Use a single duration "
                                     "for each uninterrupted input. Start a new row only when the state changes.")


class PlanStream:
    """Incremental early rejection only. The real decoder validates completed replies.

    Track schema positions as public JSON arrives. Do not match arbitrary repeated
    substrings, inspect reasoning, or assume that arrays such as keyframes are sets.
    """
    def __init__(self, schema):
        self.tools = {c["properties"]["op"]["const"]: c["properties"]["args"]
                      for c in _calls(schema) if isinstance(c, dict)
                      and "args" in c.get("properties", {})
                      and isinstance(c["properties"].get("op"), dict)
                      and isinstance(c["properties"]["op"].get("const"), str)}
        self.definitions = schema.get("$defs", {})
        self.schema = {"properties":{"calls":{"items":{"call":True}}}}
        self.stack = []
        self.token = []
        self.quoted = self.escape = False

    def _child(self):
        if not self.stack:
            return self.schema
        top = self.stack[-1]
        if isinstance(top.value, list):
            return top.schema.get("items", {})
        if top.schema.get("call") and top.key == "args":
            return self.tools.get(top.value.get("op"), {})
        if "properties" not in top.schema:
            # Track nested constraints only when the decoder branches agree.
            options = [v["properties"][top.key] for v in top.schema.get("oneOf", ())
                       if isinstance(v, dict) and top.key in v.get("properties", {})]
            if options and all(v == options[0] for v in options):
                return options[0]
        return top.schema.get("properties", {}).get(top.key, {})

    def _put(self, value):
        if not self.stack:
            return
        top = self.stack[-1]
        if isinstance(top.value, dict):
            if top.key is None:
                if not isinstance(value, str):
                    raise ValueError
                if value in top.value:
                    raise RepeatedTarget("Repeated object key. Supply each property or named update once.")
                top.key = value
            else:
                if len(self.stack) >= 2 and isinstance(self.stack[-2].value, list):
                    self.stack[-2].check_append(top.key, value)
                top.value[top.key] = value
                top.key = None
        else:
            top.check_run(value)
            key = top.schema.get("x-tc-unique-by")
            if key and isinstance(value, dict) and key in value:
                identity = _identity(value[key])
            elif top.schema.get("uniqueItems"):
                identity = _identity(value)
            else:
                top.value.append(value)
                return
            if identity in top.seen:
                raise RepeatedTarget("Repeated row in a unique collection. Supply one complete row per target.")
            top.seen.add(identity)
            top.value.append(value)

    def _flush(self):
        if self.token:
            self._put(json.loads("".join(self.token)))
            self.token.clear()

    def feed(self, text):
        if not self.tools:
            return
        try:
            for char in text:
                if self.quoted:
                    self.token.append(char)
                    if self.escape:
                        self.escape = False
                    elif char == "\\":
                        self.escape = True
                    elif char == '"':
                        self.quoted = False
                        self._flush()
                elif char == '"':
                    self.quoted = True
                    self.token.append(char)
                elif char in "{}[],: \r\n\t":
                    self._flush()
                    if char in "{[":
                        schema = self._child()
                        if isinstance(schema, dict) and isinstance(schema.get("$ref"), str):
                            ref = schema["$ref"]
                            if ref.startswith("#/$defs/") and len(schema) == 1:
                                schema = self.definitions.get(ref[8:], schema)
                        self.stack.append(_Frame({} if char == "{" else [], schema if isinstance(schema, dict) else {}))
                    elif char in "]}":
                        self._put(self.stack.pop().value)
                else:
                    self.token.append(char)
        except (ValueError, TypeError, IndexError, RecursionError):
            # Unsupported or malformed JSON is handled by canonical validation.
            self.tools.clear()

