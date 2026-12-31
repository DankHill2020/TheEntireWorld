"""Bounded prior execution evidence for a fresh, explicitly scoped DCC plan.

Receipts are data, never permission to replay an action or reuse native handles.
The current request still collects live context and requires normal approval.
"""
from __future__ import annotations

import json
import hashlib
import re
from itertools import islice


def _goal(text):
    return ' '.join(str(text or '').split()).casefold()


def _excerpt(value, limit):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:limit], len(text) > limit


def _failure_arguments(arguments, diagnostic):
    """Show the failing source location, rather than an arbitrary code prefix."""
    params = arguments.get('params') or {}
    source = params.get('code') if isinstance(params, dict) else None
    if arguments.get('operation') != 'script.run' or not isinstance(source, str):
        return _excerpt(params, 1000)
    lines = source.splitlines()
    # The last valid <string> frame belongs to the submitted script; earlier
    # frames can belong to bridge wrappers. It remains evidence, not a ref.
    frames = [int(value) for value in re.findall(r'File [\'\"]<string>[\'\"], line (\d+)', diagnostic)]
    line = next((value for value in reversed(frames) if 1 <= value <= len(lines)), None)
    start = max(0, line - 3) if line else 0
    selected = lines[start:start + 5]
    excerpt, cut = _excerpt('\n'.join(selected), 600)
    return json.dumps({'code_excerpt': excerpt, 'first_line': start + 1,
        'line_count': len(lines), 'sha256': hashlib.sha256(source.encode()).hexdigest(),
        'complete': not cut and start == 0 and len(selected) == len(lines)}, ensure_ascii=False), (
            cut or start != 0 or len(selected) != len(lines))


def _failure_diagnostic(result):
    # Bridges often repeat the same exception in error, stderr and traceback.
    # Keep unique lines and the terminal error, without a repeated transcript.
    lines = list(dict.fromkeys(line for key in
        ('error', 'exception_message', 'stderr', 'traceback', 'unresolved_blocker')
        for line in str(result.get(key) or '').splitlines() if line.strip()))
    text = '\n'.join(lines)
    if len(text) <= 900:
        return text, False
    return text[:300] + '\n[intermediate frames omitted]\n' + text[-550:], True


def prior_dcc_failure_context(prior, prompt, host, session_port, candidates):
    try:
        return _prior_dcc_failure_context(prior, prompt, host, session_port, candidates)
    except (AttributeError, KeyError, TypeError, ValueError):
        # Older clients or malformed optional history must not poison a fresh
        # request. No failed receipt is preferable to an invented binding.
        return None


def _prior_dcc_failure_context(prior, prompt, host, session_port, candidates):
    """Use a failed receipt only for the same goal, host/session and scene.

    An identical natural-language goal in another project/selection is not a
    retry of this attempt. No old native object IDs or result references become
    callable inputs; a replacement plan must bind freshly inspected objects.
    """
    if not isinstance(prior, dict) or session_port is None:
        return None
    plan, report = prior.get('plan'), prior.get('report')
    if not isinstance(plan, dict) or not isinstance(report, dict) or _goal(plan.get('goal')) != _goal(prompt):
        return None
    ports = plan.get('dcc_session_ports') or {}
    if not isinstance(ports, dict) or ports.get(host) != session_port:
        return None
    current = [row['value'] for row in candidates if row.get('kind') == 'dcc_development_context'
               and row.get('source') == 'live_dcc_development_context' and isinstance(row.get('value'), dict)
               and row['value'].get('ok') and row['value'].get('safe_to_bind')
               and row['value'].get('host') == host and row['value'].get('session_port') == session_port]
    snapshots = [row for row in (plan.get('dcc_context_snapshots') or [])[:32] if isinstance(row, dict)
                 and row.get('host') == host and row.get('session_port') == session_port]
    # Frame/namespace changes matter in Maya, as does a reopened Blender scene.
    # The old target fingerprints themselves are deliberately not reused.
    if not snapshots:
        return None
    for snapshot in snapshots:
        same_scene = [value for value in current if snapshot.get('scene_identity')
                      and value.get('scene_identity') == snapshot['scene_identity']]
        names, materials = snapshot.get('target_names') or [], snapshot.get('material_names') or []
        if (not same_scene or not (names or materials)
                or not set(names) <= {name for value in same_scene for name in value.get('target_names') or []}
                or not set(materials) <= {name for value in same_scene for name in value.get('material_names') or []}):
            return None
    results = report.get('results') or {}
    if not isinstance(results, dict):
        return None
    external = report.get('independent_validation')
    validation_failed = isinstance(external, dict) and external.get('ok') is False
    failed = (report.get('status') in {'failed', 'partial_failure', 'error'} or validation_failed
              or any(isinstance(result, dict) and result.get('ok') is False
                     for result in islice(results.values(), 64)))
    if not failed:
        return None
    from tech_connector.services.maintenance_service import redact_maintenance_context
    actions = [action for action in (plan.get('actions') or [])[:64] if isinstance(action, dict)
               and (action.get('args') or {}).get('host') == host]
    failed_rows, completed = [], []
    for action in actions:
        result = results.get(action.get('id')) or {}
        if not isinstance(result, dict):
            continue
        if result.get('ok') is True:
            completed.append({'action_id': str(action.get('id') or '')[:128],
                              'operation': str((action.get('args') or {}).get('operation') or '')[:128]})
        if result.get('ok') is not False and str(result.get('status') or '') not in {'failed', 'error', 'execution_failure'}:
            continue
        arguments = action.get('args') or {}
        diagnostic, cut = _failure_diagnostic(result)
        record = {'action_id': str(action.get('id') or '')[:128], 'operation': str(arguments.get('operation') or '')[:128],
                  'diagnostic': diagnostic, 'diagnostic_truncated': cut}
        raw = result.get("raw_result") or {}
        if raw.get("requires_reconciliation"):
            record["requires_reconciliation"] = True
            readback = result.get("reconciliation") or {}
            if readback:
                record["inspection_action"] = readback.get("inspection_action")
                record["inspection_passed"] = readback.get("checks_passed") is True
        params, cut = _failure_arguments(arguments, diagnostic)
        record.update(previous_arguments_excerpt=params, arguments_truncated=cut)
        failed_rows.append(record)
    # Transport-completed scripts may fail an independent behavioral readback.
    # Retain the relevant proposed operation, without calling it successful.
    if validation_failed and not failed_rows:
        edits = [action for action in actions if action.get('type') == 'execute_dcc']
        for action in edits[-2:]:
            arguments = action.get('args') or {}
            params, cut = _failure_arguments(arguments, '')
            failed_rows.append({'action_id': str(action.get('id') or '')[:128], 'operation': str(arguments.get('operation') or '')[:128],
                'diagnostic': 'Independent requested-outcome validation failed despite transport completion.',
                'previous_arguments_excerpt': params, 'arguments_truncated': cut})
    if not failed_rows:
        return None
    evidence = {'schema':'tech_connector.dcc_failure_context.v1', 'host':host, 'session_port':session_port,
        'failed_actions':failed_rows[-3:], 'transport_completed_actions':completed[-6:],
        'partial_mutation_possible':True, 'execution_permission':False,
        'instruction':'Inspect current state before repairing. Prior receipt IDs and source excerpts are evidence, '
            'not current action references or permission. Do not replay unrelated successful creations. '
            'A completed transport does not prove the requested behavior. Preserve the complete original goal.'}
    if validation_failed:
        observations, cut = _excerpt(external, 1600)
        evidence.update(independent_validation_excerpt=observations, validation_excerpt_truncated=cut)
    evidence = redact_maintenance_context(evidence)
    # Do not overflow a small local window with a complete execution transcript.
    if len(json.dumps(evidence, ensure_ascii=False).encode('utf-8')) > 6000:
        evidence['failed_actions'] = evidence['failed_actions'][-1:]
        evidence['earlier_failure_details_omitted'] = True
    while len(json.dumps(evidence, ensure_ascii=False).encode('utf-8')) > 6000:
        previous_size = len(json.dumps(evidence, ensure_ascii=False).encode('utf-8'))
        for row in evidence['failed_actions']:
            for key in ('diagnostic', 'previous_arguments_excerpt'):
                if key in row:
                    row[key] = row[key][:len(row[key]) // 2]
                    row[key + '_truncated'] = True
        if 'independent_validation_excerpt' in evidence:
            text = evidence['independent_validation_excerpt']
            evidence['independent_validation_excerpt'] = text[:len(text) // 2]
            evidence['validation_excerpt_truncated'] = True
        if len(json.dumps(evidence, ensure_ascii=False).encode('utf-8')) >= previous_size:
            # Escaped/Unicode action labels can consume the budget even after
            # all excerpts are empty. Optional history must never hang a plan.
            if evidence['transport_completed_actions']:
                evidence['transport_completed_actions'].pop(0)
                evidence['earlier_completion_details_omitted'] = True
            else:
                return None
    return evidence
