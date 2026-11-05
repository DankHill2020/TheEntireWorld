"""Remove repeated workflow bookkeeping from an atomic owner's prompt."""
from __future__ import annotations
import copy,json

def compact_owner_behavior_feedback(error: str) -> str:
    """Compact a recognized contract envelope without changing its runtime requirements.

    :param error: Original source-validation feedback, retained verbatim if unknown.
    :return: Equivalent behavioral clauses with generated repetition removed.
    """
    prefix="APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER: "
    if not error.startswith(prefix):return error
    try:rows=json.loads(error[len(prefix):])
    except (ValueError,TypeError):return error
    if not isinstance(rows,list) or not all(isinstance(row,dict) for row in rows):return error
    compact=[]
    for original in rows:
        row=copy.deepcopy(original);operation=row.get('operation','')
        if row.get('requirement_text')==operation:row.pop('requirement_text')
        if row.get('source_behavior_id')==row.get('behavior_id'):row.pop('source_behavior_id',None)
        steps=[]
        for step in row.get('execution_steps',[]):
            if not isinstance(step,dict):steps.append(step);continue
            step=dict(step)
            for key in ('requires','produces','invalidates','assertions'):
                if step.get(key)==[]:step.pop(key)
            # Exact generated copies are already present in the enclosing fields.
            if step.get('assertions')==row.get('expected_observations'):step.pop('assertions',None)
            instruction=step.get('instruction','')
            prefixes={'setup':'Construct the caller-visible inputs needed to prove this exact approved operation without invoking it: ',
                'action':'Invoke the approved callable with inputs that exercise this exact operation and retain its result: ',
                'observation':'Observe and assert the exact approved postcondition immediately after the action: '}
            base=prefixes.get(step.get('phase'))
            if base and instruction==base+operation:step.pop('instruction')
            elif base and instruction.startswith(base+operation+' Apply these approved mechanics: '):
                step['instruction']=instruction[len(base+operation+' Apply these approved mechanics: '):]
            steps.append(step)
        row['execution_steps']=steps
        compact.append(row)
    return prefix+json.dumps(compact,ensure_ascii=True,separators=(',',':'))
