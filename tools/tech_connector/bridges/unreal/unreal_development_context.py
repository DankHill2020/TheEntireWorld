"""Focused, read-only project evidence for the shared development planner.

Use the existing semantic collector; never open asset editors, compile, save,
or create a second project index to answer a context request.
"""

from __future__ import annotations

import json
import itertools
import os
import re
from collections import deque

from .unreal_blueprint_inspection import _pin_type_summary, _resolve_blueprint_path
from .unreal_semantic_index_collector import _blueprint_details, _safe
from unreal_tools.assets import load_asset


def _package_paths(value):
    return list(dict.fromkeys(match.split(".", 1)[0] for match in re.findall(
        r"/(?!Script/|Engine/|Temp/|Memory/)[A-Za-z][A-Za-z0-9_]*/[A-Za-z0-9_/]+(?:\.[A-Za-z0-9_]+)?", str(value))))


def _references(detail):
    """Trace actual class/property/pin evidence, not naming conventions."""
    refs = []
    for path in _package_paths(detail.get("parent_class")):
        refs.append((path, "parent_class"))
    for component in detail.get("components") or []:
        for path in _package_paths(component.get("class")):
            refs.append((path, "component:" + component["name"]))
    for binding in detail.get("animation_bindings") or []:
        for property_name, reason in (("anim_class", "animation_class"),
                                      ("post_process_anim_blueprint", "mesh_post_process")):
            for path in _package_paths(binding.get(property_name)):
                refs.append((path, reason + ":" + binding["component"]))
    for variable in detail.get("variables") or []:
        for path in _package_paths([variable.get("type"), variable.get("default")]):
            refs.append((path, "variable:" + variable["name"]))
    for graph in detail.get("graphs") or []:
        for node in graph.get("nodes") or []:
            for path in _package_paths(node):
                refs.append((path, "graph:" + graph["name"]))
    return list(dict.fromkeys(refs))


def _outline(detail):
    observed = {}
    for graph in detail.get("graphs") or []:
        for node in graph.get("nodes") or []:
            kind = str(node.get("class") or "").rsplit(".", 1)[-1]
            if kind not in {"K2Node_VariableGet", "K2Node_VariableSet"}:
                continue
            for pin in node.get("pins") or []:
                name = pin.get("name")
                if pin.get("type") and name not in {"self", "execute", "then", "Output_Get"}:
                    observed.setdefault(name, {}).setdefault(kind, {
                        "graph": graph["name"], "node": node["name"],
                        "pins": [{"name": p["name"], "direction": p["direction"],
                                  "type": _pin_type_summary_text(p.get("type", ""))}
                                 for p in node.get("pins") or []],
                    })
    return {
        "asset_path": detail["asset_path"],
        "parent_class": detail.get("parent_class", ""),
        "variables": [{**{"name": row["name"]},
                       **({"type": _pin_type_summary_text(row["type"])} if row.get("type") else {}),
                       **({"observed_member_nodes": observed[row["name"]]} if row["name"] in observed else {}),
                       **({"default": row["default"]} if "default" in row else {})}
                      for row in detail.get("variables") or [] if not row["name"].startswith("/")],
        "components": [{"name": row["name"], "class": row["class"]} for row in detail.get("components") or []],
        "graphs": [{"name": graph["name"], "node_count": len(graph.get("nodes") or []),
                    "operations": list(dict.fromkeys(node["title"] for node in graph.get("nodes") or [])),
                    "errors": graph.get("errors") or []}
                   for graph in detail.get("graphs") or []],
        "errors": detail.get("errors") or [],
    }


def _pin_type_summary_text(text):
    if text in {"bool", "exec"}:
        return text
    # Reuse the inspector's type representation without requiring a live struct.
    class ExportedType:
        def export_text(self):
            return text
    return _pin_type_summary(ExportedType())


def _readable_graph(graph):
    """Shorten reflected pin exports while preserving identity, links and qualifiers."""
    nodes = []
    for node in graph.get("nodes") or []:
        pins = []
        for pin in node.get("pins") or []:
            text = pin.get("type", "")
            category = re.search(r'PinCategory="([^"]+)"', text)
            container = re.search(r"\bContainerType=(\w+)", text)
            if category and container and container[1] in {"None", "Array", "Set"}:
                subtype = re.search(r'PinSubCategory="([^"]*)"', text)
                reflected = re.search(r"""PinSubCategoryObject="[^']*'([^']+)'""", text)
                parts = [category[1], reflected[1] if reflected else (subtype[1] if subtype else "")]
                qualifiers = {key: True for key in re.findall(r"\b(b\w+)=True\b", text)}
                value_type = ":".join(filter(None, parts))
                if container[1] != "None":
                    value_type = container[1] + "[" + value_type + "]"
                pin = {**pin, "type": value_type,
                    **({"type_qualifiers": qualifiers} if qualifiers else {})}
            pins.append(pin)
        nodes.append({**node, "pins": pins})
    return {**graph, "nodes": nodes}


def _boolean_baseline(asset_path, graph):
    """Observe a bounded pure gate in the actual VM, without trusting node titles.

    The native evaluator is the safety boundary: it rejects parameters,
    non-self reads, side effects, unsupported classes and unsafe teardown.
    Expected=False is only a placeholder for this observation, not a claim
    about the existing function. Only actual VM outputs become evidence.
    """
    nodes = graph.get("nodes") or []
    if not nodes or len(nodes) > 256:
        return None
    supported = {"K2Node_FunctionEntry", "K2Node_FunctionResult", "K2Node_VariableGet",
        "K2Node_CallFunction", "K2Node_CommutativeAssociativeBinaryOperator", "K2Node_Knot", "EdGraphNode_Comment"}
    if any(node.get("class", "").rsplit(".", 1)[-1] not in supported for node in nodes):
        return None
    members = sorted({pin["name"] for node in nodes
        if node.get("class", "").rsplit(".", 1)[-1] == "K2Node_VariableGet"
        for pin in node.get("pins") or [] if pin.get("direction") == "output" and pin.get("type") == "bool"})
    if len(members) > 6:
        return None
    cases = [{"properties": dict(zip(members, values)), "expected": False}
        for values in itertools.product((False, True), repeat=len(members))]
    try:
        from unreal_tools.blueprint import evaluate_boolean_gate
        result = json.loads(evaluate_boolean_gate(asset_path, graph["name"], cases))
        rows = result.get("cases") or []
        if (result.get("error") or not result.get("source_unchanged")
                or result.get("execution") != "actual_blueprint_vm_on_transient_instances"
                or len(rows) != len(cases) or any(row.get("properties") != case["properties"]
                    or type(row.get("actual")) is not bool for row, case in zip(rows, cases))):
            return None
        return {"members": members, "outputs": "".join("1" if row["actual"] else "0" for row in rows),
            "order": "itertools.product((False, True), repeat=len(members))",
            "execution": result["execution"], "source_unchanged": True}
    except Exception:
        # Baseline evidence is optional for general discovery. A preservation
        # request must fail closed if the planner cannot obtain this proof.
        return None


def collect_blueprint_development_context(asset_path="", query="", max_assets=12,
                                          max_chars=14000, graph_names=None, allow_missing=False):
    """Resolve one target, follow relevant Blueprint dependencies, expose evidence.

    graph_names requests exact root graphs with pins/links. Outlines are explicitly
    not complete implementations. Fingerprints always cover the full inspected
    assets, independent of the presentation budget or focused graph selection.
    """
    import unreal

    if allow_missing and asset_path:
        # A concrete new /Game package can be inspected for absence without
        # attempting to load a nonexistent Blueprint or opening an editor.
        if not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+", asset_path):
            raise ValueError("New Blueprint context requires an exact /Game package path")
        if not unreal.EditorAssetLibrary.does_asset_exist(asset_path):
            return {"ok": True, "target_asset": asset_path, "assets": [], "relationships": [],
                "missing_targets": [asset_path], "fingerprints": {asset_path: "absent"},
                "scene_identity": {"pid": os.getpid(), "project": unreal.Paths.project_dir()},
                "read_only": True, "allow_missing": True}

    prefer_character = bool(not asset_path and re.search(
        r"\b(?:our|my|the|current|played|this)\s+character\b", query, re.I)
        and not re.search(r"\bselected\s+(?:asset|blueprint)\b", query, re.I))
    root = _resolve_blueprint_path(unreal, asset_path, prefer_character=prefer_character, query=query)
    limit = max(1, min(int(max_assets), 24))
    budget = max(2000, min(int(max_chars), 48000))
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    options = unreal.AssetRegistryDependencyOptions()
    terms = [term[:6] for term in re.findall(r"[A-Za-z]{4,}", query.lower())]
    pending, seen, details, relationships, errors = deque([(root, 0)]), set(), [], [], []
    class_cache = {}
    animation_requested = bool(re.search(r"\b(?:anim(?:ation)?\s*blueprints?|anim\s*graphs?|abp\b|post[- ]process|state\s+machines?)\b", query, re.I))

    def is_blueprint(path):
        if path not in class_cache:
            name = path.rsplit("/", 1)[-1]
            data = registry.get_asset_by_object_path(path + "." + name)
            class_cache[path] = bool(data and "Blueprint" in _safe(data.asset_class_path.asset_name))
        return class_cache[path]
    while pending and len(details) < limit:
        path, depth = pending.popleft()
        if path in seen:
            continue
        seen.add(path)
        try:
            asset = load_asset(unreal, path)
            if asset is None or "Blueprint" not in _safe(asset.get_class().get_name()):
                if path == root:
                    raise ValueError("Target is not a Blueprint: " + path)
                continue
            detail = _blueprint_details(unreal, path, asset)
            details.append(detail)
            if depth >= 3:
                continue
            refs = _references(detail)
            # Registry dependencies add references not exposed by a pin default,
            # e.g. component classes embedded in a graph. Filter before loading.
            try:
                for dependency in registry.get_dependencies(path, options) or []:
                    candidate = str(dependency)
                    if candidate not in _package_paths(candidate):
                        continue
                    if is_blueprint(candidate):
                        refs.append((candidate, "asset_dependency"))
            except Exception as exc:
                errors.append({"asset_path": path, "section": "dependencies", "error": _safe(exc)[:240]})
            refs = list(dict.fromkeys(refs))
            def priority(item):
                kind = item[1].split(":", 1)[0]
                if animation_requested and kind in {"animation_class", "mesh_post_process"}:
                    return 0 if kind == "animation_class" else 1
                return 2 if kind == "parent_class" else 3

            refs.sort(key=lambda item: (priority(item),
                -sum(term in item[0].lower() for term in terms), item[0]))
            for child, reason in refs:
                if child == path:
                    continue
                # Pin defaults also reference meshes, textures and materials.
                # Never load those heavy assets merely to discover their type.
                try:
                    if not is_blueprint(child):
                        continue
                except Exception as exc:
                    if len(errors) < 24:
                        errors.append({"asset_path": child, "section": "reference_class", "error": _safe(exc)[:180]})
                    continue
                relationships.append({"from": path, "to": child, "via": reason})
                if child not in seen and child not in {item[0] for item in pending}:
                    pending.append((child, depth + 1))
        except Exception as exc:
            errors.append({"asset_path": path, "error": _safe(exc)[:240]})

    result = {
        "ok": bool(details and details[0]["asset_path"] == root),
        "scene_identity": {"pid": os.getpid(), "project": getattr(getattr(unreal, "Paths", None), "project_dir", lambda: "")()},
        "target_asset": root,
        "query": str(query)[:400],
        "evidence_kind": "live_blueprint_implementation",
        "fingerprints": {row["asset_path"]: row["fingerprint"] for row in details},
        "assets": [], "relationships": [], "focused_graphs": [], "errors": errors,
        "truncated": bool(pending),
        "omitted_assets": [],
        "graph_detail_instruction": "Outlines are not full implementations. Request unreal_blueprint_context with target=exact asset path and graph_names=[exact graph name] before rewiring existing logic. Preserve existing owners and interfaces.",
    }
    # Reserve space for every asset's identity and graph inventory first. A
    # large MetaHuman must not crowd its actual ability components out of view.
    outlines = [_outline(detail) for detail in details]
    animation_sources = []
    for outline, detail in zip(outlines, details):
        result["assets"].append({"asset_path": outline["asset_path"], "parent_class": outline["parent_class"],
            "graphs": [{"name": graph["name"], "node_count": graph["node_count"]} for graph in outline["graphs"]],
            "variable_names": [row["name"] for row in outline["variables"]], "errors": outline["errors"]})
        animation_sources.extend({"owner": detail["asset_path"], **binding} for binding in detail.get("animation_bindings") or [])
    if animation_sources:
        result["animation_bindings"] = animation_sources[:32]
        result["animation_binding_scope"] = ("Authored component defaults and skeletal-mesh post-process assignments, "
                                             "not runtime class swaps or graph-only references.")
    paths = set(result["fingerprints"])
    for relation in relationships:
        if relation["to"] in paths and not any(row["from"] == relation["from"] and row["to"] == relation["to"] for row in result["relationships"]):
            result["relationships"].append(relation)
    if details:
        requested = set(graph_names or [graph["name"] for graph in details[0].get("graphs") or []
            if re.search(r"\b" + re.escape(graph["name"]) + r"\b", query, re.I)])
        for graph in details[0].get("graphs") or []:
            if graph["name"] not in requested:
                continue
            graph = _readable_graph(graph)
            baseline = _boolean_baseline(root, graph)
            if baseline is not None:
                graph["boolean_baseline"] = baseline
            if len(json.dumps({**result, "focused_graphs": [*result["focused_graphs"], graph]})) <= budget:
                result["focused_graphs"].append(graph)
            else:
                result["truncated"] = True
                # Keep the exact named slice instead of returning only an
                # outline when a production EventGraph is large. Links remain
                # intact even when their other endpoint lies outside the slice.
                terms = set(re.findall(r"[a-z][a-z0-9_]{3,}", query.casefold())) - {
                    "blueprint", "graph", "eventgraph", "existing", "preserve", "original", "only"}
                nodes = graph.get("nodes") or []
                def relevance(node):
                    name = str(node.get("name") or "").casefold()
                    title = str(node.get("title") or "").casefold()
                    return (int(name in query.casefold()), sum(term in title for term in terms))
                ranked = sorted((node for node in nodes if any(relevance(node))), key=relevance, reverse=True)
                subset = {key: child for key, child in graph.items() if key != "boolean_baseline"}
                subset.update(nodes=[], partial=True, total_node_count=len(nodes))
                for node in ranked:
                    trial = {**subset, "nodes": [*subset["nodes"], node]}
                    if len(json.dumps({**result, "focused_graphs": [*result["focused_graphs"], trial]})) <= budget:
                        subset = trial
                if subset["nodes"]:
                    result["focused_graphs"].append(subset)
                else:
                    result["errors"].append({"graph": graph["name"], "error": "Graph exceeds the context budget; narrow the request or increase max_chars."})
        missing = requested - {graph["name"] for graph in details[0].get("graphs") or []}
        result["errors"].extend({"graph": name, "error": "Graph not found."} for name in sorted(missing))
    # Add defaults, component classes and operation titles fairly, favouring
    # assets matching the request. Exact focused graphs take precedence.
    order = sorted(range(len(outlines)), key=lambda index: -sum(term in outlines[index]["asset_path"].lower() for term in terms))
    for field in ("variables", "components", "operations"):
        for index in order:
            asset = result["assets"][index]
            value = outlines[index][field] if field != "operations" else {
                graph["name"]: graph["operations"] for graph in outlines[index]["graphs"]}
            previous = dict(asset)
            if field == "variables":
                asset.pop("variable_names", None)
            asset[field] = value
            if len(json.dumps(result)) > budget:
                result["assets"][index] = previous
                result["truncated"] = True
    # Preserve a hard wire budget even for extreme names/errors/dependency sets.
    while len(json.dumps(result)) > budget and result["relationships"]:
        result["relationships"].pop()
        result["truncated"] = True
    while len(json.dumps(result)) > budget and result.get("animation_bindings"):
        result["animation_bindings"].pop()
        result["animation_bindings_truncated"] = True
        result["truncated"] = True
    while len(json.dumps(result)) > budget and result["assets"]:
        result["omitted_assets"].append(result["assets"].pop()["asset_path"])
        result["truncated"] = True
    if len(json.dumps(result)) > budget:
        return {"ok": False, "target_asset": root, "truncated": True,
                "error": "The context budget is too small for the revision inventory. Increase max_chars or reduce max_assets."}
    return result
