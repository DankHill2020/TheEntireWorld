"""Coalesce request-local reads before applying the retrieval budget.

This is scheduling only. It never caches live context between requests or
replaces the executor's fresh scene/session validation.
"""
from __future__ import annotations

import copy
import json
import hashlib
import time
import re
from pathlib import Path

INSPECTION_CONTEXT_INSTRUCTION = ('\nRegistered tools with context_read_safe=true may be read before planning writes: '
    'request needs/context_requests kind=dcc_registered_inspection, host=current host, target=exact operation key, '
    'params={its literal arguments}, never query. Read existing state only. For new objects plan '
    'readback after creation. For API questions use dcc_api_resolution with query. '
    'Do not use failed preconditions as successful prerequisites. The controller rechecks captured inspector '
    'results before edits; no context read grants permission or proves the requested edit succeeded.')


def initial_inspection_requests(prompt, host, candidates, selection):
    """Read specialized state for known skin or current-level actor targets.

    This supplies facts before inference, not a suggested repair or mutation.
    Explicit sources and destinations share the same read path as model needs.
    """
    if host=='maya' and selection.get('port') and re.search(r'\bcorrective\b|\bcorrective[- ]shapes?\b',prompt,re.I):
        library = re.search(r'\b([A-Za-z_][A-Za-z0-9_:|]*)\.poseLibrary\b',prompt)
        if library:
            return [{'kind':'dcc_registered_inspection','host':host,'session_port':selection['port'],
                'target':'rigging.preview_corrective_library','params':{'library_node':library.group(1)}}]
    from tech_connector.services.universal_dcc_api_service import _authoring_focus
    authoring_request=_authoring_focus(prompt)
    if host == 'blender' and selection.get('port') and _needs_blender_skin_prefetch(authoring_request):
        targets = []
        for candidate in candidates:
            value = candidate.get('value') or {}
            if (candidate.get('source') == 'live_dcc_development_context' and isinstance(value, dict)
                    and value.get('host') == host and value.get('safe_to_bind') and not value.get('truncated')
                    and value.get('session_port') == selection['port']):
                targets.extend(obj['identity']['name'] for obj in value.get('objects') or []
                    if obj.get('type') in {'ARMATURE','MESH'} and (obj.get('identity') or {}).get('name'))
        requests = [{'kind':'dcc_registered_inspection','host':host,'session_port':selection['port'],
            'target':'rigging.inspect_skinning','params':{'armature_name':name,'max_bones':128}}
            for name in list(dict.fromkeys(targets))[:4]]
        return requests or ([
                {'kind':'dcc_registered_inspection','host':host,'session_port':selection['port'],
                 'target':'rigging.inspect_skinning','params':{'armature_name':'','max_bones':128}}]
            if re.search(r'\b(?:selected|this|current|active)\b', prompt, re.I) else [])
    if host=='unreal' and selection.get('port') and not re.search(r'\bblueprints?\b|\b(?:BP|BPC|ABP)_',prompt,re.I):
        paths = list(dict.fromkeys(re.findall(r'/(?:Game|Engine)/[\w/]+(?:\.\w+)?',prompt)))
        if paths:
            return [{'kind':'dcc_registered_inspection','host':host,'session_port':selection['port'],
                'target':'assets.inspect','params':{'asset_path':path.rstrip('/.'),'allow_missing':True,'max_dependencies':0},'max_chars':24000}
                for path in paths[:8]]
        named = re.search(r'\bactor\s+(?:named|called)\s+(?:"([^"]+)"|\x27([^\x27]+)\x27|`([^`]+)`|([A-Za-z_]\w*))', prompt, re.I)
        query = next((v for v in named.groups() if v), None) if named else None
        if query or (re.search(r'\b(?:selected|this|current)\b',prompt,re.I)
                and re.search(r'\b(?:actors?|components?|spline|collision|level|meshes?|objects?)\b',prompt,re.I)):
            requests = [{'kind':'dcc_registered_inspection','host':host,'session_port':selection['port'],
                     'target':'level.inspect_actor','params':{'query':query or 'selected'}}]
            if (re.search(r'\b(?:diagnose|debug|fix|miss(?:es|ing)?)\b', prompt, re.I)
                    and re.search(r'\b(?:visibility|collision)\s+(?:traces?|rays?)\b', prompt, re.I)):
                requests.append({'kind':'dcc_registered_inspection','host':host,'session_port':selection['port'],
                    'target':'physics.probe_collision_trace','params':{'actor_query':query or 'selected'}})
            return requests
    if host != 'maya' or not selection.get('port') or not re.search(r'\b(?:skin|skinning|weights)\b', authoring_request, re.I):
        return []
    from tech_connector.services.dcc_literal_request_service import skin_literal_parameters
    literal = skin_literal_parameters(prompt)
    names = list(literal.get('source_meshes') or [])
    names.extend(literal[key] for key in ('mesh_name', 'target_mesh') if literal.get(key))
    if not names or re.search(r'\b(?:selected|this|current|active)\b', prompt, re.I):
        # Resolve "this mesh" only from the submitted, live-bound selection.
        for row in candidates:
            value = row.get('value') or {}
            if (row.get('kind') == 'dcc_development_context' and row.get('source') == 'live_dcc_development_context'
                    and isinstance(value, dict) and value.get('ok') and value.get('safe_to_bind')
                    and value.get('host') == host and value.get('session_port') == selection['port']):
                names.extend(value.get('target_names') or [])
    names = list(dict.fromkeys(name for name in names if isinstance(name, str) and name))[:8]
    return [{'kind':'dcc_registered_inspection', 'host':host, 'session_port':selection['port'],
             'target':'rigging.inspect_skin', 'params':{'mesh_name':name, 'max_influences':16}}
            for name in names]


def _needs_blender_skin_prefetch(authoring_request):
    """Generic evaluated deformation includes shape keys, not just skinning."""
    if re.search(r'\b(?:skin|skinning|weighted|weights)\b', authoring_request, re.I):
        return True
    if not re.search(r'\bdeform(?:ation|ing|s)?\b', authoring_request, re.I):
        return False
    shape_keys = re.search(r'\b(?:shape[ -]keys?|blend[ -]?shapes?|morph targets?)\b', authoring_request, re.I)
    skin_context = re.search(r'\b(?:rig|rigged|armatures?|bones?|joints?|vertex groups?|influences?)\b', authoring_request, re.I)
    # Only skip the speculative skin read. Scene evidence, the full prompt,
    # and explicit/on-demand skin inspections remain available.
    return not shape_keys or bool(skin_context)


def context_request_host_port(request, facts, host_hint=""):
    host = str(request.get("host") or facts.get("host_hint") or host_hint or "")
    selection = facts.get("application_selection") or {}
    selected_host = str(selection.get("application") or selection.get("host") or "")
    port = request.get("session_port")
    if port is None and (not selected_host or selected_host == host):
        port = selection.get("port")
    if port not in (None, '') and (isinstance(port, bool) or not str(port).isdigit() or not 1 <= int(port) <= 65535):
        raise ValueError('Context inspection requires a valid host session port')
    return host, int(port) if port not in (None, "") else None


def confirmed_prerequisites(candidates):
    """Count distinct identities, never promises, response size, timestamps or failures.

    These keys govern progress only. They are not evidence that an edit ran.
    """
    keys = set()
    for item in candidates:
        value = item.get("value")
        if not isinstance(value, dict) or value.get("ok") is not True:
            continue
        kind, source = item.get("kind"), item.get("source")
        if (kind, source) == ("dcc_registered_inspection", "live_registered_inspection"):
            if value.get("read_completed") and _inspection_evidence_valid(value):
                keys.add((kind, _inspection_key(value["host"], value.get("session_port"),
                                               value["operation"], value["params"])))
        elif (kind, source) == ("dcc_native_api_schema", "live_native_api"):
            meta = item.get("metadata") or {}
            path = (value.get("native_api") or {}).get("path")
            if path and path == meta.get("path") and meta.get("host") and not meta.get("discovery_prefetch"):
                keys.add((kind, meta["host"], meta.get("session_port"), path))
        elif (kind, source) == ("dcc_development_context", "live_dcc_development_context"):
            if not value.get("host") or value.get("truncated") or value.get("errors"):
                continue
            for entity, records, missing in (("object", "objects", "missing_targets"),
                                             ("material", "materials", "missing_materials")):
                scope = (kind, value["host"], value.get("session_port"), entity)
                for target in value.get(records) or ():
                    if isinstance(target, dict) and target.get("identity"):
                        keys.add((*scope, json.dumps(target["identity"], sort_keys=True, default=str)))
                # A verified free destination is a prerequisite too. This is
                # progress evidence only and never authorizes a creation.
                if (value.get("read_only") is True and value.get("safe_to_bind") is True
                        and value.get("allow_missing") is True and isinstance(value.get("fingerprints"), dict)):
                    for name in value.get(missing) or ():
                        if (isinstance(name, str) and name
                                and value["fingerprints"].get(entity + ":" + name) == "absent"):
                            keys.add((*scope, "absent", name))
    return keys


def coalesce_context_requests(requests, *, facts=None, host_hint=""):
    facts = facts or {}
    unique, seen = [], set()
    for source in requests:
        if not isinstance(source, dict):
            raise ValueError("Context requests must be objects")
        row = copy.deepcopy(source)
        if str(row.get("kind") or "").startswith(("dcc_", "unreal_")):
            host, port = context_request_host_port(row, facts, host_hint)
            if host:
                row["host"] = host
            if str(row.get('kind') or '').startswith('unreal_') and host and host!='unreal':
                raise ValueError('Unreal-specific context cannot inspect another host session')
            if port is not None:
                row["session_port"] = port
            if row.get('kind') == 'dcc_api_resolution' and port is not None:
                # Models sometimes label an exact native callable as a broad
                # capability search. Inspect that path directly in the bound
                # host instead of another lexical discovery/model round trip.
                from tech_connector.services.dcc.native_api_catalog_service import validate_native_namespace
                from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
                target = str(row.get('target') or '').strip()
                try:
                    validate_native_namespace(host, target)
                except ValueError:
                    pass
                else:
                    if (target and '.' in target and registered_dcc_operation(host, target) is None
                            and registered_dcc_operation(host, target.removeprefix(host + ".")) is None):
                        # A native definition answers "does this symbol
                        # exist?", not "what else can perform the work?".
                        # Keep distinct purposes even when a native read
                        # can be shared. The companion is local discovery
                        # only and carries no additional execution rights.
                        purpose = str(row.get("query") or "").strip()
                        if purpose and purpose != target:
                            search = {"kind": "dcc_api_resolution", "host": host, "session_port": port,
                                      "target": "", "query": purpose}
                            search_key = json.dumps(search, sort_keys=True, default=str)
                            if search_key not in seen:
                                unique.append(search)
                                seen.add(search_key)
                        row.update(kind='dcc_native_api_schema', target=target)
        if row.get("kind") == "dcc_native_api_schema":
            row["target"] = str(row.get("target") or "").strip()
            identity = {key:row.get(key) for key in ("kind", "host", "session_port", "target")}
        else:
            identity = {key:value for key, value in row.items() if key != "reason"}
        key = json.dumps(identity, sort_keys=True, default=str)
        if key not in seen:
            unique.append(row)
            seen.add(key)
        elif row.get('kind')=='dcc_native_api_schema' and row.get('discovery_prefetch') is not True:
            # An explicit definition request upgrades a coincident prefetch;
            # it must not remain a catalog-only model projection.
            for previous in unique:
                if all(previous.get(field)==row.get(field) for field in ('kind','host','session_port','target')):
                    previous['discovery_prefetch']=False
                    break
    result, groups = [], {}
    for row in unique:
        # Named scene targets share one collector call. Selected-object reads,
        # different allow_missing policies and other semantic fields stay apart.
        targets = row.get("targets") or ([row["target"]] if row.get("target") else [])
        if (row.get("kind") != "dcc_development_context" or not targets
                or not isinstance(targets, list) or not all(isinstance(name, str) for name in targets)):
            result.append(row)
            continue
        identity = {key:value for key, value in row.items() if key not in {"target", "targets", "max_chars", "reason"}}
        key = json.dumps(identity, sort_keys=True, default=str)
        budget = max(2000, min(48000, int(row.get("max_chars") or 18000)))
        previous = groups.get(key)
        names = list(dict.fromkeys((previous or {}).get("targets", []) + targets))
        if previous is not None and len(names) <= 25 and previous["max_chars"] + budget <= 48000:
            previous["targets"] = names
            previous["max_chars"] += budget
        else:
            item = {**row, "target": "", "targets": list(dict.fromkeys(targets)), "max_chars": budget}
            result.append(item)
            groups[key] = item
    return result


def _schema_words(text):
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])',' ',text)
    stop={'a','an','the','to','with','without','as','in','on','at','by','for','from','and','or','of',
          'it','its','this','that','these','those','my','our','your','use','using','add','new','make',
          'create','set','get','keep','leave','preserve','do','not','all','each','any','into','be',
          'is','are','can','should','would','has','have','need'}
    return {word[:-1] if word.endswith('s') and len(word)>3 else word
        for word in re.findall(r'[a-z][a-z0-9]*',text.lower()) if word not in stop}


def observed_native_schema_paths(candidates, host, session_port, query):
    """Prefer matching actual target types over unrelated lexical API names."""
    from tech_connector.services.dcc.native_api_catalog_service import validate_native_namespace
    terms = _schema_words(query)
    ranked = {}
    for candidate in candidates:
        value = candidate.get('value') or {}
        if (candidate.get('source') != 'live_dcc_development_context' or not isinstance(value,dict)
                or value.get('host')!=host or value.get('ok') is not True or value.get('safe_to_bind') is not True
                or value.get('read_only') is not True
                or value.get('truncated') or value.get('session_port')!=session_port):
            continue
        pending=[value];visited=0
        while pending and visited<2048:
            row=pending.pop();visited+=1
            if isinstance(row,dict):
                paths=list(dict.fromkeys(row.get(name) for name in ('native_type','data_type') if isinstance(row.get(name),str)))
                for path in paths:
                    if path.rsplit('.',1)[-1] in {'Object','ID','Struct','StructRNA','PropertyRNA'} and path not in query:
                        continue
                    try:validate_native_namespace(host,path)
                    except ValueError:pass
                    else:
                        overlap=terms & _schema_words(path.rsplit('.',1)[-1])
                        if overlap:ranked[path]=len(overlap)
                pending.extend(child for child in row.values() if isinstance(child,(dict,list)))
            elif isinstance(row,list):
                pending.extend(child for child in row if isinstance(child,(dict,list)))
    return sorted(ranked,key=lambda path:(-ranked[path],path))[:4]


def _schema_followup_paths(rows, query, seen, limit):
    """Rank real member names, not guessed APIs; inspect definitions only."""
    if limit <= 0:
        return []
    # Preservation clauses describe excluded edits, not interfaces to mutate.
    # All names remain visible; this only prioritizes definition reads.
    from tech_connector.services.universal_dcc_api_service import _authoring_focus
    positive_query = _authoring_focus(query)
    terms = _schema_words(positive_query)
    ranked = []
    structs = []
    for row in rows:
        value = row.get('native_api') or {}
        if row.get('ok') is not True or not value.get('path'):continue
        structs.extend(value.get('related_struct_types') or [])
        # A class's collection item types are not automatically prerequisites
        # for every task using that class. Prefetch them only when requested;
        # callable parameter types remain grounded prerequisites above.
        structs.extend(path for path in value.get('related_native_types') or []
            if value.get('kind')!='class' or (
                (words:=_schema_words(path.rsplit('.',1)[-1])) and words<=terms))
        if value.get('kind')!='class' or value.get('native_type_category')=='struct':continue
        names = value.get('member_names') or []
        properties={item.get('identifier') for item in value.get('properties') or [] if isinstance(item,dict)}
        for name in names:
            if not isinstance(name,str) or not name.isidentifier() or name.startswith('_'):continue
            if name in properties:continue  # Its complete RNA contract is already attached.
            if name in {'keys','values','items','get','pop'} and not re.search(
                    r'\bcustom\s+propert|\.'+re.escape(name)+r'\b|\b'+re.escape(name)+r'\s*\(',query,re.I):
                continue  # Generic ID-property methods are not shape-key/value operations.
            # The ordinary variant remains visible in the complete name list.
            if '_with_' in name and name.split('_with_',1)[0] in names:continue
            tokens = _schema_words(name);semantic_tokens = tokens-{'get','set','is','has','from','with'}
            overlap = terms & semantic_tokens
            path = value['path']+'.'+name
            if not overlap or path in seen:continue
            generic={'node','object','mesh','vertex','curve','bone','attribute','data','geometry','group','scene','target','value','control'}
            specific=semantic_tokens-generic
            if specific and not overlap&specific:continue
            unrequested = (tokens & {'remove','delete','import','export','merge','convert','duplicate'})-terms
            score = len(overlap)/max(1,len(semantic_tokens)) + len(overlap)*.1 + (.2 if name.startswith('set_') else .1) - len(unrequested)*2
            ranked.append((-score,path))
    chosen = [path for path in dict.fromkeys(structs) if path not in seen][:limit]
    for _,path in sorted(ranked):
        if path not in chosen:chosen.append(path)
        if len(chosen)>=limit:break
    return chosen


def read_native_schema_context(requests, *, facts, host_hint="", budget_seconds=8.0, query=""):
    """Bind once per host/session and inspect schemas together, never invoke them."""
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    groups, results = {}, {}
    metrics = facts.setdefault("_context_read_metrics", {})
    deadline = time.perf_counter() + budget_seconds
    for row in requests:
        if row.get("kind") == "dcc_native_api_schema" and row.get("target"):
            key = context_request_host_port(row, facts, host_hint)
            groups.setdefault(key, []).append(row["target"])
    for (host, requested_port), paths in groups.items():
        port = requested_port
        try:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("Native API discovery reached its eight-second context budget")
            facade = HostMcpFacade(host)
            ports = facade._find_ports() if port is None else [port]
            if len(ports) != 1:
                raise ValueError("Select one connected host session before native API inspection")
            port = ports[0]
            bound = facade.select_session(port)
            metrics["native_schema_session_binds"] = metrics.get("native_schema_session_binds", 0) + 1
            if not bound.get("ok"):
                raise ValueError(bound.get("error"))
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("Native API discovery reached its eight-second context budget")
            batch = getattr(facade, "native_api_schemas", None)
            if callable(batch):
                receipt = batch(paths, timeout=remaining)
                rounds = receipt.get("bridge_round_trips", 1)
                rows = receipt.get("results") or []
                for path in paths:
                    row = next((item for item in rows
                        if (item.get("native_api") or {}).get("path", item.get("path")) == path), None)
                    results[(host, requested_port, path)] = (row or {
                        "ok": False, "host": host, "path": path,
                        "error": receipt.get("error") or "Missing native schema evidence"}, port)
                # Class descriptions alone do not provide method argument
                # contracts. Expand a small relevant definition bundle before
                # inference, then its actual native struct argument types.
                seen=set(paths);remaining_reads=8;followup_rows=rows
                for _ in range(3):
                    remaining=deadline-time.perf_counter()
                    if remaining_reads<=0 or remaining<=0:break
                    extra=_schema_followup_paths(followup_rows,query,seen,min(4,remaining_reads)) if query else []
                    if not extra:break
                    seen.update(extra);remaining_reads-=len(extra)
                    followup=batch(extra,timeout=remaining);followup_rows=followup.get('results') or []
                    rounds += followup.get('bridge_round_trips',1)
                    for path in extra:
                        row=next((item for item in followup_rows if (item.get('native_api') or {}).get('path',item.get('path'))==path),None)
                        results[(host,requested_port,path)]=(row or {'ok':False,'host':host,'path':path,
                            'error':followup.get('error') or 'Missing native member definition'},port)
                    metrics['native_schema_followup_reads']=metrics.get('native_schema_followup_reads',0)+len(extra)
            else:
                # Older/custom facades still share one binding and deadline.
                rounds = 0
                for path in paths:
                    remaining = deadline - time.perf_counter()
                    if remaining <= 0:
                        raise TimeoutError("Native API discovery reached its eight-second context budget")
                    rounds += 1
                    results[(host, requested_port, path)] = (facade.native_api_schema(path, timeout=remaining), port)
            metrics["native_schema_bridge_round_trips"] = metrics.get("native_schema_bridge_round_trips", 0) + rounds
        except Exception as exc:
            for path in paths:
                results.setdefault((host, requested_port, path), ({"ok": False, "host": host,
                    "path": path, "error": str(exc)}, port))
    return results


def _inspection_params(host, operation, params):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation, validate_dcc_operation_arguments
    descriptor = registered_dcc_operation(host, operation)
    if (descriptor is None or not getattr(descriptor, 'context_read_safe', False)
            or descriptor.mutates_project or operation in {'api.call', 'script.run', 'tool.call', 'native_api.transaction'}
            or getattr(descriptor, 'execution_mode', 'host_native') != 'host_native'):
        raise ValueError('This registered operation is not an approved read-only planning inspector: ' + operation[:128])
    if not isinstance(params, dict):
        raise ValueError('Inspection params must be a literal JSON object')
    if host == 'tech_connector':
        if 'project_root' in params:
            raise ValueError('Native inspection uses the selected project workspace only')
        if operation == 'editor.inspect_level_runtime_replay':
            # This observer compiles products and launches a player. Leave it
            # in the executable graph, never in automatic planning reads.
            raise ValueError('Run level replay as an explicit verification step after planning')
    encoded = json.dumps(params, allow_nan=False, ensure_ascii=False)
    if len(encoded.encode('utf-8')) > 12000 or len(params) > 32:
        raise ValueError('Inspection arguments exceed the bounded planning-read budget')
    pending = [(params, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 12:
            raise ValueError('Inspection arguments are nested too deeply')
        if isinstance(value, dict):
            if '$ref' in value or 'from_action' in value:
                raise ValueError('Planning inspection needs literal arguments, not future action results or native handles')
            pending.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend((child, depth + 1) for child in value)
    resolved = json.loads(json.dumps({**descriptor.optional, **params}, allow_nan=False))
    errors = validate_dcc_operation_arguments(host, operation, resolved, explicit_target=True)
    if errors:
        raise ValueError('; '.join(errors)[:800])
    return resolved


def _inspection_key(host, port, operation, params):
    return json.dumps([host, port, operation, params], sort_keys=True, separators=(',', ':'), allow_nan=False)


def _inspection_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()


def _inspection_fingerprint(value):
    data = {'ok': bool(value.get('ok')), 'result': value.get('result')}
    if value['host'] == 'tech_connector':
        # Native observers have no bridge port. Bind even identical results
        # (e.g. a template list) to the controller's project and exact query.
        data.update(project=value.get('project_fingerprint'), operation=value['operation'], params=value['params'])
    return _inspection_digest(data)


def _quiescent_index_revision(path):
    """Only a closed, checkpointed index can be read without SQLite sidecars."""
    if any(path.with_name(path.name + suffix).exists() for suffix in ('-wal', '-shm', '-journal')):
        return None
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _native_inspection(project, operation, params, deadline):
    """Run a reviewed Garden reader without initializing or upgrading a project."""
    import sqlite3
    from contextlib import closing, nullcontext
    from tech_connector.api import _serialize_public_value
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase, SCHEMA_VERSION
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.services.engine_editor_operation_service import OBSERVERS

    method = operation.removeprefix('editor.')
    if not operation.startswith('editor.') or method not in OBSERVERS:
        raise ValueError('Not a native editor observer')
    path = (project / '.tech_connector' / 'assets.sqlite3').resolve()
    if not path.is_relative_to(project):
        raise ValueError('Native asset index is outside the selected project')
    indexed = path.is_file()
    empty = not indexed and next(project.iterdir(), None) is None

    class InspectionIndex(AssetDatabase):
        # The regular AssetDatabase constructor creates files, runs migrations
        # and opens writable connections. Reuse its readers on one transaction.
        def __init__(self):
            self.database_path = path
            self.cache_root = path.parent / 'derived_data'

        def _connect(self):
            if not indexed:
                raise ValueError('Index this native project before inspecting its assets')
            return nullcontext(connection)

        def _transaction(self):
            raise PermissionError('Planning inspection cannot modify assets')

        def list_assets(self, *, status=None):
            return [] if empty else super().list_assets(status=status)

    remaining = deadline - time.perf_counter()
    if remaining <= 0:
        raise TimeoutError('Native inspection reached its context budget')
    reader = nullcontext()
    if indexed:
        # mode=ro alone creates -wal and -shm files for a closed WAL index.
        # Never ignore a live journal, and discard a closed-index read if
        # the index is replaced or a writer starts while it is being read.
        revision = _quiescent_index_revision(path)
        options = '?mode=ro&immutable=1' if revision else '?mode=ro'
        reader = closing(sqlite3.connect(path.as_uri() + options, uri=True, timeout=min(1, remaining)))
    with reader as connection:
        if indexed:
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA query_only=ON')
            connection.set_progress_handler(lambda: int(time.perf_counter() >= deadline), 1000)
            connection.execute('BEGIN')
            version = connection.execute('SELECT version FROM schema_info LIMIT 1').fetchone()
            if not version or version[0] != SCHEMA_VERSION:
                raise ValueError('Open the native project to update its asset index before inspection')
        editor = open_editor_api(project, database=InspectionIndex())
        result = _serialize_public_value(getattr(editor, method)(**params))
    if indexed and revision and revision != _quiescent_index_revision(path):
        raise ValueError('Native asset index changed during inspection; refresh the proposal')
    if empty and next(project.iterdir(), None) is not None:
        raise ValueError('Native project changed during inspection; refresh the proposal')
    if time.perf_counter() >= deadline:
        raise TimeoutError('Native inspection reached its context budget')
    if isinstance(result, dict) and result.get('ok') is False:
        return {'ok': False, 'failure_payload': result, 'error': result.get('error') or 'Native inspection failed'}
    return {'ok': True, 'result': result}


def _inspection_evidence_valid(value):
    if (not isinstance(value, dict) or value.get('schema') != 'tech_connector.registered_inspection_context.v1'
            or not isinstance(value.get('host'), str) or not value['host']
            or not isinstance(value.get('operation'), str) or not value['operation']
            or not isinstance(value.get('params'), dict) or not isinstance(value.get('error', ''), str)):
        return False
    if not value.get('read_completed'):
        return True
    if value.get('requested_port') is not None and value['requested_port']!=value.get('session_port'):
        return False
    if value['host'] == 'tech_connector':
        if ('session_port' not in value or value['session_port'] is not None or value.get('requested_port') is not None
                or not re.fullmatch(r'[0-9a-f]{64}', str(value.get('project_fingerprint') or ''))):
            return False
    elif type(value.get('session_port')) is not int or not 1 <= value['session_port'] <= 65535:
        return False
    try:
        return value.get('result_fingerprint') == _inspection_fingerprint(value)
    except (TypeError, ValueError, RecursionError):
        return False


def read_registered_inspection_context(requests, *, facts, host_hint='', candidates=(), budget_seconds=8.0):
    """Fetch only registry-reviewed inspectors, without mutation or raw execution.

    These are actual state queries, not schema discovery. Request-local reuse
    avoids duplicate reads; execution always checks their current state again.
    """
    deadline = time.perf_counter() + max(0, min(float(budget_seconds), 8.0))
    metrics = facts.setdefault('_context_read_metrics', {})
    cached = {}
    for candidate in candidates:
        value = candidate.get('value') or {}
        if (candidate.get('kind') == 'dcc_registered_inspection' and candidate.get('source') == 'live_registered_inspection'
                and isinstance(value, dict) and _inspection_evidence_valid(value)):
            cached[_inspection_key(value['host'], value.get('requested_port'), value['operation'], value['params'])] = value
    facades, results = {}, {}
    # Retain one result per target, including explicit timeouts for any
    # remaining reads. The deadline and host binding apply to the whole set.
    for row in (r for r in requests if r.get('kind') == 'dcc_registered_inspection'):
        host, requested_port = context_request_host_port(row, facts, host_hint)
        operation, port = str(row.get('target') or '').strip(), requested_port
        raw_key = _inspection_key(host, requested_port, operation, row.get('params') or {})
        value = {'schema':'tech_connector.registered_inspection_context.v1', 'host':host,
            'operation':operation, 'params':{}, 'requested_port':requested_port,
            'read_only':True, 'execution_permission':False, 'read_completed':False, 'ok':False}
        try:
            params = _inspection_params(host, operation, row.get('params', {}))
            value['params'] = params
            selection = facts.get('application_selection') or {}
            selected_host = str(selection.get('application') or selection.get('host') or '')
            selected_port = selection.get('port')
            if selected_host and selected_host != host:
                raise ValueError('Inspection cannot change the submitted host')
            if selected_port is not None and requested_port is not None and int(selected_port) != requested_port:
                raise ValueError('Inspection cannot change the submitted host session')
            key = _inspection_key(host, requested_port, operation, params)
            if host == 'tech_connector':
                if requested_port is not None or not facts.get('project_root'):
                    raise ValueError('Native inspection needs a selected project workspace and no bridge port')
                project = Path(facts['project_root']).expanduser().resolve()
                if not project.is_dir():
                    raise ValueError('Selected native project workspace is unavailable')
                value['project_fingerprint'] = _inspection_digest(str(project))
            if key in cached and cached[key].get('project_fingerprint') == value.get('project_fingerprint'):
                results[raw_key] = cached[key]
                metrics['registered_inspection_reused_reads'] = metrics.get('registered_inspection_reused_reads', 0) + 1
                continue
            if time.perf_counter() >= deadline:
                raise TimeoutError('Registered inspection reached its eight-second context budget')
            if host == 'tech_connector':
                receipt = _native_inspection(project, operation, params, deadline)
                metrics['registered_inspection_native_reads'] = metrics.get('registered_inspection_native_reads', 0) + 1
            else:
                from tech_connector.services.host_mcp_facade_service import HostMcpFacade
                facade = facades.get((host, requested_port))
                if facade is None:
                    facade = HostMcpFacade(host, environment={'TECH_CONNECTOR_MCP_ALLOW_MUTATION':'0', 'TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION':'0'})
                    ports = facade._find_ports() if requested_port is None else [requested_port]
                    if len(ports) != 1:
                        raise ValueError('Choose one connected host session before inspecting state')
                    port = ports[0]
                    bound = facade.select_session(port)
                    if not bound.get('ok'):
                        raise ValueError(bound.get('error') or 'Host session is unavailable')
                    facades[(host, requested_port)] = facade
                    metrics['registered_inspection_session_binds'] = metrics.get('registered_inspection_session_binds', 0) + 1
                else:
                    port = facade.selected_port
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise TimeoutError('Registered inspection reached its eight-second context budget')
                receipt = facade.run_operation(operation, params, approved=False, timeout=remaining)
                metrics['registered_inspection_bridge_reads'] = metrics.get('registered_inspection_bridge_reads', 0) + 1
                if receipt.get('session_port') != port:
                    raise ValueError('Inspection receipt does not match the bound host session')
            complete = bool(receipt.get('ok') or 'failure_payload' in receipt)
            payload = receipt.get('result') if receipt.get('ok') else receipt.get('failure_payload')
            value.update(session_port=port, ok=bool(receipt.get('ok')), read_completed=complete,
                         result=payload, error=str(receipt.get('error') or '')[:600])
            if complete:
                value['result_fingerprint'] = _inspection_fingerprint(value)
            budget = max(2000, min(48000, int(row.get('max_chars') or 12000)))
            if len(json.dumps(value, allow_nan=False, ensure_ascii=False).encode('utf-8')) > budget:
                raise ValueError('Inspection result exceeds the requested context budget; request a narrower inspector scope')
            cached[key] = value
        except Exception as exc:
            value.update(ok=False, read_completed=False, session_port=port, error=str(exc)[:800])
            value.pop('result', None)
            value.pop('result_fingerprint', None)
        results[raw_key] = value
    return results


def inspection_context_snapshots(candidates):
    snapshots = {}
    for candidate in candidates:
        value = candidate.get('value') or {}
        if (candidate.get('kind') != 'dcc_registered_inspection' or candidate.get('source') != 'live_registered_inspection'
                or not isinstance(value, dict) or not value.get('read_completed') or not value.get('result_fingerprint')):
            continue
        if not _inspection_evidence_valid(value):
            raise ValueError('Planning-inspection evidence changed after capture')
        params = _inspection_params(value['host'], value['operation'], value['params'])
        key = _inspection_key(value['host'], value['session_port'], value['operation'], params)
        snapshot = {key:value[key] for key in ('host', 'session_port', 'operation', 'result_fingerprint')}
        snapshot['params'] = params
        if key in snapshots and snapshots[key]['result_fingerprint'] != snapshot['result_fingerprint']:
            raise ValueError('Registered inspection changed during planning; refresh the proposal')
        snapshots[key] = snapshot
    return list(snapshots.values())


def validate_inspection_snapshots(snapshots, *, project_root=None):
    if not isinstance(snapshots, list) or not snapshots:
        return {'ok':False, 'error':'Invalid planning-inspection snapshot budget'}
    try:
        requests = [{'kind':'dcc_registered_inspection', 'host':s['host'], 'session_port':s['session_port'],
                     'target':s['operation'], 'params':s['params'], 'max_chars':48000} for s in snapshots]
        results = {}
        for start in range(0, len(requests), 16):
            results.update(read_registered_inspection_context(requests[start:start+16], facts={'project_root':project_root},
                budget_seconds=8))
        for request, snapshot in zip(requests, snapshots):
            key = _inspection_key(request['host'], request['session_port'], request['target'], request['params'])
            current = results.get(key) or {}
            if not current.get('read_completed') or current.get('result_fingerprint') != snapshot.get('result_fingerprint'):
                return {'ok':False, 'host':request['host'], 'operation':request['target'],
                        'error':'Inspected host state changed or became unavailable after planning; refresh the proposal'}
        return {'ok':True}
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        return {'ok':False, 'error':'Invalid planning-inspection snapshot: ' + str(exc)[:200]}


def _cached_inspection(host, operation, params, candidates, session_port=None):
    """Match exact query arguments, rejecting evidence from competing sessions."""
    _,port=context_request_host_port({'host':host,'session_port':session_port},{})
    resolved = _inspection_params(host, operation, params)
    matches = [row['value'] for row in candidates if row.get('kind') == 'dcc_registered_inspection'
        and row.get('source') == 'live_registered_inspection' and isinstance(row.get('value'), dict)
        and row['value'].get('host') == host and row['value'].get('operation') == operation
        and row['value'].get('params') == resolved
        and (port is None or row['value'].get('session_port') == port)]
    if any(not _inspection_evidence_valid(value) for value in matches):
        raise ValueError('Planning-inspection evidence changed after capture')
    identities = {(r.get('session_port'), r.get('result_fingerprint'), r.get('error')) for r in matches}
    if len(identities) > 1:
        raise ValueError('Conflicting registered inspection evidence; refresh the proposal')
    return matches[0] if matches else None


def planning_inspection_requests(plan, candidates):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    requests = []
    for call in plan.get('function_calls') or []:
        args = call.get('arguments') or {}
        host, operation = str(args.get('host') or ''), str(args.get('operation') or '')
        descriptor = registered_dcc_operation(host, operation)
        if call.get('action_type') == 'execute_dcc' and (descriptor is None or descriptor.mutates_project):
            break  # A post-edit inspection must observe the actual edit later.
        if call.get('action_type') != 'query_dcc' or not getattr(descriptor, 'context_read_safe', False):
            continue
        params = args.get('params') or {}
        try:
            if _cached_inspection(host, operation, params, candidates, args.get('session_port')) is None:
                requests.append({'kind':'dcc_registered_inspection', 'host':host, 'target':operation,
                                 **({'session_port':args['session_port']} if args.get('session_port') is not None else {}),
                                 'params':copy.deepcopy(params)})
        except ValueError:
            # Invalid/future arguments belong to ordinary planner validation,
            # not an early host call with guessed dependency values.
            continue
    return requests


def _inspection_succeeded(value):
    """A completed native failure is useful evidence, never a prerequisite."""
    result = value.get('result')
    return (value.get('read_completed') is True and value.get('ok') is True
        and not value.get('error') and not (isinstance(result, dict) and result.get('ok') is False))


def planning_inspections_completed(requests,candidates):
    """Require exact successful captured reads before reusing a prepared plan."""
    for request in requests:
        if request.get('kind')!='dcc_registered_inspection':return False
        try:
            observed=_cached_inspection(str(request.get('host') or ''),str(request.get('target') or ''),request.get('params') or {},candidates,request.get('session_port'))
        except ValueError:return False
        if not observed or not _inspection_succeeded(observed):return False
    return bool(requests)


def inspection_precondition_findings(plan, candidates):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    findings = []
    for call in plan.get('function_calls') or []:
        args = call.get('arguments') or {}
        host, operation = str(args.get('host') or ''), str(args.get('operation') or '')
        descriptor = registered_dcc_operation(host, operation)
        if call.get('action_type') == 'execute_dcc' and (descriptor is None or descriptor.mutates_project):
            break
        if call.get('action_type') != 'query_dcc' or not getattr(descriptor, 'context_read_safe', False):
            continue
        try:
            observed = _cached_inspection(host, operation, args.get('params') or {}, candidates, args.get('session_port'))
            if observed and not _inspection_succeeded(observed):
                findings.append('The exact pre-edit inspection ' + operation + ' failed: ' + observed.get('error', '')[:600]
                    + '. Correct these arguments/preconditions or choose a method that supports the existing state. Do not repeat this as a valid prerequisite.')
        except ValueError:
            continue
    return findings


def consume_planning_inspections(plan, candidates):
    """Reuse completed prefix reads; keep checks and post-edit reads executable.

    Only controller-captured JSON can bind a reused output. Its snapshot must
    pass executor preflight, and no edit/approval is synthesized by this helper.
    """
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from tech_connector.services.action_execution_engine import resolve_output_references
    original = plan.get('function_calls') or []
    consumed, retained, mapping = {}, [], {}
    # A cached value may replace a data input, never an ordering or inspection edge.
    from ..task_graph import dependency_findings, references
    from .revision_bindings import rebind_positions
    explicit = ("depends_on", "dependencies", "inspection_source_calls", "inspection_source_actions")
    pinned = {source for row in original for source in references({k:row[k] for k in explicit if k in row})
              if isinstance(source, str)}
    mutated = False
    for index, call in enumerate(original, 1):
        args = call.get('arguments') or {}
        host, operation = str(args.get('host') or ''), str(args.get('operation') or '')
        descriptor = registered_dcc_operation(host, operation)
        if call.get('action_type') == 'execute_dcc' and (descriptor is None or descriptor.mutates_project):
            mutated = True
        observed = None
        if (not mutated and call.get('action_type') == 'query_dcc' and getattr(descriptor, 'context_read_safe', False)
                and f"planned_{index}" not in pinned
                and not any(call.get(key) for key in ('expected_outcomes', 'check_ids', *explicit))):
            try:
                observed = _cached_inspection(host, operation, args.get('params') or {}, candidates, args.get('session_port'))
            except ValueError:
                pass
        old_id = 'planned_' + str(index)
        if observed and _inspection_succeeded(observed):
            consumed[old_id] = {'result':copy.deepcopy(observed.get('result'))}
        else:
            retained.append(copy.deepcopy(call))
            mapping[old_id] = 'planned_' + str(len(retained))
    if not consumed or not mutated:
        return plan
    available = set()
    for index, call in enumerate(original, 1):
        owner = f"planned_{index}"
        invalid = next(dependency_findings(call, owner, available), None)
        if invalid:
            raise ValueError(invalid)
        available.add(owner)
    def remap(value):
        if isinstance(value, dict):
            if 'from_action' in value and 'result_path' in value:
                if value['from_action'] in consumed:
                    return copy.deepcopy(resolve_output_references(value, consumed, strict=True))
                return value
            return {key:remap(item) for key,item in value.items()}
        return [remap(item) for item in value] if isinstance(value, list) else value
    updated = {**plan, 'function_calls':rebind_positions(remap(retained), mapping),
               'planning_inspections_reused':len(consumed)}
    # The shared model must still propose every actual edit in the user's goal.
    return updated
