"""Variable-length rejection fixture groups without unsupported tuple-array rules."""
from __future__ import annotations
from copy import deepcopy
from typing import Any

def rejection_group_schema(probe: dict[str,Any], exceptions: list[str]) -> dict[str,Any]:
    """Require each requested exception while retaining variable-length fixture lists.

    :param probe: Existing safe argument/property schema, never expected outputs.
    :param exceptions: Exact exception names from the original bound clause.
    :return: Ordinary object and homogeneous-array JSON schema for local grammars.
    """
    width=max(1,12//(len(exceptions)+1));groups={}
    for kind in exceptions:
        item=deepcopy(probe);item['properties']['raises']={'type':'string','enum':[kind]}
        groups[kind]={'type':'array','items':item,'minItems':1,'maxItems':width}
    return {'type':'object','properties':{
        'required_rejections':{'type':'object','properties':groups,'required':exceptions,'additionalProperties':False},
        'additional_probes':{'type':'array','items':deepcopy(probe),'minItems':0,'maxItems':12-width*len(exceptions)}},
        'required':['required_rejections','additional_probes'],'additionalProperties':False}

def flatten_rejection_groups(value: Any, exceptions: list[str]) -> tuple[list[dict[str,Any]],list[str]]:
    """Retain every selected fixture while rejecting missing, mislabeled or extra groups.

    :param value: Model-generated grouped fixture data.
    :param exceptions: Exact required rejection names, independent of candidate code.
    :return: Existing flat probe format or explicit errors; no fixtures are invented.
    """
    if not isinstance(value,dict) or set(value)!={'required_rejections','additional_probes'}:
        return [],['Use required_rejections and additional_probes for this test.']
    groups=value['required_rejections'];extra=value['additional_probes']
    if not isinstance(groups,dict) or set(groups)!=set(exceptions) or not isinstance(extra,list):
        return [],['Include every exact required exception group and an additional_probes list.']
    rows=[]
    for kind in exceptions:
        selected=groups[kind]
        if not isinstance(selected,list) or not selected or any(not isinstance(row,dict) or row.get('raises')!=kind for row in selected):
            return [],['Every required rejection group needs nonempty probes with its exact raises value.']
        rows.extend(selected)
    rows.extend(extra)
    if len(rows)>12:return [],['Grouped fixtures exceed the existing 12-probe limit.']
    return rows,[]
