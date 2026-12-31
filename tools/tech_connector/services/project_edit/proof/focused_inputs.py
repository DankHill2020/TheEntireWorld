"""Design independent examples and bind literal arguments to the approved signature."""
from __future__ import annotations

import ast
import json
import re

from tech_connector.services.project_edit.proof.example_values import (
    normalize_example_input as _canonical_probe_input,
    build_expected_mapping as _mapping_prediction,
    read_example_value as _probe_value,
    expected_result_fields as _return_schema,
    combine_result_fields as _assembled_return,
    choose_list_item_type as _probe_list_type,
    choose_record_format as _record_probe_shape,
    _ProbeShapeError as _ProbeShapeError,
    is_list_annotation as _list_hint,
)


def _preservation_targets(clauses):
    """User-specified no-change cases need a distinguishing input of their own."""
    return {key: value for key, value in clauses.items()
            if re.search(r"\b(?:unchanged|untouched|unmodified|intact|as[- ]is)\b", value, re.I)
            and re.search(r"\b(?:leave|remain|keep|return|preserve|stay|pass)\b", value, re.I)}


def _probe_type_guidance(functions):
    """Keep references consistent across literal arguments, without coercing actual data."""
    for fn in functions:
        hints = [arg.annotation for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)]
        names = {hint.id for hint in hints if isinstance(hint, ast.Name)}
        if names & {"list", "tuple", "dict", "set"} or any(isinstance(h, ast.Subscript) for h in hints):
            if "str" in names:
                return ("Use simple alphabetic labels for text identifiers unless the request specifies "
                        "a format. Keep each identifier's value and type identical everywhere it is "
                        "referenced, including inside records and sets. Do not implicitly convert "
                        "between numbers and strings. ")
    return ""


def _joint_requirements(request, source, targets):
    """Keep the request authoritative when focus spans omit conjunctions or shared qualifiers."""
    packet = {"requirements": targets, "source_context": source}
    if " ".join(targets.values()) != request:
        packet["original_request"] = request
    return packet


def _callable_signature(fn):
    result = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
    return f"{fn.name}({ast.unparse(fn.args)}){result}"


_COLLECTION_GUIDANCE = (
    " Distinguish inputs, working state and outputs. Preserve unrelated fields when updating "
    "a record. Separate per-item, per-group and global operations. Perform each at its stated "
    "scope and in dependency order. Track counts and amounts in their own units. "
    "Use the request to distinguish empty, impossible and exactly satisfied cases."
)


def _design_initial_probes(
    workflow, route, source, units, clauses, *, ask, diagnose,
    shared_rules=None, echoed=None, strategy=None, owner=None, layout=None,
):
    """Derive test ideas from the request *before* the model sees a proposed fix.

    These are untrusted examples for inspection only. No imports, evaluation,
    generated tests, file access, or expansion of the approved manifest.
    """
    if len(units) < 3:
        return []
    names = ("clause", "example", "expected")
    sample = {"type": "object", "required": list(names), "additionalProperties": False,
              "properties": {key: {"type": "string", "minLength": 1, "maxLength": 300}
                             for key in names}}
    # Use stable references instead of paying to regenerate requirement text.
    # Longer units still allow an exact short excerpt without dropping any text.
    indexed = all(len(unit) <= 300 for unit in units)
    if indexed:
        sample["properties"]["clause"] = {"type": "string", "enum": list(clauses)}
    citation = ("Cite the ID of the requirement actually exercised, counting request units from c1."
                if indexed else "Copy a short clause verbatim for each.")
    schema = {"type": "object", "additionalProperties": False, "required": ["probes"],
              "properties": {"probes": {"type": "array", "items": sample,
                                        "minItems": 2, "maxItems": 2}}}
    functions = [fn for fn in ast.parse(source).body if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))]
    signatures = [_callable_signature(fn) for fn in functions]
    packet = {"request_units": units, "signatures": signatures}
    signature = None
    tuple_fields = None
    record_fields = None
    mapping_result = False
    tuple_return = {}
    declared_parts = ()
    choices = {}
    relations = {}
    exceptions = {}
    flow_only = False
    if shared_rules is not None:
        # Keep the full source and every requirement in view. The exact text
        # is already a valid rule unless an interaction needs clarification.
        packet = _joint_requirements(workflow.user_prompt, source, clauses)
        citation = (
            "First turn each requirement into a compact implementation plan. For each rule "
            "write a Python expression, predicate or state update using the declared arguments. "
            "Use consistent local names. Distinguish the initial state from effects of each step. "
            "Resolve interacting constraints together. Use = only for background or literal facts. "
            "Do not copy sentences or put example values in the rules. "
            "For probes cite the ID whose behavior determines the result, never the background.")
        schema["properties"] = {"rules": {"type": "object", "required": list(clauses),
            "additionalProperties": False, "properties": {key: {"type": "string", "minLength": 1}
                                                         for key in clauses}}, **schema["properties"]}
        schema["required"].insert(0, "rules")
        if strategy is not None:
            # Bind data flow across clauses, before the model gets the
            # opportunity to mechanically repeat the sentence identifiers.
            phases = ["initial_state", "traversal", "guards", "state_changes", "result"]
            algorithm = {"type": "object", "additionalProperties": False, "required": phases,
                         "properties": {name: {"type": "string", "minLength": 1} for name in phases}}
            schema["properties"] = {"algorithm": algorithm, **schema["properties"]}
            schema["required"].insert(0, "algorithm")
            from tech_connector.services.project_edit.source.single_declaration import direct_owner
            owner = owner or direct_owner(source, workflow.user_prompt)
            args = owner.args
            params = [a.arg for a in args.posonlyargs + args.args]
            from tech_connector.services.project_edit.source import tuple_contracts
            unary_stream = tuple_contracts.nested_sequence(owner,workflow.user_prompt)
            unary_records = len(params) == 1 and tuple_contracts.row_shapes(owner, workflow.user_prompt)
            if ((unary_stream or unary_records or 2 <= len(params) <= 8) and not (args.vararg or args.kwarg or args.kwonlyargs
                                               or args.defaults)):
                signature = (owner.name, params)
                sample["properties"]["example"] = {
                    "type": "object", "required": params, "additionalProperties": False,
                    "properties": {name: {"type": "string", "minLength": 1} for name in params}}
            citation = (
                "Design a single algorithm. For each phase write a precise expression using the "
                "actual parameter names. In initial_state specify how to derive working values "
                "from each input, including the effects of individual fields. Do not list types. "
                "For read-only inputs, name the private state to change instead. "
                "Account for existing state and all effects of earlier steps. "
                "Distinguish declared data fields from scalar parameters and derived values. "
                "Respect all ordering and preservation rules. Link each clause to the phase "
                "that implements it. Use '=' for context. No example data in the plan. "
                "Cite the exercised clause ID."
            )
            if signature:
                citation += (" For each example supply one Python literal per parameter. "
                             "Use every collection nonempty in at least one probe. Include data "
                             "where ignoring prior state would change the result. "
                             "Make the second input different from the first.")
                from tech_connector.services.project_edit.source import tuple_contracts
                widths = tuple_contracts.layouts(owner, workflow.user_prompt)
                inherited = tuple_contracts.source_columns(owner) if not widths and not layout else {}
                if inherited:
                    widths = {k:len(v) for k,v in inherited.items()}
                replay = tuple_contracts.replay_contract(owner,workflow.user_prompt)
                if replay and not layout and not widths:
                    flow_only = True
                    strategy["replay"] = replay
                    packet = {"request":workflow.user_prompt, "signature":_callable_signature(owner),
                              "state_and_events":replay}
                    tuple_fields = tuple_contracts.replay_fields(owner,replay)
                    del schema["properties"]["rules"],schema["properties"]["probes"]
                    schema["required"] = ["algorithm","ordinary","boundary"]
                    sample["properties"]["clause"] = {"enum":units}
                    sample["properties"]["example"]["properties"] = tuple_fields
                    for label in ("ordinary","boundary"):
                        schema["properties"][label] = sample
                    citation = ("Create two small independent examples of ordered state changes. "
                                "Encode all inputs as native JSON. Use the specified record order. "
                                "For ordinary use multiple distinct operations, each acting on "
                                "the state produced by the prior one. Use a single event for boundary. "
                                "Cite a complete sentence governing the final state. No examples in code.")
                elif widths and not layout:
                    nested_rows = tuple_contracts.nested_columns(owner, workflow.user_prompt)
                    tuple_fields = tuple_contracts.example_schema(
                        owner, widths, nested_rows,
                        item_type=tuple_contracts.sample_item_type(owner, workflow.user_prompt) if nested_rows else None)
                    sample["properties"]["example"]["properties"] = tuple_fields
                    # Give the planner intact sentences and the actual interface, not the
                    # existing broken body or fragments with inherited negations removed.
                    packet = {"task": workflow.user_prompt, "signature": _callable_signature(owner),
                              "tuple_widths": widths}
                    # An example author cannot supply the implementation being tested.
                    flow_only = True
                    outputs = tuple_contracts.declared_outputs(owner, workflow.user_prompt)
                    if outputs:
                        packet["result_fields"] = outputs
                    del schema["properties"]["probes"]
                    schema["required"].remove("probes")
                    for kind in ("ordinary", "boundary"):
                        schema["properties"][kind] = sample
                        schema["required"].append(kind)
                    del schema["properties"]["rules"]
                    schema["required"].remove("rules")
                    sample["properties"]["clause"] = {"enum": [s for s in units if len(s) <= 300]}
                    citation = (
                        "Design two independent checks. First exercise a calculation on several "
                        "records with the query strictly inside the valid domain after all filters. "
                        "Choose small values making the answer exact, different from every input record "
                        "where possible. Then design a boundary check. Cite the operation tested, "
                        "not a type declaration. Encode input tuples as arrays. Expected is a Python "
                        "literal preserving tuple order or a bare exception type. No implementation.")
                    if (parts := tuple_contracts.output_parts(owner,workflow.user_prompt)):
                        packet["results_in_order"] = parts
                        packet["input_columns"] = tuple_contracts.row_shapes(owner,workflow.user_prompt)
                        citation = ("Create two small independent examples for a function returning "
                                    "multiple collections. Use small, distinct identifiers and small "
                                    "quantities. Ordinary: exercise interactions between two records. "
                                    "Boundary: exercise an exclusion or failure. Derive the processing "
                                    "order FIRST including priorities and ties. Apply each effect "
                                    "before the next. Account for every record exactly as specified. "
                                    "Return expected as a Python tuple literal in declared order, "
                                    "including all empty outputs. Cite the rule exercised. "
                                    "Prefer short text identifiers, keep all quantities small "
                                    "and use only one excluded record in the boundary example.")
                    if unary_records:
                        packet["input_columns_in_order"] = unary_records
                        citation = ("Design two independent checks. Encode positional input records "
                                    "as JSON arrays. Exercise interacting records and separately "
                                    "a boundary. Cite the relevant rule and predict the whole "
                                    "Python literal or exception type. No implementation.")
                    if projected := tuple_contracts.output_columns(owner,workflow.user_prompt):
                        packet["input_columns_in_order"] = tuple_contracts.row_shapes(owner,workflow.user_prompt)
                        packet["output_tuple_columns"] = projected
                        if origins := tuple_contracts.projection_sources(owner,workflow.user_prompt):
                            packet["field_sources"] = origins
                            packet["projected_rows"] = list(projected)
                            stream = next(iter(widths))
                            expected = tuple_contracts.example_schema(owner, {stream:len(projected)})[stream]
                            sample["properties"]["expected"] = expected
                            import copy
                            for label, low, high in (("ordinary", 2, 4), ("boundary", 1, 1)):
                                item = copy.deepcopy(sample)
                                item["properties"]["example"]["properties"][stream].update(
                                    minItems=low,maxItems=high)
                                schema["properties"][label] = item
                            citation = ("Construct a valid ordinary case with interacting records "
                                        "and a different single-record boundary. Encode input and output records as arrays in "
                                        "declared order. For absent values use null. Cite the rule exercised.")
                        else:
                            citation += (" Return expected as a Python list of tuples, preserving scalar types. "
                                         "Independently derive the number of output rows and their order "
                                         "from the requested output domain. Exercise a successful boundary "
                                         "separately from invalid inputs.")
                    if inherited:
                        packet["input_columns_in_order"] = inherited
                        citation = ("Construct two small valid calls. Return input values as native data. "
                                    "Use the indicated column order for record arrays. Exercise a "
                                    "nontrivial interaction of rules with at least one record, then "
                                    "a different boundary condition. Derive the whole return in "
                                    "execution order. Use a Python literal or bare exception name as "
                                    "expected. Cite one exact source instruction per test.")
                        if column := tuple_contracts.selected_column(owner):
                            packet["existing_return_shape"] = column
                            citation += (" Match each result item to the selected field of an actual "
                                         "input row unless the request changes the result type. For "
                                         "ordinary exercise several steps crossing a boundary and "
                                         "repeated field values. For boundary isolate a different rule. "
                                         "Trace each intermediate state before predicting the return.")
                    if tuple_contracts.alternative_results(workflow.user_prompt):
                        from tech_connector.services.prompt.request_evidence import priority_clauses
                        packet["columns"] = tuple_contracts.row_shapes(owner, workflow.user_prompt)
                        citation = ("Create two small independent examples for different return branches. "
                                    "For ordinary construct valid inputs reaching the main result. For "
                                    "boundary exercise the alternate return. Derive every output solely "
                                    "from the supplied input records. Check every dependency you use is "
                                    "actually present and eligible. Encode tuples and sets as arrays for "
                                    "inputs only. Expected is the complete returned Python literal. Cite "
                                    "the exact sentence defining each branch.")
                        if ranks := priority_clauses(workflow.user_prompt):
                            packet["ranked_selection"] = ranks
                            citation += (" A ranking test needs competing complete candidates. Put a "
                                         "worse choice first and the winner later. For boundary ensure "
                                         "the set constraint actually changes what is available.")
                    if nested_rows:
                        packet["input_records"] = nested_rows
                        # Prevent identical input shapes from eliding an entire
                        # level of iteration in both independent examples.
                        import copy as _copy
                        for label in ("ordinary","boundary"):
                            spec = _copy.deepcopy(sample)
                            schema["properties"][label] = spec
                            for key in nested_rows:
                                array = spec["properties"]["example"]["properties"][key]
                                if label == "ordinary":
                                    array["minItems"] = 2
                                else:
                                    array["maxItems"] = 1
                        citation = ("Exercise two different properties. Ordinary must combine "
                                    "two small valid records under the normal rule. Choose small "
                                    "values (0, 1, 2) and single-letter strings where appropriate. "
                                    "Test precedence by making two elements compete if applicable. "
                                    "Boundary must isolate a different edge condition on at most "
                                    "one record. Encode positional tuples by field name and list columns "
                                    "as arrays. Expected is a complete Python literal with all "
                                    "return parts. Cite the exact sentence that determines each result.")
                elif unary_stream:
                    import copy as _copy
                    flow_only = True
                    strategy["nested_sequence"] = list(unary_stream)
                    packet = {"request":workflow.user_prompt,"signature":_callable_signature(owner)}
                    tuple_fields = {**tuple_contracts.example_schema(owner,{}), **unary_stream}
                    del schema["properties"]["rules"],schema["properties"]["probes"]
                    schema["required"] = ["algorithm","ordinary","boundary"]
                    for label in ("ordinary","boundary"):
                        spec = _copy.deepcopy(sample)
                        schema["properties"][label] = spec
                        spec["properties"]["clause"] = {"enum":units}
                        fields = spec["properties"]["example"]["properties"] = _copy.deepcopy(tuple_fields)
                        fields[next(iter(unary_stream))]["minItems" if label=="ordinary" else "maxItems"]=2 if label=="ordinary" else 1
                        for param in fields.values():
                            if param.get("type")=="boolean":
                                param["enum"] = [label=="ordinary"]
                    citation = ("Create two independent examples as native arrays of arrays. "
                                "Exercise an interaction across multiple nonempty rows in ordinary. "
                                "Exercise a distinct boundary in one row. Include a repeated value "
                                "in different positions. Return the exact Python literal as expected.")
                    if columns := tuple_contracts.output_columns(owner,workflow.user_prompt):
                        packet["projected_rows"] = list(columns)
                        stream = next(iter(unary_stream))
                        expected = tuple_contracts.example_schema(owner, {stream:len(columns)})[stream]
                        for label in ("ordinary","boundary"):
                            schema["properties"][label]["properties"]["expected"] = expected
                        citation = ("Use tiny distinct inputs for independent calculations. Ordinary: "
                                    "two short rows. Boundary: one short row. Use native JSON arrays "
                                    "for input and output rows in declared order. Choose nonempty "
                                    "examples you can calculate exactly.")
                elif layout or (strategy and strategy.get("record_inputs")) or sum(_list_hint(a.annotation) or isinstance(a.annotation, ast.Name)
                         and a.annotation.id in ("dict", "set", "tuple") for a in args.posonlyargs + args.args) >= 2:
                    # Never ask for a paraphrase of the known broken body. Separate
                    # a normal example from its counterexample in the wire protocol.
                    flow_only = True
                    packet = {"request":workflow.user_prompt, **(layout or {}),
                              "interface":_callable_signature(owner)}
                    if layout:
                        tuple_fields = tuple_contracts.example_schema(
                            owner, {key: len(names) for key, names in layout["record_fields"].items()})
                        sample["properties"]["example"]["properties"] = tuple_fields
                    del schema["properties"]["rules"]
                    schema["required"].remove("rules")
                    del schema["properties"]["probes"]
                    schema["required"].remove("probes")
                    sample["properties"]["clause"] = {"enum":units}
                    from tech_connector.services.prompt.literal_function_probe import _ERRORS
                    if not layout:
                        for unit in units:
                            if re.search(r"\b(?:never|don't|do not|without|instead of)\b", unit, re.I):
                                continue
                            for name in sorted(_ERRORS):
                                if re.search(r"\b(?:rais(?:e[sd]?|ing)|throw(?:s|ing)?|reject\w*"
                                             r"\b[^.!?]*?\bwith)\s+(?:an?\s+)?\x60?" + name + r"\b", unit, re.I):
                                    exceptions[unit] = name
                    raises = sorted(set(exceptions.values()))
                    for prop in ("ordinary","boundary"):
                        spec = {**sample, "properties": dict(sample["properties"])}
                        if layout:
                            # Exercise traversal across rows and a transition in isolation.
                            # Different input sizes make duplicate examples impossible.
                            stream, = layout["record_fields"]
                            limits = {"minItems": 2} if prop == "ordinary" else {"minItems": 1, "maxItems": 1}
                            fields = {**tuple_fields, stream: {**tuple_fields[stream], **limits}}
                            spec["properties"]["example"] = {**sample["properties"]["example"],
                                                               "properties": fields}
                        if exceptions:
                            cited = list(exceptions) if prop == "boundary" else [
                                unit for unit in units if unit not in exceptions]
                            spec["properties"]["clause"] = {"enum": cited or units}
                            if prop == "boundary":
                                spec["properties"]["expected"] = {"enum": raises}
                        schema["properties"][prop] = spec
                        schema["required"].append(prop)
                    if not layout:
                        from tech_connector.services.project_edit.source.input_coverage import role_choices, output_relations
                        holder = strategy.get("record_argument") if strategy else None
                        if holder:
                            # Use the native literal notation on both sides. Synthetic
                            # wrapper fields can leak into the predicted return value.
                            packet.update(record_argument=holder, nested_lists=strategy["nested_lists"])
                            if strategy.get("sample_fields"):
                                record_fields = tuple_contracts.sample_record_fields(owner, strategy)
                                for prop in ("ordinary","boundary"):
                                    spec = schema["properties"][prop]
                                    spec["properties"]["example"]["properties"][holder] = {
                                        "type":"object", "properties":record_fields,
                                        "required":list(record_fields), "additionalProperties":False}
                                packet["sample_fields"] = strategy["sample_fields"]
                        elif strategy and strategy.get("record_inputs"):
                            packet["dictionary_rows"] = strategy["record_inputs"]
                        else:
                            choices = role_choices(owner)
                            relations = output_relations(owner, workflow.user_prompt)
                        if relations:
                            field = {"type":"object", "required":list(relations), "additionalProperties":False,
                                     "properties":{k:{"enum":v} for k,v in relations.items()}}
                            schema["properties"] = {"output_constraints":field, **schema["properties"]}
                            schema["required"].insert(0, "output_constraints")
                            packet["output_measures"] = list(relations)
                        if choices:
                            packet["role_options"] = choices
                            roles = {"type":"object", "required":list(choices), "additionalProperties":False,
                                     "properties":{k:{"enum":v} for k,v in choices.items()}}
                            schema["properties"] = {"input_roles":roles, **schema["properties"]}
                            schema["required"].insert(0, "input_roles")
                    citation = (("Identify the unit or reference of each input from the request and "
                                 "signature before designing examples. Use other or unknown if unclear. "
                                 if choices else "") + (
                        "Identify the direction of each parameter bound. Choose independent constraints "
                        "on the successful result only when stated. Otherwise choose unspecified. "
                        if relations else "") + _COLLECTION_GUIDANCE +
                        " For ordinary, give the smallest nontrivial successful "
                        "interaction. Compute the full output, including every requested item. "
                        "Then give a DIFFERENT example exercising " + (" or ".join(raises) if raises else "a boundary")
                        + ". Encode each argument and expected return as Python literal strings. "
                        "Use Python set literals like {1} or set(). No constructors with arguments. "
                        "If an exception is required give its bare type only. Check each example "
                        "reaches the condition it tests. Cite one supporting sentence per example.")
    if flow_only:
        # The caller owns binding and iteration. Never ask the probe generator to
        # also design the implementation, which leaks its test values to the writer.
        del schema["properties"]["algorithm"]
        schema["required"].remove("algorithm")
    if (flow_only and owner and not tuple_fields and not layout and not record_fields
            and not packet.get("dictionary_rows") and not packet.get("record_argument")
            and (native_args := tuple_contracts.scalar_collections(owner))):
        tuple_fields = native_args
        for label in ("ordinary","boundary"):
            schema["properties"][label]["properties"]["example"]["properties"] = native_args
        citation = ("Construct two independent small tests, each citing an exact sentence. "
                    "Ordinary should exercise interaction of two elements with nonempty prior state. "
                    "For boundary, isolate one conditional rule with the smallest meaningful input. "
                    "Trace each rule in order, keeping returned values separate from internal keys. "
                    "Encode lists and sets as arrays, scalars as native JSON. Expected is a complete "
                    "Python return literal preserving types and order. No implementation.")
    if layout and flow_only:
        packet["source_shape"] = tuple_contracts.source_shape(owner, layout)
        citation = ("Exercise order with two interacting records in ordinary. For boundary test one "
                    "record against existing nonempty state. Use only valid inputs. "
                    "Trace each change from the initial state before predicting complete Python return "
                    "values. Use the declared record fields in order. Encode input record tuples "
                    "and sets as arrays, mappings as arrays of key/value entries. Expected is a "
                    "complete Python literal string preserving container types and order. "
                    "Cite the original sentence exercised by each example. No implementation.")
    if "record_argument" in packet:
        packet["return_type"] = ast.unparse(owner.returns) if owner.returns else "see request"
        citation = ("Design two small calls, each exercising one rule from the request. "
                    "For each parameter give a Python literal string, using actual dictionaries, "
                    "lists and tuples. For ordinary, pick one record with populated lookups. "
                    "For boundary, ensure a real record reaches the cited condition. Use the "
                    "same key values and types across related parameters. Trace every step. "
                    "Predict the complete Python return literal including all fields, or the "
                    "bare exception type. Cite the rule that determines that value.")
        if record_fields:
            citation += (f" Encode {packet['record_argument']} as a JSON object with arrays for "
                         "tuple entries. Other arguments and expected stay Python literal strings.")
    if flow_only and owner is not None:
        hint = owner.returns.value if isinstance(owner.returns, ast.Subscript) else owner.returns
        mapping_result = isinstance(hint, ast.Name) and hint.id == "dict" and "ordinary" in schema["properties"]
        mixed = tuple_contracts.returned_containers(owner, workflow.user_prompt, tuple_fields)
        tuple_return = mixed or tuple_contracts.returned_inputs(owner, workflow.user_prompt, tuple_fields)
        if tuple_return:
            linked_columns = tuple_contracts.linked_columns(owner, workflow.user_prompt)
            if linked_columns:
                tuple_fields = tuple_contracts.example_schema(
                    owner, tuple_contracts.layouts(owner, workflow.user_prompt), linked_columns)
                packet["named_columns"] = linked_columns
                for label in ("ordinary","boundary"):
                    schema["properties"][label]["properties"]["example"]["properties"] = tuple_fields
                packet["ordinary_initial_state"] = {
                    name: "Use this argument as the starting value before applying the first record."
                    for name, field in tuple_return.items() if field.get("type") != "array"}
                citation += (" For every valid record, update ALL affected fields before "
                             "considering the next record. Predict the final snapshot, not a prefix. "
                             "Use column names to encode input rows. Bind references to concrete "
                             "parameter values with matching types. The ordinary example must satisfy "
                             "all preconditions, including those involving current state. Use the "
                             "boundary example for invalid inputs.")
            ordinary = dict(schema["properties"]["ordinary"])
            ordinary["properties"] = dict(ordinary["properties"], expected={
                "type":"object","properties":tuple_return,"required":list(tuple_return),
                "additionalProperties":False})
            schema["properties"]["ordinary"] = ordinary
            packet["ordinary_return_in_order"] = list(tuple_return)
            citation += (" For ordinary.expected encode all resulting values by parameter name, "
                         "using the same representation as the inputs. For boundary.expected "
                         "use the native Python return literal or bare exception name.")
            if mixed and not exceptions:
                import copy
                second = copy.deepcopy(ordinary)
                ordinary_args = copy.deepcopy(tuple_fields)
                for spec in ordinary_args.values():
                    if spec.get("type") == "array":
                        spec["minItems"] = 1
                streams = tuple_contracts.row_shapes(owner, workflow.user_prompt)
                if len(streams) == 1:
                    stream, = streams
                    ordinary_args[stream].update(minItems=2, maxItems=4)
                    second["properties"]["example"]["properties"][stream].update(minItems=1, maxItems=1)
                    packet["sample_sizes"] = {"ordinary": "two to four records", "boundary":"one record"}
                ordinary["properties"]["example"] = {"type":"object","properties":ordinary_args,
                    "required":list(ordinary_args),"additionalProperties":False}
                schema["properties"]["boundary"] = second
                packet["input_columns_in_order"] = tuple_contracts.row_shapes(owner, workflow.user_prompt)
                from tech_connector.services.prompt.request_evidence import positional_domains, branch_dependencies
                packet["position_sets"] = positional_domains(workflow.user_prompt, list(tuple_fields))
                packet["branches"] = branch_dependencies(workflow.user_prompt)
                if access := tuple_contracts.indexed_access(owner, workflow.user_prompt):
                    packet["available_for_computations"] = access
                    packet["zero_based_index_rule"] = ("A masked row does not participate in any "
                                                       "calculation. Distinguish absence from zero.")
                citation = ("Design two small distinct calls. Use JSON arrays of field values for rows, "
                            "arrays of key/value entries for mappings and arrays of values for sets, "
                            "for inputs and both expected outputs. Exercise a nontrivial successful "
                            "operation with every input nonempty first, then an alternative branch "
                            "with a different outcome. Respect all input exclusions. "
                            "Use small values. Track each row at its original index. For evolving state "
                            "start with a permitted operation, apply its effects before considering "
                            "the next. Cite the exact behavioral sentence.")
            if strategy and strategy.get("replay") and not exceptions:
                schema["properties"]["boundary"] = ordinary
                packet["representation_rules"] = [u for u in units if re.search(
                    r"\b(?:None|null|sentinel|empty)\b|(?<!\w)-\d+",u)]
                citation = ("Observe the representation rules for each state field separately. "
                            "Never substitute a numeric index sentinel for a missing collection element. "
                            "Build two independent tests for the state machine. Encode arrays "
                            "as JSON arrays of values, events as arrays of tuple fields, "
                            "and BOTH expected results as final state objects. For ordinary "
                            "apply one valid state-changing record. For boundary apply a different "
                            "record that exercises an explicit edge condition. Use minimal data. "
                            "Derive every state value after the record, preserving unaffected values. "
                            "Cite the exact sentence specifying that operation.")
        elif tuple_fields and "ordinary" in schema["properties"] and (
                declared_parts := tuple_contracts.declared_outputs(owner, workflow.user_prompt)):
            ordinary = dict(schema["properties"]["ordinary"])
            ordinary["properties"] = dict(ordinary["properties"], expected=_return_schema(declared_parts))
            schema["properties"]["ordinary"] = ordinary
            packet["ordinary_return_in_order"] = declared_parts
            citation += (" For ordinary.expected supply one Python literal per named output. "
                         "Preserve record shapes, including any extra payload columns. "
                         "Boundary.expected remains a Python literal or bare exception class.")
        from tech_connector.services.prompt.request_evidence import snapshot_requirements
        if state_contract := snapshot_requirements(workflow.user_prompt):
            packet["state_contract"] = state_contract
            citation += (" For ordinary, exercise interacting operations on a small nonempty "
                         "initial state. Derive each result from the same original state. "
                         "Include unaffected data when required.")
        if (mapping_result and state_contract and not tuple_fields
                and all(isinstance(a.annotation,ast.Name) and a.annotation.id=="dict"
                        for a in owner.args.posonlyargs+owner.args.args)):
            tuple_fields = tuple_contracts.example_schema(owner,{})
            for label in ("ordinary","boundary"):
                schema["properties"][label]["properties"]["example"]["properties"] = tuple_fields
            schema["properties"]["ordinary"]["properties"]["expected"] = {
                **next(iter(tuple_fields.values())), "minItems":1}
            packet["entry_format"] = "array of key/value pairs with native scalar or null values"
            citation = ("Write one nontrivial successful example and one error or boundary. "
                        "For ordinary use two or three entries, checking every dependency "
                        "exists before applying changes. Include only supplied data. "
                        "Keep identity and references consistent across the maps. "
                        "Use the same JSON key/value entry arrays for input and ordinary.expected. "
                        "Use small concrete keys. No quoted Python expressions. Compute every "
                        "returned entry from the original snapshot, including unchanged entries. "
                        "Cite the exact sentence exercised in each case. For boundary.expected "
                        "use the bare exception class or a complete Python literal string.")
        elif mapping_result:
            # An independent reader must supply the entire declared return shape,
            # not an arbitrary subexpression. Keep key types and insertion order.
            literal = {"type":"string", "minLength":1}
            ordinary = schema["properties"]["ordinary"]
            properties = dict(ordinary["properties"])
            schema["properties"]["ordinary"] = dict(ordinary, properties=properties)
            key_type = {"anyOf":[{"type":t} for t in ("string","integer","number","boolean","null")]}
            properties["expected"] = {
                "type":"array", "items":{"type":"object","required":["key","value"],
                    "properties":{"key":key_type, "value":literal}, "additionalProperties":False}}
            if owner and tuple_contracts.row_shapes(owner,workflow.user_prompt):
                packet["native_prediction_keys"] = True
                citation += (" For ordinary.expected only, encode the complete returned dictionary "
                             "as ordered key/value entries. Give each key as its native scalar value, "
                             "and value as a Python literal string. Include every returned field.")
            else:
                properties["expected"]["items"]["properties"]["key"] = literal
                citation += (" For ordinary.expected only, encode the complete returned dictionary "
                             "as ordered key/value entries. Both key and value must be Python literal "
                             "strings, including quotes for string keys. Include every returned field.")
            if not exceptions and not tuple_fields and relations:
                boundary = schema["properties"]["boundary"]["properties"]
                boundary["expected"] = properties["expected"]
                citation += (" Use the same complete entry array in boundary.expected. "
                             "Use a valid input near a boundary, not an invented exception.")
    text_inputs = signature and tuple_contracts.text_inputs(owner)
    scalar_stream = signature and (tuple_contracts.scalar_stream(owner,workflow.user_prompt)
                                   or tuple_contracts.parallel_streams(owner,workflow.user_prompt))
    if scalar_stream and not layout:
        import copy as _probe_copy
        packet = {"request":workflow.user_prompt,"interface":_callable_signature(owner),
                  "element_types":scalar_stream}
        flow_only = True
        tuple_fields = tuple_contracts.example_schema(owner,{})
        for field,kind in scalar_stream.items():
            tuple_fields[field] = {"type":"array","description":"Ordered values","items":{"type":kind}}
        sample["properties"]["example"]["properties"] = tuple_fields
        sample["properties"]["clause"] = {"enum":units}
        ordinary = _probe_copy.deepcopy(sample)
        boundary = _probe_copy.deepcopy(sample)
        for field in scalar_stream:
            ordinary["properties"]["example"]["properties"][field]["minItems"]=4 if len(scalar_stream)==1 else 2
            boundary["properties"]["example"]["properties"][field]["maxItems"]=3
        schema = {"type":"object","additionalProperties":False,"required":["ordinary","boundary"],
                  "properties":{"ordinary":ordinary,"boundary":boundary}}
        citation = ("Give small distinct tests using only declared scalar elements. Exercise "
                    "interacting rules with close and distant values and equality where allowed. "
                    "Use the smallest possible numbers and positive parameters for an ordinary case. "
                    "Trace each effect in order. Test a boundary or invalid argument separately. "
                    "If a function must reject invalid parameters, expect ValueError unless a "
                    "different convention is specified. Expected must be the final Python "
                    "literal or bare exception class. Cite the exact instruction tested.")
        if len(scalar_stream)>1:
            citation += (" Keep the records small and unsorted. Use no more than three values per "
                         "list. Preserve ORIGINAL positions in the answer. All lists retain their "
                         "declared order except where explicitly changed. Never output set constructors.")
    elif text_inputs:
        packet = {"request":workflow.user_prompt,"interface":_callable_signature(owner)}
        flow_only = True
        tuple_fields = tuple_contracts.example_schema(owner,{})
        sample["properties"]["example"]["properties"] = tuple_fields
        sample["properties"]["clause"] = {"enum":units}
        sample["properties"]["expected"] = {"type":"string"}
        schema = {"type":"object","additionalProperties":False,"required":["ordinary","boundary"],
                  "properties":{"ordinary":sample,"boundary":sample}}
        citation = ("Give two distinct tests for the actual function. Use raw text, NO extra quotes "
                    "or Python expressions for text values. Supply mappings as arrays of key/value "
                    "entries. For ordinary exercise multiple interacting rules. At boundary isolate "
                    "a different exception. Expected must be the exact complete output string or a "
                    "bare exception class. Only cite a requirement tested by the supplied inputs.")
        if re.search(r"\b(?:missing|unknown|unresolved|absent|undefined)\b",workflow.user_prompt,re.I):
            import copy as _probe_copy
            boundary = _probe_copy.deepcopy(sample)
            ordinary = _probe_copy.deepcopy(sample)
            schema["properties"].update(ordinary=ordinary,boundary=boundary)
            for name,spec in tuple_fields.items():
                if spec.get("description")=="Mapping entries":
                    boundary["properties"]["example"]["properties"][name]["maxItems"]=0
                    ordinary["properties"]["example"]["properties"][name]["minItems"]=1
            citation += (" For boundary use an absent lookup with an empty map. The string must "
                         "actually reference a missing item. Derive the fallback outcome. Choose "
                         "a successful multi-step lookup with nonempty data for ordinary.")
    elif signature and flow_only and tuple_contracts.nested_mapping(owner,workflow.user_prompt):
        # One lossless literal per parameter. Do not coerce nested containers to scalars.
        tuple_fields = None
        packet = {"request":workflow.user_prompt,"signature":_callable_signature(owner),
                  "positional_columns":tuple_contracts.row_shapes(owner,workflow.user_prompt)}
        for key in ("ordinary","boundary"):
            spec = schema["properties"][key]["properties"]
            spec["example"] = {"type":"object","additionalProperties":False,"required":signature[1],
                "properties":{name:{"type":"string","minLength":1} for name in signature[1]}}
            spec["expected"] = {"type":"string","minLength":1}
        citation = ("Provide one small Python literal string per argument and the whole expected "
                    "return as a Python literal string. Quote string values. Use nested dictionaries "
                    "and real tuple rows in their declared column order. For ordinary exercise two "
                    "interacting records on one nested key. For boundary exercise a different "
                    "exception with one record. Cite the precise instruction exercised.")
    if "original_request" in packet:
        citation += (" Interpret every ID within original_request. It controls shared conditions, "
                     "exceptions, negation and ordering across fragments. ")
    if shared_rules is None and len(clauses) != len(units) and indexed:
        packet["focus_by_id"] = clauses
        citation = "Cite the focus_by_id key exercised. Interpret each part within its whole request unit."
    if (protected := _preservation_targets(clauses)) and not exceptions:
        citation += (" For the " + ("ordinary" if exceptions else "contrasting")
                     + " probe exercise an explicit unchanged case from "
                     + " ".join(protected.values()) + " Choose input the normal transformation WOULD change.")
    response = ask(
        workflow, route, workflow.selected_model, json.dumps(packet, separators=(",", ":")),
        system=citation if tuple_fields or flow_only else (
            "Design two tiny contrasting behavioral probes for this request. The first must "
            "demonstrate a successful nontrivial result under two interacting constraints. "
            "For the second isolate a stated exception "
            "in an input where the general rule would give a different result, or change the boundary or order "
            f"to distinguish a plausible wrong implementation. {citation} "
            f"{_probe_type_guidance(functions)}"
            "Use the smallest distinguishing inputs, preferably 2-4 records. Do not pad an input "
            "with repetitions. Use different observable results when possible. Check that each "
            "result satisfies ALL prerequisites and exclusions, including at the beginning and "
            "end of the input. Use a minimal, unambiguous function call with literal arguments of "
            "the requested shape. Avoid undefined behavior, gratuitous collisions and extra "
            "fields. Include every part of the return. Give expected as ONLY the exact value "
            "in Python literal notation, preserving container types. For non-return effects "
            "give the exact effect instead. No full implementation, invented defaults or commentary."
        ),
        schema=schema, estimate=896 if strategy is not None else 640,
    )
    # Bind independent decisions before decoding the untrusted examples.
    if shared_rules is not None:
        if strategy is not None and flow_only:
            # Keep independent examples and their interpretations private. Only
            # source-bound facts belong in the implementation strategy.
            strategy.update(layout or {})
            roles = response.get("input_roles")
            if choices and isinstance(roles, dict):
                bound = {k: roles[k] for k, allowed in choices.items()
                         if roles.get(k) in allowed and roles[k] != "other or unknown"}
                if bound:
                    strategy["input_roles"] = bound
            selected = response.get("output_constraints")
            if relations and isinstance(selected, dict):
                strategy["output_constraints"] = {k: selected[k] for k, opts in relations.items()
                                                  if selected.get(k) in opts and selected[k] != "unspecified"}
    probes = ([response.get("ordinary"), response.get("boundary")] if flow_only
              else response.get("probes"))
    if not isinstance(probes, list) or len(probes) != 2:
        raise ValueError("Incomplete independent probes")
    if text_inputs:
        for probe in probes:
            if isinstance(probe,dict) and isinstance(probe.get("expected"),str):
                predicted = probe["expected"]
                if not (predicted.endswith("Error") and predicted in workflow.user_prompt):
                    probe["expected"] = repr(predicted)
    if "projected_rows" in packet:
        expected_schema = schema["properties"]["ordinary"]["properties"]["expected"]
        for sample in probes:
            sample["expected"] = tuple_contracts.bind_example(
                {"result":expected_schema}, {"result":sample["expected"]})["result"]
    if declared_parts:
        probes[0]["expected"] = _assembled_return(declared_parts, probes[0]["expected"])
    if tuple_return:
        for example in probes:
            if isinstance(example,dict) and isinstance(example.get("expected"),dict):
                values = tuple_contracts.bind_example(tuple_return,example["expected"])
                example["expected"] = repr(tuple(ast.literal_eval(values[name]) for name in tuple_return))
    if mapping_result and tuple_fields and isinstance(probes[0],dict) and (
            schema["properties"]["ordinary"]["properties"]["expected"].get("description") == "Mapping entries"):
        item = schema["properties"]["ordinary"]["properties"]["expected"]
        probes[0]["expected"] = tuple_contracts.bind_example(
            {"result":item}, {"result":probes[0]["expected"]})["result"]
    if mapping_result:
        for example in probes:
            if isinstance(example,dict) and isinstance(example.get("expected"),list):
                entries = example["expected"]
                if packet.get("native_prediction_keys"):
                    if not all(isinstance(item, dict) and "key" in item and type(item["key"])
                               in (str, int, float, bool, type(None)) for item in entries):
                        raise ValueError("Invalid scalar key in proposed example")
                    entries = [dict(item,key=repr(item["key"])) for item in entries]
                example["expected"] = _mapping_prediction(entries)
        if not isinstance(probes[0],dict) or _probe_value(probes[0].get("expected"))[0] != "dict":
            raise ValueError("Predicted result contradicts the declared mapping return")
    for probe in probes:
        if signature and isinstance(probe, dict) and isinstance(probe.get("example"), dict):
            fn_name, params = signature
            values = probe["example"]
            if "positional_columns" in packet:
                values = tuple_contracts.bind_literals(owner,workflow.user_prompt,values)
            if tuple_fields:
                values = tuple_contracts.bind_example(tuple_fields, values)
            if "record_argument" in packet:
                holder = packet["record_argument"]
                if record_fields:
                    parts = tuple_contracts.bind_example(record_fields, values.get(holder))
                    values[holder] = repr({k:ast.literal_eval(v) for k,v in parts.items()})
                if not isinstance(values.get(holder), str):
                    raise ValueError("Expected a record literal")
                _probe_value(values[holder])
                values[holder] = tuple_contracts.bind_record_literal(
                    values[holder], packet["nested_lists"])
            if set(values) != set(params) or not all(isinstance(v, str) for v in values.values()):
                raise ValueError("Incomplete example arguments")
            for param, value in values.items():
                if flow_only and not tuple_fields:
                    # Normalize a literal collection constructor only. No user calls run.
                    try:
                        expr = ast.parse(value.strip(), mode="eval").body
                    except (SyntaxError, RecursionError) as exc:
                        raise ValueError("Invalid literal argument") from exc
                    if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
                            and expr.func.id == "set" and not expr.keywords and len(expr.args) == 1
                            and isinstance(expr.args[0], (ast.List, ast.Tuple))):
                        items = expr.args[0].elts
                        value = ast.unparse(ast.Set(elts=items)) if items else "set()"
                        values[param] = value
                _probe_value(value)
                shape = packet.get("dictionary_rows", {}).get(param)
                if shape:
                    rows = ast.literal_eval(value)
                    required = set(shape["fields"]) - set(shape["optional"])
                    if not isinstance(rows, list) or any(not isinstance(row, dict)
                            or not required.issubset(row) for row in rows):
                        raise ValueError("Example is missing declared row fields")
            probe["example"] = fn_name + "(" + ", ".join(values[p] for p in params) + ")"
        if indexed and isinstance(probe, dict) and isinstance(probe.get("clause"), str):
            probe["clause"] = clauses.get(probe["clause"], probe["clause"])
        if (not isinstance(probe, dict) or set(probe) != set(names)
                or not all(isinstance(v, str) and 0 < len(v.strip()) <= 300 for v in probe.values())
                or probe["clause"].strip() not in workflow.user_prompt):
            raise ValueError("Unbound independent probe")
    from tech_connector.services.prompt.literal_function_probe import bind_positional_probe
    for probe in probes:
        call = bind_positional_probe(functions, probe["example"])
        if call != probe["example"]:
            diagnose(workflow, "focused_bound_literal_arguments")
            probe["example"] = call
    if probes[0]["example"].strip() == probes[1]["example"].strip():
        raise ValueError("Repeated independent probes")
    if shared_rules is not None:
        # Formula plans retain the source as-is instead of soliciting a paraphrase.
        rules = clauses if tuple_fields or flow_only else response.get("rules")
        if (not isinstance(rules, dict) or set(rules) != set(clauses)
                or any(not isinstance(v, str) or not v.strip() for v in rules.values())
                or len({_canonical_probe_input(p["example"]) for p in probes}) != 2):
            raise ValueError("Incomplete joint requirement plan")
        for probe in probes:
            _probe_value(probe["expected"])
        if strategy is not None and not flow_only:
            phases = response.get("algorithm")
            if (not isinstance(phases, dict) or set(phases) != set(schema["properties"]["algorithm"]["required"])
                    or not all(isinstance(value, str) and value.strip() for value in phases.values())):
                raise ValueError("Incomplete behavior strategy")
            if signature:
                from tech_connector.services.prompt.request_evidence import check_input_effects
                check_input_effects(workflow.user_prompt, signature[1], [*phases.values(), *rules.values()])
            strategy.update(phases)
        for key, text in clauses.items():
            rule = rules[key].strip()
            if echoed is not None and rule == text:
                echoed.append(key)
            # A quoted original with a reuse marker is still the original.
            shared_rules[key] = text if rule == "=" or rule.removeprefix("=").strip() == text else rule
    return probes


def _design_replacement_probe(
    workflow, route, target, implementation, clause, previous, *, ask,
    retry_duplicate=False, shape_feedback="", coverage=(), result_fields=(), reference=None,
):
    """Ask for data only. Bind it to the signature and calculate the observation locally."""
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    fn, = [n for n in ast.parse(implementation).body
           if isinstance(n, ast.FunctionDef) and n.name == target]
    params = fn.args.posonlyargs + fn.args.args
    names = [a.arg for a in params]
    literal = {"type": "string", "minLength": 1}
    # Let the constrained decoder emit simple values as data. Other containers
    # retain Python syntax so tuples and non-string keys survive.
    types = {"int": "integer", "float": "number", "bool": "boolean", "str": "string"}
    scalars = {a.arg: types[a.annotation.id] for a in params
               if isinstance(a.annotation, ast.Name) and a.annotation.id in types}
    fields = {name: {"type": scalars[name]} if name in scalars else literal for name in names}
    records = {}
    maps = {}
    from tech_connector.services.project_edit.source import tuple_contracts
    layout = tuple_contracts.input_layout(fn, workflow.user_prompt)
    nested_rows = (tuple_contracts.nested_columns(fn, workflow.user_prompt)
                   or tuple_contracts.linked_columns(fn, workflow.user_prompt))
    replay = tuple_contracts.replay_contract(fn,workflow.user_prompt)
    if replay:
        fields = tuple_contracts.replay_fields(fn,replay)
    elif layout or nested_rows or tuple_contracts.layouts(fn, workflow.user_prompt):
        fields = tuple_contracts.example_schema(fn, tuple_contracts.layouts(fn, workflow.user_prompt) or {
            key: len(names) for key, names in layout.get("record_fields", {}).items()}, nested_rows,
            item_type=tuple_contracts.sample_item_type(fn, workflow.user_prompt) if nested_rows else None)
    elif coverage:
        from tech_connector.services.project_edit.source.input_coverage import example_shapes
        maps = example_shapes(fn, workflow.user_prompt, previous, types)
    positional = bool(layout or nested_rows or replay or tuple_contracts.layouts(fn, workflow.user_prompt))
    for index, param in enumerate(params if not positional else ()):
        if param.arg in maps and _list_hint(param.annotation):
            shape = maps[param.arg]
            fields[param.arg] = {"type": "array", "minItems": 1, "maxItems": 1,
                "items": {"type": "object", "additionalProperties": False,
                          "required": list(shape), "properties": shape}}
            continue
        element_type = _probe_list_type(param, index, previous, types)
        if element_type:
            fields[param.arg] = {"type": "array", "items": {"type": element_type}}
        elif shape := _record_probe_shape(param, index, previous, types):
            records[param.arg] = shape
            container, width, kind = shape
            fields[param.arg] = {
                "type": "array", "description": f"Encode each Python {container.__name__} as a JSON array.",
                "items": {"type": "array", "minItems": width, "maxItems": width, "items": {"type": kind}}}
    schema = {"type":"object", "required":["arguments", "expected"], "additionalProperties":False,
              "properties":{"arguments":{"type":"object", "required":names, "additionalProperties":False,
                                         "properties":fields},
                            "expected":literal}}
    # An independent recheck may update a prediction for an unchanged input.
    # Only inputs belong in the history. Still bind and compare the NEW call
    # against that history below, including positional vs keyword spellings.
    attempted = {}
    for prior in previous:
        attempted.setdefault(_canonical_probe_input(prior["example"]), prior["example"])
    packet = {"request":workflow.user_prompt, "signature":f"{fn.name}({ast.unparse(fn.args)})",
              "check":clause, "already_tried":list(attempted.values()),
              **layout}
    # An independent challenge may pick among still-untested requirements.
    # Only the request, signature and previous inputs cross this boundary.
    choices = clause if isinstance(clause, dict) else None
    selection = ""
    if choices:
        packet["untested"] = packet.pop("check")
        schema["properties"] = {"clause_id":{"enum":list(choices)}, **schema["properties"]}
        schema["required"].insert(0, "clause_id")
        selection = ("Select one untested behavioral clause by ID. Exercise it with a fresh boundary "
                     "or interaction, interpreting the full request. ")
    if fn.returns:
        packet["return_annotation"] = ast.unparse(fn.returns)
    if replay and not result_fields:
        packet["state_and_events"] = replay
        packet.pop("already_tried",None)
        fields[replay["stream"]].update(minItems=1,maxItems=1)
        replay_output = {k:fields[k] for k in replay["state"]}
        schema["properties"]["expected"] = {"type":"object","properties":replay_output,
            "additionalProperties":False,"required":list(replay_output)}
        selection += " Apply one event to the given initial state. Encode expected by state field name. "
    if layout and previous and not coverage:
        # Ask for unexercised starting state without seeding the generator with
        # the exact values it must avoid. Duplicate detection still uses every call.
        from tech_connector.services.prompt.literal_function_probe import _bound_literals
        prior_values = [_bound_literals(fn, call, check_types=True) for call in attempted.values()]
        coverage = [name for i, name in enumerate(names) if name in layout["copies"]
                    and all(not args[i] for args in prior_values)]
        for name in coverage:
            fields[name]["minItems"] = 1
    if coverage:
        # Don't prime a new test with the very omissions that triggered it.
        # The local checker still rejects duplicated inputs below.
        packet.pop("already_tried")
        packet["needs_nonempty"] = list(coverage)
        if layout:
            # Isolate the interaction with existing state. A multi-row traversal
            # was already exercised by the ordinary probe.
            stream, = layout["record_fields"]
            fields[stream].update(minItems=1, maxItems=1)
            selection += ("Use a single record that references the nonempty initial state. "
                          "Apply every prerequisite using the exact argument and field values. "
                          "Give all parts of the declared return, preserving container types. "
                          "Only predict exceptions explicitly required by the request. ")
        if maps:
            from tech_connector.services.project_edit.source.input_coverage import bindings
            inputs = bindings(fn, workflow.user_prompt)
            related = [name for name, kind in scalars.items() if kind in {"integer", "number"}
                       and name in inputs and any(inputs.get(key) == inputs[name] for key in coverage)]
            measurements = {name: {"type": "number"} for name in related}
            state = ({"type": "object", "additionalProperties": False,
                      "required": related, "properties": measurements} if related else literal)
            decision = ({"type": "object", "additionalProperties": False,
                         "required": related, "properties": {key: {"type": "boolean"} for key in related}}
                        if related else literal)
            schema["properties"] = {"arguments": schema["properties"]["arguments"],
                                    "initial_state": state, "permits_new_item": decision, "expected": literal}
            schema["required"] = list(schema["properties"])
            selection += ("Before expected, compute initial_state from the nonempty inputs. "
                          "For numeric inputs calculate the EFFECTIVE remaining value after "
                          "processing the existing data and before considering new items. "
                          "For permits_new_item, decide whether each effective value allows "
                          "another item under that rule. Apply these decisions before evaluating "
                          "candidates. A candidate must pass every prerequisite. Give only "
                          "returned values in expected, including empty results when applicable. ")
    if nested_rows:
        packet["input_records"] = nested_rows
        if choices and not retry_duplicate and tuple_contracts.linked_columns(fn, workflow.user_prompt):
            # A compound transition was already checked. Isolate a single
            # remaining obligation, without priming with unrelated operations.
            from tech_connector.services.prompt.literal_function_probe import _bound_literals
            for name in nested_rows:
                idx = names.index(name)
                if any(len(_bound_literals(fn,c,check_types=True)[idx]) > 1 for c in attempted.values()):
                    fields[name].update(minItems=1, maxItems=1)
                    packet.pop("already_tried",None)
                    selection += ("Use one record performing the action in the selected clause. "
                                  "Construct valid initial state satisfying its prerequisites. "
                                  "Bind all scalar references to that starting state. ")
        if retry_duplicate:
            # Constrain the *input*, never its answer. Choose an unused shape
            # for a distinguishing example instead of repeating the same call.
            for name in nested_rows:
                lengths = set()
                for call in attempted.values():
                    tree = ast.parse(call,mode="eval").body
                    if isinstance(tree, ast.Call) and len(tree.args) > names.index(name):
                        arg = tree.args[names.index(name)]
                        if isinstance(arg, ast.List):
                            lengths.add(len(arg.elts))
                size = next(n for n in range(1,len(lengths)+2) if n not in lengths)
                fields[name].update(minItems=size,maxItems=size)
                packet.setdefault("new_record_counts",{})[name] = size
        selection += ("Encode positional tuples by field name, with arrays for list columns. "
                      "Prefer an untested condition or edge case with an explicit effect. "
                      "Isolate it using the smallest possible call. Match the element type "
                      "in the request. Return a complete Python literal matching the declared result type. ")
        if choices and not retry_duplicate:
            packet["first_priority"] = next(iter(choices))
            for name in nested_rows:
                # Start with one record unless the chosen behavior requires interactions.
                packet.setdefault("probe_design", {})[name] = (
                    "Use a single small record for a boundary, multiple only to exercise interaction.")
    if result_fields:
        schema["properties"]["expected"] = _return_schema(result_fields)
        packet["return_fields"] = result_fields
    if reference:
        del schema["properties"]["expected"]
        schema["required"].remove("expected")
    if shape_feedback:
        packet["feedback"] = shape_feedback
    if retry_duplicate:
        packet["feedback"] = (shape_feedback + " " if shape_feedback else "") + (
            "That call had identical argument values to a previous test. Change the data, "
            "not its formatting. Choose a different input size or boundary and derive its result anew."
        )
    response = ask(
        workflow, route, workflow.selected_model, json.dumps(packet, ensure_ascii=False),
        system=(selection + "Independently test just the indicated requirement in its original context. "
                "Use a DIFFERENT minimal example isolating that behavior. Use the fewest entries "
                "that can distinguish a correct result from a wrong one. Choose simple values "
                "that make the result unambiguous. Give scalars and arrays as native JSON data. "
                "Where the schema requests text for a container, give one complete Python literal. "
                f"{_probe_type_guidance([fn])}"
                + ("Only supply inputs. Do not predict the result. " if reference else
                   "For expected supply one Python literal string per return field. " if result_fields else
                   "Give expected as the complete Python return literal or bare exception class. ") +
                "No source code, function calls or commentary."),
        schema=schema, estimate=360 if maps else 240,
    )
    if choices:
        if (not isinstance(response, dict) or response.keys() != schema["properties"].keys()
                or not isinstance(response["clause_id"], str) or response["clause_id"] not in choices):
            raise ValueError("Independent test needs an untested requirement and literal data only")
        clause = choices[response["clause_id"]]
    args = response.get("arguments")
    if not isinstance(args, dict) or set(args) != set(names):
        raise ValueError("Incomplete replacement probe")
    if not reference:
        if result_fields:
            response["expected"] = _assembled_return(result_fields, response.get("expected"))
        elif replay:
            final = tuple_contracts.bind_example(replay_output,response.get("expected"))
            response["expected"] = repr(tuple(ast.literal_eval(final[k]) for k in replay_output))
        try:
            expected_kind = _probe_value(response.get("expected"))[0]
        except ValueError as exc:
            raise _ProbeShapeError("Give a Python literal matching the return annotation without calls.") from exc
        if (isinstance(fn.returns, ast.Name) and fn.returns.id == "tuple"
                and expected_kind not in ("Tuple", "exception")):
            raise _ProbeShapeError("The function returns a tuple. Keep all parts and their declared types.")
        if _list_hint(fn.returns) and expected_kind not in ("List", "exception"):
            raise _ProbeShapeError("The return annotation requires a list literal with enclosing brackets.")
    if positional:
        args = tuple_contracts.bind_example(fields, args)
    values = []
    valid = {"integer": (int,), "number": (int, float), "boolean": (bool,), "string": (str,)}
    for name, param in zip(names, params):
        item = args[name]
        if positional:
            text = item
        elif name in maps and fields[name]["type"] == "array":
            if (type(item) is not list or len(item) != 1 or type(item[0]) is not dict
                    or item[0].keys() != maps[name].keys()
                    or any(type(item[0][k]) not in valid[v["type"]] for k, v in maps[name].items())):
                raise _ProbeShapeError("Missing or invalid record field")
            text = repr(item)
        elif name in records:
            container, width, kind = records[name]
            if type(item) is not list or any(
                type(row) is not list or len(row) != width or any(type(v) not in valid[kind] for v in row)
                for row in item
            ):
                raise _ProbeShapeError(f"{name} must be an array of arrays with {width} {kind} values each.")
            text = repr([container(row) for row in item])
        elif fields[name]["type"] == "array":
            allowed = valid[fields[name]["items"]["type"]]
            if type(item) is not list or any(type(element) not in allowed for element in item):
                raise _ProbeShapeError(f"Invalid array argument in replacement probe for {name}")
            text = repr(item)
        elif name in scalars:
            if type(item) not in valid[scalars[name]]:
                raise _ProbeShapeError(f"Invalid scalar argument in replacement probe for {name}")
            text = repr(item)
        else:
            text = item
        # Validate each value separately before composing a call. Parenthesize
        # tuple expressions, and prevent one field from injecting into a sibling.
        kind = _probe_value(text)[0]
        if _list_hint(param.annotation) and kind != "List":
            raise _ProbeShapeError(f"{name} requires a list literal with enclosing brackets.")
        if kind == "exception":
            raise ValueError("Expected literal data in replacement probe")
        values.append(ast.unparse(ast.parse(text.strip(), mode="eval").body))
    call = target + "(" + ", ".join(values) + ")"
    # Parsing all calls also rejects a repeated case under different keyword order.
    checked = observe_literal_calls(implementation, target, [*attempted.values(), call])
    _probe_value(checked[-1].observed)
    if reference:
        other = observe_literal_calls(reference,target,[call],check_types=True,request=workflow.user_prompt)
        if not other or other[0].arguments!=checked[-1].arguments:
            raise ValueError("Reference did not inspect the same input")
        _probe_value(other[0].observed)
        response["expected"] = other[0].observed
    return dict(clause=clause, example=call, expected=response["expected"])
