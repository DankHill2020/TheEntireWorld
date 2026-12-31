"""Project relevant host, tool and Blueprint evidence into the DCC planning packet."""
from __future__ import annotations

import re
from typing import Any

from .context_candidates import _planner_host_facts


def _supports_scalar_boolean_authoring(graph):
    nodes = graph.get("nodes") or []
    entries = [node for node in nodes if node.get("class", "").rsplit(".", 1)[-1] == "K2Node_FunctionEntry"]
    returns = [node for node in nodes if node.get("class", "").rsplit(".", 1)[-1] == "K2Node_FunctionResult"]
    if (len(entries) != 1 or len(returns) != 1
            or {pin.get("name") for pin in entries[0].get("pins") or []} != {"then"}
            or {pin.get("name") for pin in returns[0].get("pins") or []} != {"execute", "ReturnValue"}):
        return False
    for node in nodes:
        if node.get("class", "").rsplit(".", 1)[-1] not in {
                "K2Node_FunctionEntry", "K2Node_FunctionResult", "K2Node_VariableGet", "K2Node_CallFunction",
                "K2Node_Knot", "K2Node_CommutativeAssociativeBinaryOperator"}:
            return False
        for pin in node.get("pins") or []:
            text = pin.get("type", "")
            if pin.get("name") != "self" and not (text in {"bool", "exec"} or
                    re.search(r'PinCategory="(?:bool|exec)"', text) and re.search(r"\bContainerType=None\b", text)):
                return False
    return True


def _mentioned_project_targets(candidates, prompt, host):
    """Use exact native identities from maintained context, not index keys."""
    targets = {'object':[], 'material':[]}
    for row in candidates:
        value = row.get('value') or {}
        if row.get('kind') != 'dcc_project_context' or not isinstance(value,dict) or value.get('host') != host:
            continue
        for asset in value.get('assets') or []:
            kind = asset.get('kind')
            name = asset.get('native_name') or asset.get('name')
            if kind in targets and isinstance(name,str) and re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',prompt):
                if name not in targets[kind]:
                    targets[kind].append(name)
    return targets


def _blueprint_outline(value: dict[str, Any], prompt: str) -> dict[str, Any]:
    """Project mixed-asset evidence without putting every graph/default in the model window."""
    if not value.get("ok") or not value.get("assets"):
        return value
    root = value.get("target_asset")
    focused = value.get("focused_graphs") or []
    terms = set(re.findall(r"[A-Za-z][A-Za-z0-9_]{3,}", prompt.casefold())) - {
        "this", "that", "only", "from", "with", "then", "unreal", "blueprint", "blueprints",
        "original", "existing", "linked", "asset", "assets", "leave", "unchanged", "inspected"}
    def score(text):
        compact = re.sub(r"[^a-z0-9]", "", str(text).casefold())
        return sum(1 for term in terms if term.replace("_", "") in compact)
    assets = []
    related_paths = []
    for row in value["assets"]:
        primary = row.get("asset_path") == root
        related = score(row.get("asset_path")) > 0
        if not primary and not related:
            related_paths.append(row.get("asset_path"))
            continue
        graphs = sorted(row.get("graphs") or [], key=lambda graph: -score(graph.get("name")))
        limit = 12 if primary else 4 if related else 0
        variables = row.get("variables") or [{"name": name} for name in row.get("variable_names") or []]
        def variable_projection(item):
            name = item["name"]
            out = {"name":name}
            kind, default = item.get("type"), item.get("default")
            if isinstance(kind, str) and len(kind) <= 160:
                out["type"] = kind
            if "default" in item and (default is None or type(default) in {bool, int, float}
                    or isinstance(default, str) and len(default) <= 160):
                out["default"] = default
            if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", prompt, re.I) and item.get("observed_member_nodes"):
                out["observed_member_nodes"] = item["observed_member_nodes"]
            return out
        relevant_variables = [item for item in variables if score(item.get("name"))]
        if primary and len(variables) <= 10:
            relevant_variables = variables
        row_out = {"asset_path":row.get("asset_path"), "parent_class":row.get("parent_class"),
                   "graph_count":len(graphs), "variable_count":len(variables),
                   "graphs":graphs[:limit], "variables":[variable_projection(item) for item in relevant_variables[:8 if primary else 2]]}
        if row.get("errors"):
            row_out["errors"] = row["errors"][:3]
        assets.append(row_out)
    bindings = {}
    for item in value.get("animation_bindings") or []:
        if item.get("owner") != root or not (item.get("anim_class") or item.get("post_process_anim_blueprint")):
            continue
        identity = tuple(item.get(key) for key in ("owner", "component", "anim_class", "post_process_anim_blueprint", "skeletal_mesh_asset"))
        bindings[identity] = item  # Merge identical CDO/template assignments; keep disagreements.
    linked_anim_paths = {str(binding[key]).split(".", 1)[0] for binding in bindings.values()
                         for key in ("anim_class", "post_process_anim_blueprint") if binding.get(key)}
    relevant_anim_members = [{"asset_path":row["asset_path"], "variables":row["variables"]}
                             for row in assets if row["asset_path"] in linked_anim_paths and row["variables"]]
    relationships = [row for row in value.get("relationships") or [] if row.get("from") == root]
    result = {"ok":True, "target_asset":root, "assets":assets, "available_related_paths":related_paths,
        "relationships":relationships, "focused_graphs":focused,
        "animation_bindings":list(bindings.values()), "animation_binding_scope":value.get("animation_binding_scope"),
        "outline_note":"Omitted graphs/defaults remain available on request. Only focused graphs prove pins and links. Animation class assignments are authored defaults, not observed runtime changes."}
    if relevant_anim_members:
        result["relevant_animation_members"] = relevant_anim_members[:4]
    for key in ("truncated", "errors", "omitted_assets", "missing_targets"):
        if value.get(key):
            result[key] = value[key]
    return result


_TOOL_LOOKUP_SOURCES = frozenset({"gap_api_resolver", "planner_api_discovery", "preflight_contract_discovery"})


def _complementary_tools(stage):
    """Retain grounded composition options without elevating a hint to a command."""
    if not (stage.get("uncovered_outcomes") or stage.get("requires_workflow_composition")):
        return set()
    from tech_connector.services.universal_dcc_api_service import (
        _authoring_components, _catalog_terms, _authoring_focus,
    )
    from tech_connector.game_engine.integration.dcc_operation_service import (
        DCC_CHANGE_REQUEST_VERBS, dcc_request_is_diagnostic,
    )
    request = str(stage.get("request") or "")
    if not request or dcc_request_is_diagnostic(request):
        return set()
    operations = stage.get("typed_candidates") or []
    # A missing single-operation match (or a read-only hint) says nothing
    # about support for the individual edits. Use the resolver's affirmative
    # product match, including for a stage supplied without a shared toolbox.
    grounded = set(_authoring_components(request, operations))
    primary = next((op for op in operations if op.get("key") == stage.get("candidate")), None)
    if not stage.get("uncovered_outcomes") or not primary or not primary.get("mutates_project"):
        return grounded
    # Match descriptive nouns, excluding asset paths, names and generic
    # parameter words. This only offers registered schemas for consideration.
    prose = re.sub(r"(?<!\w)/(?:[\w.-]+/)+[\w.-]+", " ", _authoring_focus(request))
    subjects = _catalog_terms(prose) - DCC_CHANGE_REQUEST_VERBS - {
        "path", "file", "name", "named", "value", "type", "id", "asset", "key", "new", "existing"}
    def terms(op):
        return _catalog_terms(" ".join([op.get("key", ""), op.get("label", ""),
                                          *map(str, op.get("required") or [])]))
    remaining = subjects - terms(primary)
    return grounded | {op["key"] for op in operations if op.get("key") and op.get("mutates_project")
                       and len(terms(op) & remaining) >= 2}


def _same_catalog(value, host):
    owner = value.get("host", host)
    if owner == host:
        return True
    from tech_connector.services.universal_dcc_api_service import normalize_host
    return bool(owner and host and normalize_host(owner) == normalize_host(host))


def _protected_contracts(candidate, prompt, host, *, include_prior=False):
    """Find already supplied descriptors that a single-tool optimization must not discard."""
    value = candidate.get("value")
    if (not host or not isinstance(value, dict) or not _same_catalog(value, host)
            or candidate.get("kind") != "dcc_api_resolution"):
        return set()
    from tech_connector.services.tool_retrieval_service import explicit_tool_names
    offered = {op["key"] for stage in value.get("stages") or ()
               for group in ("typed_candidates", "workflow_operations")
               for op in stage.get(group) or () if op.get("key")
               and op.get("execution_mode", "host_native") == "host_native"
               and not op["key"].startswith(("native_api.", "script."))}
    protected = set(explicit_tool_names(prompt, offered, provider=host))
    if include_prior:
        protected.update(offered.intersection(value.get("prior_subject_contracts") or ()))
    return protected


def _project_dcc_candidates(
    candidates: list[dict[str, Any]],
    prompt: str,
    *,
    focus_properties,
    project_inventory,
    compact_unreal_context,
) -> list[dict[str, Any]]:
    """Retain executable schemas and requirements, not repeated index metadata."""
    compact = []
    focused = [row["value"] for row in candidates if row.get("kind") == "unreal_blueprint_context"
               and isinstance(row.get("value"), dict) and not row["value"].get("reference_only")
               and row["value"].get("focused_graphs")]
    graph_tools = {"blueprint.apply_graph_spec", "blueprint.connect_node_pins",
                   "blueprint.search_node_actions", "blueprint.describe_node_action", "blueprint.development_context",
                   "blueprint.create_variable", "blueprint.evaluate_boolean_gate", "blueprint.set_boolean_expression"}
    query = " ".join(row.get("query", "") for row in focused)
    if re.search(r"\b(?:add|create|new)\b.*\bfunctions?\b", query, re.I):
        graph_tools.add("blueprint.add_function")
    if re.search(r"\b(?:add|create|new)\b.*\bvariables?\b", query, re.I):
        graph_tools.add("blueprint.create_variable")
    boolean_authoring = bool(focused and re.search(r"\b(?:Boolean|bool)\b", query, re.I)
        and not re.search(r"\b(?:timers?|damage|spawn|destroy|replicate|events?|cooldowns?|animations?)\b", query, re.I)
        and not any(row.get("kind") in {"dcc_native_api_schema", "unreal_blueprint_node_actions"} for row in candidates)
        and all(_supports_scalar_boolean_authoring(graph) for context in focused for graph in context.get("focused_graphs") or []))
    if boolean_authoring:
        from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
        boolean_operations={'blueprint.create_variable','blueprint.set_boolean_expression','blueprint.apply_graph_spec','blueprint.connect_node_pins'}
        requested=[stage.get('candidate') for row in candidates if row.get('kind')=='dcc_api_resolution'
            and isinstance(row.get('value'),dict) for stage in row['value'].get('stages') or []]
        if any(key not in boolean_operations and (registered_dcc_operation('unreal',key) is not None)
                and registered_dcc_operation('unreal',key).mutates_project for key in requested if key):
            # A Boolean subtask must not hide the rest of a multi-asset build.
            boolean_authoring=False
    if boolean_authoring:
        # The inspected Boolean function has a native, atomic authoring path.
        # Its compiler owns wiring/declarations and VM validation. More complex
        # requests still retain the full graph toolbox and on-demand discovery.
        graph_tools = {"blueprint.set_boolean_expression"}
    for candidate in candidates:
        row = dict(candidate)
        value = row.get("value")
        if isinstance(value, dict) and value.get("schema") == "tech_connector.universal_dcc_api_resolution.v1":
            operations, references, wrappers = {}, {}, {}
            stages = []
            from tech_connector.services.tool_retrieval_service import explicit_tool_names
            named_hints = set(explicit_tool_names(prompt, (
                item.get(field) for s in value.get("stages") or ()
                for group, field in (("official_candidates", "name"), ("indexed_candidates", "entry_point"))
                for item in s.get(group) or ()), provider=value.get("host")))
            explicit_operations = {stage.get("candidate") for stage in value.get("stages") or []}
            protected = _protected_contracts(row, prompt, value.get("host"), include_prior=True)
            explicit_operations.update(protected)
            for stage in value.get("stages") or []:
                focused_stage = any(re.search(r"\b" + re.escape(graph["name"]) + r"\b", str(stage.get("request") or ""), re.I)
                                    for context in focused for graph in context.get("focused_graphs") or [])
                stages.append({key:stage.get(key) for key in ("request","candidate","uncovered_outcomes","requires_workflow_composition","candidate_match")})
                if focused_stage and stages[-1].get("candidate") not in graph_tools:
                    stages[-1]["candidate"] = ""
                ranked_operations = stage.get("typed_candidates") or []
                if stage.get("candidate") and not stage.get("uncovered_outcomes") and not stage.get('requires_workflow_composition'):
                    # A complete registered action needs its own contract, not
                    # incidental lexical neighbours such as a wall inspector
                    # for a cube. The full API remains available on demand.
                    ranked_operations = [op for op in ranked_operations if op["key"] in explicit_operations]
                elif stage.get("candidate") or (ranked_operations and (value.get("host") != "tech_connector"
                        or re.match(r'\s*(?:keep|preserve|leave|restore)\b', str(stage.get('request') or ''), re.I))):
                    # Start with the matched authoring contract and its
                    # cohesive workflow toolbox, rather than unrelated writes
                    # that only share vocabulary. Reads and further API
                    # discovery stay available when the contract is inadequate.
                    complementary = (_complementary_tools(stage) if row.get("source") not in _TOOL_LOOKUP_SOURCES
                                     else set())
                    ranked_operations = [op for op in ranked_operations
                                         if op['key'] in explicit_operations or op['key'] in complementary
                                         or not op.get('mutates_project')]
                if not stage.get("candidate") or stage.get("requires_workflow_composition"):
                    from tech_connector.services.universal_dcc_api_service import _catalog_terms
                    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_is_diagnostic
                    subject = _catalog_terms(str(stage.get("request") or "")) - {
                        "which", "every", "other", "also", "only", "check", "duplicate", "show", "list",
                        "inspect", "get", "preview", "can", "all", "change", "use", "apply", "name", "named"}
                    # Ignore off-topic read neighbours in authoring plans.
                    # Dedicated workflows and the selected contracts below
                    # still supply prerequisite and verification operations.
                    if subject and value.get("host") != "tech_connector" and not dcc_request_is_diagnostic(str(stage.get("request") or "")):
                        ranked_operations = [op for op in ranked_operations if op.get("mutates_project")
                            or op["key"] in explicit_operations or subject & _catalog_terms(op["key"])]
                for operation in [*ranked_operations, *(stage.get("workflow_operations") or [])]:
                    if ((focused_stage or boolean_authoring) and value.get("host") == "unreal"
                            and operation["key"] not in protected
                            and operation["key"] not in graph_tools and row.get("source") not in _TOOL_LOOKUP_SOURCES):
                        continue
                    operations[operation["key"]] = operation
                # Every stage gets a lead, even if earlier clauses used up
                # the page of fuzzy matches. Exact names always survive.
                for rank, api in enumerate(stage.get("official_candidates") or []):
                    if rank == 0 or len(references) < 12 or api["name"] in named_hints:
                        ref = references.setdefault(api["name"], {"name": api["name"], "version": api.get("version")})
                        if api.get("requires_live_schema"):
                            ref.update(family=api.get("family"), requires_live_schema=True)
                        if api.get("source") == "project_reflection":
                            ref["source"] = "project_reflection"
                            if api.get("signature"):
                                ref["signature"] = api["signature"]
                        if api.get("version") is not None and ref["version"] is None:
                            ref["version"] = api["version"]
                        if api.get("version") is not None and api["version"] != ref["version"]:
                            versions = ref.setdefault("versions", [ref["version"]])
                            if api.get("version") not in versions:
                                versions.append(api["version"])
                for rank, wrapper in enumerate(stage.get('indexed_candidates') or []):
                    path=wrapper.get('entry_point')
                    if path and (rank == 0 or len(wrappers) < 12 or path in named_hints):
                        wrappers[path] = {key:wrapper.get(key) for key in ('name','entry_point','signature')}
            if (value.get("host") == "tech_connector" and row.get("source") not in _TOOL_LOOKUP_SOURCES
                    and any(op.get("mutates_project") for op in operations.values())):
                from tech_connector.services.engine_editor_operation_service import authored_property_candidate
                property_tool = authored_property_candidate(prompt)
                if property_tool:
                    operations.pop(property_tool["key"], None)
                    operations = {property_tool["key"]:property_tool, **operations}
                    if focus_properties and not protected and len(stages) == 1 and not stages[0].get("candidate"):
                        from tech_connector.services.prompt.prompt_task_splitter_service import compose_request
                        goals = [clause.action for clause in compose_request(prompt).clauses
                                 if clause.role in {"GOAL","DEPENDENT_GOAL"}]
                        # One creation plus reads can use the declared property
                        # writer and its bound observer. Discovery and every
                        # revision still see the broader project APIs.
                        if goals.count("create") == 1 and set(goals) <= {"create","find","validate"}:
                            operations = {property_tool["key"]:property_tool}
            # Keep explicit prerequisites on the same page as their writer.
            # A preview that changes the scene temporarily must stay a
            # separately reviewed action, never an automatic context read.
            pending = {preview["operation"] for op in operations.values()
                       if (preview := op.get("preview")) and preview.get("operation")
                       and not preview.get("prepare_in_plan")
                       and preview.get("fingerprint_parameter") in (op.get("required") or ())} - operations.keys()
            if pending:
                from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
                for descriptor in typed_operation_descriptors(value["host"]):
                    if descriptor["key"] in pending:
                        operations[descriptor["key"]] = descriptor
            # A model's lookup can contribute operations, never author a
            # request, target, identity, default or requirement on the user's behalf.
            discovery = row.get("source") in _TOOL_LOOKUP_SOURCES
            row["value"] = {"host":value.get("host"), "stages":[] if discovery else stages,
                            **({"discovery_only": True} if discovery else {}),
                            **({"catalog_matches":value["catalog_matches"]} if discovery and value.get("catalog_matches") else {}),
                            "internal_operations":list(operations.values()), "native_candidates":list(references.values()),
                            "indexed_wrappers":list(wrappers.values())}
        elif row.get("kind") in {"host_session", "application_selection"} and isinstance(value, dict):
            row = {"kind": row["kind"], "value": _planner_host_facts(value)}
        elif row.get("kind") == "dcc_project_context" and isinstance(value, dict):
            row["value"] = project_inventory(value, prompt)
        elif (row.get("kind") in {"dcc_development_context", "unreal_blueprint_context"}
              and isinstance(value, dict) and value.get("reference_only") is True):
            # A reference contributes evidence, never a binding for the edit host.
            # Keep requested properties intact through plan, repair and review.
            row["value"] = value
        elif row.get('kind')=='dcc_development_context' and isinstance(value,dict):
            objects=[]
            animation_requested=bool(re.search(r'\b(?:keys?|keyframes?|frames?|animation|animate|retarget|timeline|poses?)\b',prompt,re.I))
            mesh_settings_requested=bool(re.search(r'\b(?:remesh|UVs?|subdiv\w*|resolution|texture|texspace|symmetry|voxel)\b',prompt,re.I))
            for source in value.get('objects') or []:
                obj=dict(source)
                if not mesh_settings_requested and obj.get('data_properties'):
                    obj.pop('data_properties',None)
                animation=obj.get('animation')
                if animation and not animation_requested:
                    obj['animation']={key:animation.get(key) for key in ('action','slot_handle','fingerprint','current_frame','current_subframe','channel_count')}
                    obj['animation']['animated_paths']=sorted({c['path'] for c in animation.get('channels') or []})
                    obj['animation']['details_complete']=False
                    obj['animation']['scope']='Animation ownership and revision only; request focused evidence before changing keys or channel values.'
                objects.append(obj)
            row['value']={**value,'objects':objects,
                'model_projection':'Irrelevant mesh settings and key details may be omitted; original live fingerprints remain authoritative for edit preflight.'}
        elif row.get("kind") == "unreal_blueprint_context" and isinstance(value, dict):
            row["value"] = compact_unreal_context(value, prompt)
            if boolean_authoring:
                from tech_connector.bridges.unreal.unreal_development_context import _pin_type_summary_text
                row["value"] = {**row["value"], "focused_graphs": [{**graph, "nodes": [{**node,
                    "class": node.get("class", "").rsplit(".", 1)[-1],
                    "pins": [{**pin, "type": _pin_type_summary_text(pin.get("type", ""))} for pin in node.get("pins") or []]}
                    for node in graph.get("nodes") or []]} for graph in value.get("focused_graphs") or []]}
        compact.append({key:row[key] for key in ("kind","source","metadata","value") if key in row})
    if focused:
        # Retrieval ranks likely tools; it must not become the capability
        # ceiling. A grounded graph edit always gets its core editing toolbox,
        # including for verbs omitted from a lexical resolver's vocabulary.
        from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
        existing = {op["key"] for row in compact if isinstance(row.get("value"), dict)
                    for op in row["value"].get("internal_operations") or []}
        missing = [op for op in typed_operation_descriptors("unreal") if op["key"] in graph_tools - existing]
        if missing:
            compact.append({"kind": "unreal_blueprint_toolbox", "source": "typed_operation_registry",
                            "value": {"internal_operations": missing}})
    return compact
