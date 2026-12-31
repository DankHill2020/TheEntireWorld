"""Factual project-edit result summaries, with explicit preview and validation state."""
from __future__ import annotations
from pathlib import PureWindowsPath,PurePosixPath


def render_project_edit_result_context(workflow, readiness: dict, *, elapsed_seconds: float | None=None) -> str:
    """Describe actual workflow evidence; this entry point always prepares a preview."""
    metadata = readiness.get('metadata') or {}
    evidence_errors = metadata.get('evidence_errors') or []
    ready=bool(readiness.get('ready') is True and workflow.ok is True and not workflow.errors and not evidence_errors)
    lines=['## Validated preview' if ready else '## Validation incomplete',
           '', 'Preview only: project files have not been saved.',
           'Ready for diff review.' if ready else 'Completion has not been verified. Review the findings below.']
    lines.extend('- ' + str(error) for error in evidence_errors if error not in workflow.errors)
    preview=getattr(workflow,'preview',None)
    changes=list(getattr(preview,'changes',[]) or [])
    if changes:
        lines.extend(['','Preview files:'])
        for item in changes[:8]:
            target=str(item.get('path') or '').replace('\\','/')
            if not target:continue
            label=target.rsplit('/',1)[-1].replace('[','\\[').replace(']','\\]')
            absolute=PureWindowsPath(target).is_absolute() or PurePosixPath(target).is_absolute()
            lines.append('- '+('['+label+'](<'+target+'>)' if absolute and not any(x in target for x in '<>\n\r') else label))
        if len(changes)>8:lines.append('- '+str(len(changes)-8)+' additional files in the diff.')
    checks = [row for row in (getattr(preview, 'validation', []) or [])
              if isinstance(row, dict) and type(row.get('ok')) is bool and 'test_run' not in row
              and row.get('check') not in {'behavior_tests', 'disposable_unittest', 'applied_unittest'}
              and 'timing' not in str(row.get('command') or row.get('check') or '').lower()]
    if checks:lines.extend(['','Recorded workflow checks: '+str(sum(row['ok'] for row in checks))+'/'+str(len(checks))+' passed.'])
    count = (metadata.get('test_counts') or {}).get('disposable')
    if ready and type(count) is int and count > 0:
        lines.append(f"{count} unique {'test' if count == 1 else 'tests'} passed in the temporary workspace.")
    else:
        lines.append("No verified passing test run for this preview.")
    calls=[row for row in (getattr(workflow,'timings',[]) or []) if not row.get('model_call_skipped') and (row.get('prompt_chars') or row.get('inference') or row.get('stage')=='codex_single_turn_preview')]
    models=list(dict.fromkeys(str(row.get('model') or '') for row in calls if row.get('model')))
    request_issues=list(dict.fromkeys(str(row.get('call_error') or row.get('error') or '').strip() for row in calls if row.get('call_error') or row.get('error')))
    for issue in request_issues[-2:]:lines.append('Model request issue: '+issue[:350])
    if models:lines.append('Models used: '+', '.join(models)+'.')
    if elapsed_seconds is not None:lines.append('Workflow elapsed: '+format(max(0,float(elapsed_seconds)),'.1f')+'s.')
    lines.extend(['','Next: '+('Review the diff before applying the preview.' if ready else 'Repair the reported findings and rerun validation before applying changes.')])
    return '\n'.join(lines)
