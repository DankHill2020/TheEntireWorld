"""Separate explicit writable targets from mentioned protected files."""
from __future__ import annotations
import re
from pathlib import PurePosixPath
from typing import Any


def narrow_explicit_edit_manifest(prompt: str, manifest: list[dict[str,Any]]) -> list[dict[str,Any]]:
    """Honor exact edit-only and protected-file directives, without guessing behavior."""
    path_pattern=r"[\w./\\-]+\.py"
    file_list=path_pattern+r"(?:\s*(?:,\s*(?:and\s+)?|and\s+|or\s+|&\s*)"+path_pattern+r")*"
    excluded=[]
    for match in re.finditer(r"\b(?:do\s+not|never)\s+(?:change|modify|edit|touch)\s+("+file_list+r")(?=\s*(?:[.!?;](?:\s|$)|$))",prompt,re.IGNORECASE):
        excluded.extend(re.findall(path_pattern,match.group(1)))
    from tech_connector.services.project_edit_agent_part_03 import _requested_identifier_contracts
    removed, _ = _requested_identifier_contracts(prompt)
    records=[]
    for record in manifest:
        copied=dict(record)
        if 'public_symbols' in record: copied['public_symbols']=[symbol for symbol in record.get('public_symbols') or []
            if (str(symbol.get('qualified_name') or symbol.get('name') or symbol.get('owner') or '') if isinstance(symbol,dict) else str(symbol).split('(',1)[0]).rsplit('.',1)[-1] not in removed]
        records.append(copied)

    for raw in excluded:
        target=raw.replace(chr(92),'/').casefold()
        matches=[item for item in records if str(item.get('path') or '').replace(chr(92),'/').casefold()==target or str(item.get('path') or '').replace(chr(92),'/').casefold().endswith('/'+target) or ('/' not in target and PurePosixPath(str(item.get('path') or '').replace(chr(92),'/')).name.casefold()==target)]
        if '/' in target or len(matches)==1:
            records=[item for item in records if item not in matches]
    matches=re.findall(r"\b(?:change|modify|edit)\s+only\s+[`\"']?("+path_pattern+r")[`\"']?(?=\s*(?:[.!?](?:\s|$)|$))",prompt,re.IGNORECASE)
    targets={path.replace(chr(92),'/').casefold() for path in matches}
    if len(targets)!=1:return records
    target=next(iter(targets))
    selected=[item for item in records if str(item.get('path') or '').replace(chr(92),'/').casefold()==target or str(item.get('path') or '').replace(chr(92),'/').casefold().endswith('/'+target) or ('/' not in target and PurePosixPath(str(item.get('path') or '').replace(chr(92),'/')).name.casefold()==target)]
    return selected if len(selected)==1 else records


def retire_requested_private_declarations(prompt,manifest):
    """Do not schedule regeneration of a private declaration explicitly removed."""
    from tech_connector.services.project_edit_agent_part_03 import _requested_identifier_contracts
    removed,_=_requested_identifier_contracts(prompt)
    def leaf(symbol):
        text=str(symbol.get('qualified_name') or symbol.get('name') or symbol.get('owner') or '') if isinstance(symbol,dict) else str(symbol)
        return text.split('(',1)[0].strip().split()[-1].rsplit('.',1)[-1] if text.strip() else ''
    for record in manifest:
        if 'public_symbols' in record:
            record['public_symbols']=[symbol for symbol in record['public_symbols'] if not (leaf(symbol).startswith('_') and leaf(symbol) in removed)]
    return manifest
