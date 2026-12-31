"""Shared bridge-bound context and freshness checks for creative hosts.

Adapters register scene.development_context in the existing operation registry.
Unreal's specialized Blueprint collector continues to use its existing adapter.
"""
from __future__ import annotations


def needs_asset_directory(resolution):
    """Only prefetch for a matching reader that actually takes an asset identity."""
    return any(tool.get("mutates_project") is False
               and {"asset_path", "asset_paths"}.intersection(tool.get("required") or ())
               for stage in resolution.get("stages", ()) if isinstance(stage, dict)
               for tool in stage.get("typed_candidates", ()) if isinstance(tool, dict))


def asset_directory_evidence(snapshot):
    """Keep native identities, classes and completeness separate from model assumptions."""
    if not isinstance(snapshot, dict) or snapshot.get("ok") is not True:
        return None
    rows = snapshot.get("assets")
    count = snapshot.get("asset_count")
    if (not isinstance(rows, list) or type(count) is not int or count != len(rows)
            or snapshot.get("asset_registry_ready") is not True
            or snapshot.get("directory") not in ("/Game", "/Game/")):
        return None
    assets = []
    for row in rows:
        if (not isinstance(row, dict)
                or not all(isinstance(row.get(k), str) and row[k] for k in ("package", "class"))
                or not row["package"].startswith("/Game/")):
            return None
        assets.append([row["package"], row["class"]])
    if len({path.casefold() for path, _ in assets}) != len(assets):
        return None
    # Never substitute a sample for the requested search. Large projects retain
    # their regular targeted inspection path without adding a large prefix.
    if sum(len(path) + len(kind) + 8 for path, kind in assets) > 2048:
        return None
    return {"kind": "asset_directory", "source": "project.snapshot", "confidence": 1.0,
            "value": {"scope": "/Game/", "complete": True, "asset_count": count,
                      "package_and_class": assets,
                      "limits": "Current project packages only. Does not establish compatibility, actor state or external content."}}


def supports_development_context(host):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    return registered_dcc_operation(host, "scene.development_context") is not None


def read_development_context(host, *, targets=None, session_port=None, max_chars=14000, allow_missing=False, material_targets=None, candidate_targets=None):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    if not supports_development_context(host):
        return {"ok": False, "host": host, "error": "No live development-context adapter registered for this host."}
    targets=[targets] if isinstance(targets,str) else targets or []
    material_targets=[material_targets] if isinstance(material_targets,str) else material_targets or []
    candidate_targets=[candidate_targets] if isinstance(candidate_targets,str) else [] if candidate_targets is None else candidate_targets
    if (not isinstance(targets,(list,tuple)) or not isinstance(material_targets,(list,tuple))
            or not isinstance(candidate_targets,(list,tuple)) or len(candidate_targets)>16
            or any(not isinstance(name,str) or not name.strip() or len(name)>1024 for name in [*targets,*material_targets,*candidate_targets])
            or type(max_chars) is not int):
        return {'ok':False,'host':host,'error':'Use explicit object/material names and an integer context budget.'}
    # Keep native reads bounded, while allowing a multi-asset request to bind
    # more than one host-side batch. Merge only within the same scene identity;
    # the aggregate still has to fit the caller's original context budget.
    named=[('object',name) for name in dict.fromkeys(targets or [])]
    named += [('material',name) for name in dict.fromkeys(material_targets or [])]
    if len(named)>64:
        return {'ok':False,'host':host,'error':'Narrow development context to at most 64 explicit targets.'}
    if candidate_targets and len(named)>8:
        return {'ok':False,'host':host,'error':'Resolve name hints with at most eight explicit targets per focused read.'}
    if len(named)>8:
        import json
        merged=None
        for offset in range(0,len(named),8):
            chunk=named[offset:offset+8]
            value=read_development_context(host,targets=[name for kind,name in chunk if kind=='object'],
                material_targets=[name for kind,name in chunk if kind=='material'],session_port=session_port,
                max_chars=max_chars,allow_missing=allow_missing)
            if not value.get('ok') or not value.get('safe_to_bind') or value.get('truncated'):
                return {**value,'ok':False,'error':value.get('error') or 'A bounded development-context batch was incomplete.'}
            if merged is None:
                merged=value
                continue
            if (value.get('scene_identity')!=merged.get('scene_identity') or value.get('session_port')!=merged.get('session_port')
                    or any(merged.get('fingerprints',{}).get(key,digest)!=digest for key,digest in value.get('fingerprints',{}).items())):
                return {'ok':False,'host':host,'error':'The scene or target changed between development-context batches.'}
            for key in ('target_names','material_names','objects','materials','node_graphs','missing_targets','missing_materials','errors'):
                if key in value:
                    if not isinstance(value[key],list) or not isinstance(merged.get(key,[]),list):
                        return {'ok':False,'host':host,'error':'Development-context adapter returned an invalid collection.'}
                    merged[key]=merged.get(key,[])+value[key]
            merged.setdefault('fingerprints',{}).update(value.get('fingerprints',{}))
        merged['context_batches']=(len(named)+7)//8
        if len(json.dumps(merged,default=str,ensure_ascii=False))>max(2000,min(int(max_chars),48000)):
            return {'ok':False,'host':host,'safe_to_bind':False,'error':'Combined development context exceeds the requested budget; narrow the targets or request focused details.'}
        return merged
    try:
        facade = HostMcpFacade(host)
        ports = facade._find_ports() if session_port is None else [int(session_port)]
        if len(ports) != 1:
            return {"ok": False, "host": host, "error": "Choose one connected host session before inspecting development context."}
        bound = facade.select_session(ports[0])
        if not bound.get("ok"):
            return bound
        params = {"targets": list(targets or []), "max_chars": max_chars}
        if candidate_targets:
            from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
            if 'candidate_targets' not in dcc_operation_registry(host)['scene.development_context'].optional:
                return {'ok':False,'host':host,'error':'This adapter has no exact name-hint resolver.'}
            params.update(candidate_targets=list(candidate_targets),max_objects=16)
        if material_targets:
            params["material_targets"] = list(material_targets)
        if allow_missing:
            params["allow_missing"] = True
        receipt = facade.run_operation("scene.development_context", params, timeout=8)
        value = receipt.get("result")
        if not receipt.get("ok") or not isinstance(value, dict):
            failure = receipt.get('failure_payload')
            if isinstance(failure, dict):
                return {**failure, 'ok':False, 'host':host, 'session_port':ports[0]}
            return {"ok": False, "host": host, "error": receipt.get("error") or "Host returned no development context."}
        return {**value, "host": host, "session_port": ports[0]}
    except Exception as exc:
        return {"ok": False, "host": host, "error": str(exc)[:400]}


def read_reference_sessions(target_host, references):
    """Resolve explicit read-only references separately from the sole write target.

    Accept identities, never caller-supplied observations, bindings or tool calls.
    A fresh, bounded bridge read supplies planning evidence. The usual graph
    preflight will compare the same scene and object fingerprints at apply time.
    """
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    from tech_connector.services.universal_dcc_api_service import normalize_host
    from tech_connector.services.unreal.unreal_development_context_service import read_blueprint_development_context

    if not isinstance(references, list) or not 1 <= len(references) <= 4:
        raise ValueError("Choose one to four reference sessions.")
    seen = {normalize_host(target_host)}
    candidates = []
    for ref in references:
        if not isinstance(ref, dict) or set(ref) - {"host", "port", "session_id", "scene", "targets"}:
            raise ValueError("Supply reference session identities and target names only.")
        host = normalize_host(str(ref.get("host") or ""))
        port, targets = ref.get("port"), ref.get("targets")
        if not host or host in seen or (host != "unreal" and not supports_development_context(host)):
            raise ValueError("Select one supported reference session per application, separate from the edit target.")
        seen.add(host)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Select the exact reference session port.")
        if (not isinstance(targets, list) or not 1 <= len(targets) <= (1 if host == "unreal" else 8)
                or any(not isinstance(name, str) or not name.strip() or len(name) > 1024 for name in targets)):
            raise ValueError("Specify up to eight named objects or one Unreal Blueprint per reference.")
        sessions = HostMcpFacade(host).sessions().get("sessions") or []
        matched = [s for s in sessions if s.get("ok") and str(s.get("port")) == str(port)]
        if len(matched) != 1 or any(ref.get(k) and matched[0].get(k) != ref[k] for k in ("session_id", "scene")):
            raise ValueError(f"Refresh the {host} reference. Its session or scene has changed.")
        if host == "unreal":
            kind, source = "unreal_blueprint_context", "live_semantic_collector"
            value = read_blueprint_development_context(target=targets[0], session_port=port, max_chars=10000)
        else:
            kind, source = "dcc_development_context", "live_dcc_development_context"
            value = read_development_context(host, targets=targets, session_port=port, max_chars=10000)
        if (not value.get("ok") or value.get("session_port") != port or value.get("truncated")
                or not value.get("scene_identity") or not isinstance(value.get("fingerprints"), dict)
                or not value["fingerprints"] or not all(value["fingerprints"].values())
                or value.get("missing_targets") or value.get("safe_to_bind") is False):
            raise ValueError(f"Cannot verify the {host} reference. Refresh the scene or narrow the targets.")
        if host != "unreal" and (not value.get("safe_to_bind") or value.get("host") != host
                                 or set(value.get("target_names") or []) != set(targets)):
            raise ValueError(f"Could not bind the requested {host} objects.")
        candidates.append({"kind": kind, "source": source, "confidence": 1.0,
                           "value": {**value, "host": host, "reference_only": True}})
    return candidates


def retains_reference_bindings(references, graph):
    """A replan or graph compilation may not drop any reference precondition."""
    from tech_connector.services.unreal.unreal_development_context_service import blueprint_context_snapshot
    expected = blueprint_context_snapshot(references)
    if expected:
        actual = graph.get("unreal_context_snapshot") or {}
        if (expected.get("invalid") or actual.get("session_port") != expected["session_port"]
                or actual.get("scene_identity") != expected.get("scene_identity")
                or any(actual.get("fingerprints", {}).get(k) != v for k, v in expected["fingerprints"].items())):
            return False
    return all(row in (graph.get("dcc_context_snapshots") or []) for row in context_snapshots(references))


def context_snapshots(candidates):
    snapshots = {}
    for row in candidates:
        value = row.get("value") or {}
        if (row.get("kind") != "dcc_development_context" or row.get("source") != "live_dcc_development_context"
                or not value.get("ok") or not value.get("safe_to_bind") or not value.get("fingerprints")):
            continue
        key = (value["host"], value["session_port"])
        previous = snapshots.get(key)
        if previous and (previous["scene_identity"] != value["scene_identity"] or
                any(previous["fingerprints"].get(name, digest) != digest for name, digest in value["fingerprints"].items())):
            raise ValueError("Development context changed during planning. Refresh the proposal.")
        snapshots[key] = {"host": value["host"], "session_port": value["session_port"],
            "scene_identity": value["scene_identity"],
            "target_names": list(dict.fromkeys((previous or {}).get("target_names", []) + value["target_names"])),
            "fingerprints": {**(previous or {}).get("fingerprints", {}), **value["fingerprints"]}}
        materials = list(dict.fromkeys((previous or {}).get("material_names", []) + value.get("material_names", [])))
        if materials:
            snapshots[key]["material_names"] = materials
        if value.get("allow_missing") or (previous or {}).get("allow_missing"):
            snapshots[key]["allow_missing"] = True
    return list(snapshots.values())


def planning_context_requests(plan, *, candidates=()):
    """Prefetch observations, while retaining post-build inspectors in order."""
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    mutated_hosts, requests = set(), []
    observed_materials = {(row["value"].get("host"), name) for row in candidates
        if row.get("kind") == "dcc_development_context" and isinstance(row.get("value"), dict)
        and row["value"].get("ok") for name in row["value"].get("material_names", [])}
    for call in plan.get("function_calls") or []:
        args = call.get("arguments") or {}
        host, operation = args.get("host"), args.get("operation")
        descriptor = dcc_operation_registry(host).get(operation)
        if (descriptor and descriptor.inspection.get("context_kind") == "material"
                and call.get("action_type") == "execute_dcc"):
            name = (args.get("params") or {}).get("material_name")
            if isinstance(name, str) and (host, name) not in observed_materials:
                requests.append({"kind": "dcc_development_context", "host": host, "target": "", "targets": [],
                    "material_targets": [name], "allow_missing": True})
                observed_materials.add((host, name))
        if call.get("action_type") == "execute_dcc" and descriptor and descriptor.mutates_project:
            mutated_hosts.add(host)
        if (call.get("action_type") == "query_dcc" and operation == "scene.development_context"
                and host not in mutated_hosts):
            params = args.get("params") or {}
            absent = {key for row in candidates
                if row.get("kind") == "dcc_development_context" and row.get("source") == "live_dcc_development_context"
                and isinstance(row.get("value"), dict) and row["value"].get("host") == host
                and row["value"].get("ok") and row["value"].get("safe_to_bind")
                for key, digest in row["value"].get("fingerprints", {}).items() if digest == "absent"}
            names = ["object:" + name for name in params.get("targets", []) if isinstance(name, str)]
            names += ["material:" + name for name in params.get("material_targets", []) if isinstance(name, str)]
            if absent.intersection(names):
                # A pre-build read of a verified new identity must not fail as
                # an existing-object lookup. Never relax post-edit readbacks.
                params = {**params, "allow_missing": True}
                args["params"] = params
            requests.append({"kind": "dcc_development_context", "host": host, "target": "",
                "targets": params.get("targets", []), "max_chars": params.get("max_chars", 14000),
                **({"allow_missing": True} if params.get("allow_missing") is True else {})})
            if params.get("material_targets"):
                requests[-1]["material_targets"] = list(params["material_targets"])
    from tech_connector.services.prompt.prompt_context_request_service import planning_inspection_requests
    return requests + planning_inspection_requests(plan, candidates)


def validate_context_snapshots(snapshots):
    for snapshot in snapshots:
        objects = snapshot["target_names"]
        materials = snapshot.get("material_names") or []
        named = [(False,n) for n in objects] + [(True,n) for n in materials]
        if len(named)>64:
            return {"ok":False,"host":snapshot["host"],"error":"Review at most 64 targets per session."}
        fingerprints = {}
        for offset in range(0,max(1,len(named)),8):
            chunk = named[offset:offset+8]
            batch_materials = [n for material,n in chunk if material]
            current = read_development_context(snapshot["host"],targets=[n for material,n in chunk if not material],
                session_port=snapshot["session_port"],max_chars=48000,
                **({"allow_missing":True} if snapshot.get("allow_missing") else {}),
                **({"material_targets":batch_materials} if batch_materials else {}))
            if (not current.get("ok") or not current.get("safe_to_bind") or current.get("truncated")
                    or current.get("scene_identity") != snapshot["scene_identity"]
                    or current.get("session_port") != snapshot["session_port"]):
                return {"ok":False,"host":snapshot["host"],"changed_targets":[],
                        "error":current.get("error") or "Host session or scene changed. Refresh the proposal."}
            for key,digest in current.get("fingerprints",{}).items():
                if fingerprints.setdefault(key,digest)!=digest:
                    return {"ok":False,"host":snapshot["host"],"changed_targets":[key],
                            "error":"Target changed during verification. Refresh the proposal."}
        changed = [key for key, digest in snapshot["fingerprints"].items()
                   if fingerprints.get(key) != digest]
        if (not current.get("ok") or not current.get("safe_to_bind") or changed
                or current.get("scene_identity") != snapshot["scene_identity"]):
            return {"ok": False, "host": snapshot["host"], "changed_targets": changed,
                "error": "The inspected host session, scene or target changed. Refresh the proposal before editing."}
    return {"ok": True}
