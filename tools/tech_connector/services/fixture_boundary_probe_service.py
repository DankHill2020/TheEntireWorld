"""Generic metamorphic type boundaries from explicit contracts and valid input seeds."""
from __future__ import annotations
import ast
from typing import Any


def augment_boolean_boundary_probes(rows: list[dict[str, Any]], spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Add isolated bool checks without producing domain code or numeric expectations.

    Only an unambiguous contract exception and otherwise valid model/reference input
    seeds are used. Ordinary reference preflight still validates every generated
    probe; original model probes are retained verbatim, including their failures.
    """
    targets=spec.get('bool_rejection_parameters') or []
    exceptions=spec.get('required_rejections') or []
    if not targets or len(exceptions)!=1:return rows
    fields={'arguments','raises','unchanged','fresh_from','same_as','observe_helper'}
    seeds=[row['arguments'] for row in rows if isinstance(row,dict) and set(row)==fields and row['raises']=='' and isinstance(row['arguments'],dict)]
    seeds.extend(spec.get('known_valid_arguments') or [])
    result=list(rows)
    for seed in seeds:
        if not isinstance(seed,dict) or set(seed)!=set(spec.get('parameters') or []):continue
        try:values={key:ast.literal_eval(seed[key]) for key in targets}
        except (KeyError,ValueError,TypeError,SyntaxError):continue
        if not all(type(value) is int and (not spec.get('nonnegative_bool_fixture') or value>=0) for value in values.values()):continue
        empty_ok=True
        for key in spec.get('empty_validation_parameters') or []:
            try:value=ast.literal_eval(seed[key])
            except (KeyError,ValueError,TypeError,SyntaxError):empty_ok=False;break
            if not isinstance(value,(dict,list,tuple,set)) or len(value):empty_ok=False;break
        if not empty_ok:continue
        for target in targets:
            probe={'arguments':{**seed,target:'True'},'raises':exceptions[0],
                   'unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}
            if probe not in result and len(result)<12:result.append(probe)
        break
    return result
