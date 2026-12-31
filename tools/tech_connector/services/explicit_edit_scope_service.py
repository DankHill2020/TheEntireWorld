"""Separate explicit writable targets from mentioned protected files."""
from __future__ import annotations
import re
from pathlib import PurePosixPath
from typing import Any


_PROTECT = r"(?:do\s+not|don't|never)\s+(?:change|modify|edit|touch|alter)"
_KEEP = r"(?:leave|preserve|keep|retain)"
_ALL = r"(?:the\s+)?(?:all\s+)?(?:existing|original)\s+(?:functions|methods|callables|classes|definitions|declarations)"
_SAME = r"(?:unchanged|intact|untouched|as[- ]is)"
_ALL_GUARD = rf"(?:{_PROTECT}\s+{_ALL}|{_KEEP}\s+{_ALL}\s+{_SAME})"


def declaration_scope_only(text: str) -> bool:
    return bool(re.fullmatch(_ALL_GUARD, text.strip().rstrip(".!?"), re.I))


def protected_declarations(prompt, names):
    """Distinguish named read-only context from requested edit owners."""
    if re.search(rf"\b{_ALL_GUARD}(?=\s*(?:$|[.,;!?]|\band\b))", prompt, re.I):
        return set(names)
    protected = set()
    for name in names:
        if not name:
            continue
        ref = rf"(?:the\s+)?(?:(?:class|function|method)\s+)?[\x60'\"]?{re.escape(name)}(?:\(\))?[\x60'\"]?"
        if re.search(rf"\b(?:{_PROTECT}\s+{ref}|{_KEEP}\s+{ref}\s+{_SAME})(?=\s*(?:$|[.,;!?]|\band\b))", prompt, re.I):
            protected.add(name)
    return protected


def narrow_explicit_edit_manifest(prompt: str, manifest: list[dict[str,Any]]) -> list[dict[str,Any]]:
    """Honor exact edit-only and protected-file directives, without guessing behavior."""
    path_pattern=r"[\w./\\-]+\.py"
    file_list=path_pattern+r"(?:\s*(?:,\s*(?:and\s+)?|and\s+|or\s+|&\s*)"+path_pattern+r")*"
    excluded=[]
    for match in re.finditer(r"\b(?:do\s+not|never)\s+(?:change|modify|edit|touch)\s+("+file_list+r")(?=\s*(?:[.!?;](?:\s|$)|$))",prompt,re.IGNORECASE):
        excluded.extend(re.findall(path_pattern,match.group(1)))
    from tech_connector.services.project_edit.validation.requirements import _requested_identifier_contracts
    removed, _ = _requested_identifier_contracts(prompt)
    records=[]
    for record in manifest:
        copied=dict(record)
        if 'public_symbols' in record: copied['public_symbols']=[symbol for symbol in record.get('public_symbols') or []
            if (str(symbol.get('qualified_name') or symbol.get('name') or symbol.get('owner') or '') if isinstance(symbol,dict) else str(symbol).split('(',1)[0]).rsplit('.',1)[-1] not in removed]
        symbols = copied.get("public_symbols") or []
        protected = protected_declarations(prompt, [
            s["name"] for s in symbols if isinstance(s, dict) and s.get("existing_declaration") and s.get("name")
        ])
        if protected:
            copied["public_symbols"] = [
                s for s in symbols if not isinstance(s, dict) or s.get("name") not in protected
            ]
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
    from tech_connector.services.project_edit.validation.requirements import _requested_identifier_contracts
    removed,_=_requested_identifier_contracts(prompt)
    def leaf(symbol):
        text=str(symbol.get('qualified_name') or symbol.get('name') or symbol.get('owner') or '') if isinstance(symbol,dict) else str(symbol)
        return text.split('(',1)[0].strip().split()[-1].rsplit('.',1)[-1] if text.strip() else ''
    for record in manifest:
        if 'public_symbols' in record:
            record['public_symbols']=[symbol for symbol in record['public_symbols'] if not (leaf(symbol).startswith('_') and leaf(symbol) in removed)]
    return manifest
