"""Compact work updates built from observed workflow events, never model reasoning."""
from __future__ import annotations
import re,json
from pathlib import PureWindowsPath, PurePosixPath

_NOISE=('inference telemetry:', 'receiving model/tool output', 'waiting for model response', 'subprocess pipe active')

def compact_observed_message(message: str) -> str:
    """Keep concrete check failures while hiding serialized validation plumbing."""
    raw=str(message or '').strip()
    if raw.startswith('Disposable proof rejected:') and '{' in raw:
        try:payload,_=json.JSONDecoder().raw_decode(raw[raw.index('{'):])
        except (ValueError,TypeError):payload={}
        failures=payload.get('errors') if isinstance(payload,dict) else None
        if isinstance(failures,list):
            rows=[]
            for item in failures[:2]:
                if not isinstance(item,dict):continue
                label=str(item.get('test') or 'check').split(' (',1)[0]
                reason=re.sub(r'\s+',' ',str(item.get('message') or '')).strip()
                if reason:rows.append(label+': '+reason[:250])
            if rows:
                return ('Test preparation failed: '+'; '.join(rows)+
                    ('. Candidate code has not run for this check yet.' if 'before production' in raw else ''))
    return re.sub(r'\s+',' ',raw)[:1000]

def record_work_observation(state: dict, message: str, now: float) -> None:
    """Retain a bounded history of actual findings and work milestones."""
    text=compact_observed_message(message)
    if not text or any(text.casefold().startswith(prefix) for prefix in _NOISE):return
    if text.startswith('TASK_EVENT:'):return
    text=text[:1000]
    lower=text.casefold()
    fact=bool(re.search(r"\b(?:retained|rejected|failed|resolved|verified|passed|blocked|skipped|excluded|found|discovered|inspected|located|identified|answered|compiled|saved|exported|imported|baked|succeeded)\b",lower))
    fact=fact or lower.startswith(('accepted isolated','accepted behavior','validation complete'))
    rows=state.setdefault('work_observations',[])
    if rows and rows[-1]['detail']==text:return
    rows.append({'detail':text,'at':float(now),'fact':fact})
    while len(rows)>6:
        remove=next((i for i,row in enumerate(rows[:-1]) if not row.get('fact')),0)
        rows.pop(remove)

def evidence_signature(state: dict) -> str:
    """Identify the newest observed finding, preserving numeric check counts."""
    facts=[row['detail'] for row in state.get('work_observations',[]) if row.get('fact')]
    return '\n'.join(facts[-2:])

def render_work_context(state: dict, now: float, *, current: str='', model: str='', provider: str='', target: str='', details: bool=False) -> str:
    """Render current work, exact recent evidence and elapsed time without guesses."""
    lines=['Working on: '+compact_observed_message(current or state.get('last_message') or 'Preparing the request').rstrip('.')]
    facts=[row['detail'] for row in state.get('work_observations',[]) if row.get('fact')]
    for fact in facts[-2:]:lines.append('Observed: '+fact)
    raw=str(state.get('last_raw_message') or '')
    if raw.lower().startswith('next:'):lines.append(raw)
    if target:
        normalized=str(target).replace('\\','/')
        if (PureWindowsPath(target).is_absolute() or PurePosixPath(target).is_absolute()) and not any(x in normalized for x in '<>\n\r'):
            label=normalized.rsplit('/',1)[-1].replace('[','\\[').replace(']','\\]')
            lines.append('Target: ['+label+'](<'+normalized+'>)')
    if details and (model or provider):lines.append('Model: '+(model or 'selected model')+(' via '+provider if provider else ''))
    started=state.get('started_at')
    elapsed=max(0,int(now-float(started))) if started is not None else 0
    lines.append('Elapsed: '+str(elapsed)+'s')
    return '\n'.join(lines)
