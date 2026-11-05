"""Exact model-authored snippet edits within a provided source boundary."""
from __future__ import annotations
import ast,json,re


def apply_literal_source_edits(source: str, response: str) -> tuple[str,list[str]]:
    """Apply unique source replacements atomically, never synthesizing code.

    :param source: The exact authorized source boundary.
    :param response: Model JSON with literal old/new snippets.
    :return: Updated source or the original source and explicit edit errors.
    """
    try:payload=json.loads(response)
    except (ValueError,TypeError):return source,['Source repair must return JSON edits.']
    edits=payload.get('edits') if isinstance(payload,dict) and set(payload)=={'edits'} else None
    if not isinstance(edits,list) or not 1<=len(edits)<=8:return source,['Source repair requires 1–8 exact snippet edits.']
    updated=source
    for edit in edits:
        if not isinstance(edit,dict) or set(edit)!={'old','new'} or not all(isinstance(edit[key],str) for key in ('old','new')):
            return source,['Each source edit must have exactly old and new strings.']
        if not edit['old'] or updated.count(edit['old'])!=1:
            # Permit only a unique, AST-identical single compound header.
            # Parentheses/spacing may vary; behavior and ambiguity may not.
            old=edit['old'].strip()
            matches=[]
            if '\n' not in old and old.endswith(':'):
                try:
                    wanted=ast.dump(ast.parse(old+'\n    pass').body[0],include_attributes=False)
                    for line in updated.splitlines():
                        candidate=line.strip()
                        try:
                            if ast.dump(ast.parse(candidate+'\n    pass').body[0],include_attributes=False)==wanted:matches.append(candidate)
                        except SyntaxError:continue
                except SyntaxError:pass
            if len(matches)!=1 or updated.count(matches[0])!=1:
                return source,['Edit old text must match exactly once; provide a larger unique anchor.']
            edit={**edit,'old':matches[0]}

        updated=updated.replace(edit['old'],edit['new'],1)
    if updated==source:return source,['Source repair must make a real change.']
    return updated,[]
