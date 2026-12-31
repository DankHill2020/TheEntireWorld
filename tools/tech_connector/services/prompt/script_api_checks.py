"""Verify script calls against known host APIs and request missing signatures."""

from __future__ import annotations

from typing import Any


def _window_script_preflight(codec, batch, candidates, *, ports=None):
    """Ask for missing contracts before other proposals depend on speculative code.

    Reuse the final verifier's binding and reference analysis. This never
    imports or runs proposed code and never supplies an execution receipt.
    """
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    scripts, problems = [], []
    for item in batch:
        binding = codec.bindings[item["op"]]
        fixed = binding.get("fixed_arguments") or {}
        if binding.get("action_type") not in {"query_dcc", "execute_dcc"}:
            continue
        params = {**(binding.get("fixed_values") or {}), **(item.get("args") or {})}
        if fixed.get("operation") != "script.run":
            # Only literal typed payloads are in dispatch form here. Selectors,
            # transactions and projected properties need canonical expansion.
            if (fixed.get("host") and fixed.get("operation") and binding.get("nested_field") == "params"
                    and not any(binding.get(k) for k in ("created_asset_selectors", "property_bindings",
                                                         "native_objects", "asset_inputs"))):
                problems.extend(validate_dcc_operation_arguments(
                    fixed["host"], fixed["operation"], params, explicit_target=True))
            continue
        scripts.append({"action_type":"execute_dcc", "arguments":{**fixed, "params":params}})
    if problems:
        return problems, []
    if not scripts:
        return [], []
    findings, pending, reports = _check_script_api_references({"function_calls":scripts}, candidates, ports=ports)
    # Never choose between ambiguous sessions. Finding an offline name
    # cannot verify the callable against the user's active application.
    if any(row.get("status") == "unverified" for row in reports):
        return findings, []
    return findings, [{"kind":req["kind"], "target":req["target"]} for req in pending]


def _check_script_api_references(plan, candidates, *, ports=None):
    """Compare script references with same-session native evidence, not a critic."""
    import hashlib
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from tech_connector.services.dcc_script_scope_service import script_native_references
    from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS
    findings, pending, reports = [], [], []
    pending_keys = set()
    for call in plan.get('function_calls') or []:
        args = call.get('arguments') or {}
        host = str(args.get('host') or plan.get('host') or '')
        if (call.get('action_type') not in {'execute_dcc', 'query_dcc'}
                or args.get('operation') != 'script.run' or host not in NATIVE_API_ROOTS):
            continue
        source = (args.get('params') or {}).get('code')
        if not isinstance(source, str) or not source.strip():
            continue  # The ordinary source/syntax contract reports this.
        descriptor = registered_dcc_operation(host, 'script.run')
        session_ports = {int((row.get('metadata') or {}).get('session_port') or
                             (row.get('value') or {}).get('session_port'))
            for row in candidates if isinstance(row.get('value'), dict)
            and ((row.get('metadata') or {}).get('host') or row['value'].get('host')) == host
            and row.get('source') in {'live_native_api', 'live_dcc_development_context'}
            and ((row.get('metadata') or {}).get('session_port') or row['value'].get('session_port'))}
        if ports and host in ports:
            session_ports = {ports[host]}
        if len(session_ports) != 1:
            # Offline discovery cannot claim live API validity. Existing
            # connection/session gates still apply before host execution.
            reports.append({'host': host, 'status': 'unverified',
                'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
                'reason': 'One bound live host session is required.'})
            try:
                preliminary = script_native_references(source, host,
                    getattr(descriptor, 'script_global_modules', {}) or {})
            except (SyntaxError, ValueError, RecursionError):
                preliminary = {}
            if preliminary.get('references'):
                findings.append('script.run.code: native API preflight requires one bound live {} session; '
                    'offline names or ambiguous sessions cannot verify this script.'.format(host))
            if preliminary.get('reason'):
                findings.append('script.run.code: ' + preliminary['reason'])
            continue
        port = next(iter(session_ports))
        evidence = {}
        for row in candidates:
            metadata = row.get('metadata') or {}
            if (row.get('kind') == 'dcc_native_api_schema' and row.get('source') == 'live_native_api'
                    and metadata.get('host') == host and metadata.get('session_port') == port):
                evidence[str(metadata.get('path') or '')] = row.get('value') or {}
        classes = {path for path, value in evidence.items() if value.get('ok')
                   and (value.get('native_api') or {}).get('kind') == 'class'}
        try:
            analysis = script_native_references(source, host,
                getattr(descriptor, 'script_global_modules', {}) or {}, class_paths=classes)
        except (SyntaxError, ValueError, RecursionError):
            continue  # The ordinary syntax contract supplies the exact error.
        missing, invalid, checked = [], [], []
        reported = set()
        for reference in analysis['references']:
            path = reference['path']
            value = evidence.get(path)
            if value is None:
                missing.append(path)
                if (host, port, path) not in pending_keys:
                    pending_keys.add((host, port, path))
                    pending.append({'kind': 'dcc_native_api_schema', 'host': host,
                        'session_port': port, 'target': path, 'query': path,
                        'reason': 'Preflight the actual generated script API before approval; never invoke the generated source.'})
            elif not value.get('ok'):
                invalid.append(path)
                if (path, 'lookup') not in reported:
                    reported.add((path, 'lookup'))
                    findings.append('script.run.code line {}: native API {} could not be verified in the bound {} session: {}. '
                        'Repair the call using actual native definitions; do not guess a replacement.'.format(
                            reference['line'], path, host, str(value.get('error') or 'Native inspection failed')[:500]))
            elif reference.get('usage') == 'receiver_class':
                if path not in classes:
                    invalid.append(path)
                    findings.append('script.run.code line {}: {} is not a verified subsystem class in this session.'.format(
                        reference['line'],path))
                else:
                    checked.append(path)
            elif (value.get('native_api') or {}).get('callable') is not True:
                invalid.append(path)
                if (path, 'callable') not in reported:
                    reported.add((path, 'callable'))
                    findings.append('script.run.code line {}: {} is not callable in the bound {} session.'.format(
                        reference['line'], path, host))
            else:
                checked.append(path)
                schema = value.get('native_api') or {}
                keyword_contract = schema.get('keyword_contract') or {}
                names = None
                if keyword_contract.get('complete') is True:
                    names = set(keyword_contract.get('names') or [])
                elif 'parameters' in schema and not any(
                        p.get('kind') == 'VAR_KEYWORD' for p in schema['parameters']):
                    names = {p['name'] for p in schema['parameters']
                             if p.get('kind') in {'POSITIONAL_OR_KEYWORD', 'KEYWORD_ONLY'}}
                if names is not None:
                    for keyword in reference.get('keyword_names') or []:
                        if keyword not in names:
                            invalid.append(path)
                            if (path, 'keyword', keyword) not in reported:
                                reported.add((path, 'keyword', keyword))
                                findings.append('script.run.code line {}: {} does not accept keyword {!r} in the bound {} session. '
                                    'Use its actual native parameter/flag contract.'.format(reference['line'], path, keyword, host))
        if analysis.get('reason'):
            findings.append('script.run.code: ' + analysis['reason'])
        reports.append({'host': host, 'session_port': port,
            'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
            'status': 'blocked' if invalid else 'incomplete' if missing or analysis.get('reason') else 'static_references_checked',
            'checked_paths': sorted(set(checked)), 'unverified_paths': sorted(set(missing)),
            'invalid_paths': sorted(set(invalid)),
            'unresolved_attribute_calls': analysis.get('unresolved_attribute_calls', 0),
            'scope': analysis.get('scope'),
            'behavior_verified': False, 'signatures_and_arguments_verified': False})
    # Keep one actionable finding per exact message in repair context.
    return list(dict.fromkeys(findings)), pending, reports


def _native_schema_requests(plan: dict[str, Any], candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill missing discovery prerequisites instead of ending at an API-name list."""
    requests = []
    known = {(str((item.get("metadata") or {}).get("host")), str((item.get("metadata") or {}).get("path")))
             for item in candidates if item.get("source") == "live_native_api"}
    for call in plan.get("function_calls") or []:
        args = call.get("arguments") or {}
        if call.get("action_type") != "execute_dcc" or args.get("operation") != "native_api.transaction":
            continue
        host = str(args.get("host") or plan.get("host") or "")
        params = args.get("params") or {}
        for step in params.get("steps") or []:
            if not isinstance(step, dict):
                continue
            for item in [step, *(step.get("rollback") or [])]:
                path = item.get("path") if isinstance(item, dict) else None
                if path and (host, str(path)) not in known:
                    requests.append({"kind":"dcc_native_api_schema", "host":host, "target":str(path),
                                     "query":str(path), "reason":"Verify the native API before composing/executing host edits.",
                                     **({"session_port":params["session_port"]} if params.get("session_port") else {})})
                    known.add((host, str(path)))
    return requests
