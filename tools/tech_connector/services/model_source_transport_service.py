"""Recover one escaped code-layout layer without decoding string data."""
from __future__ import annotations
import ast


def normalize_model_source_layout(source: str) -> str:
    """Repair only invalid, physically single-line code with escaped layout.

    Existing Python strings are copied byte-for-byte. Valid Python, multiline
    source, ambiguous unterminated strings and still-invalid repairs are retained.
    The normal owner, import and behavior validators remain authoritative.
    """
    try:
        ast.parse(source)
        return source
    except (SyntaxError, ValueError):
        pass
    if '\n' in source or '\\n' not in source:
        return source
    output: list[str] = []
    quote: str | None = None
    comment = False
    index = 0
    while index < len(source):
        if quote is not None:
            if source.startswith(quote, index):
                output.append(quote); index += len(quote); quote = None
            elif source[index] == '\\' and index + 1 < len(source):
                output.append(source[index:index+2]); index += 2
            else:
                output.append(source[index]); index += 1
            continue
        if source.startswith('\\r\\n', index):
            output.append('\n'); index += 4; comment = False
        elif source.startswith('\\n', index):
            output.append('\n'); index += 2; comment = False
        elif not comment and source.startswith('\\t', index):
            output.append('\t'); index += 2
        elif not comment and source[index] in ('"', "'"):
            quote = source[index]*3 if source.startswith(source[index]*3,index) else source[index]
            output.append(quote); index += len(quote)
        else:
            if source[index] == '#': comment = True
            output.append(source[index]); index += 1
    if quote is not None:
        return source
    candidate = ''.join(output)
    try:
        ast.parse(candidate)
    except (SyntaxError, ValueError):
        return source
    return candidate
