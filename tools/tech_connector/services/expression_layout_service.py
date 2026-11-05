"""Reflow generated Python expressions using whitespace only."""
from __future__ import annotations

import io
import tokenize


def reflow_expression_lines(source: str, limit: int = 100) -> str:
    """Wrap long expression lines without changing tokens or data literals.

    The caller must also compare the full parsed tree before accepting output.
    Unsupported statements, comments and multiline tokens are left unchanged.
    """
    output: list[str] = []
    for line in source.splitlines():
        if len(line) <= limit or '\\' in line:
            output.append(line)
            continue
        indentation = line[:len(line) - len(line.lstrip())]
        text = line.strip()
        if text.startswith('return '):
            text = 'return (' + text[7:] + ')'
        elif text.startswith(('if ', 'elif ')) and text.endswith(':'):
            keyword, condition = text.split(' ', 1)
            text = keyword + ' (' + condition[:-1] + '):'
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
        except (tokenize.TokenError, IndentationError):
            output.append(line)
            continue
        if any(t.type == tokenize.COMMENT or t.start[0] != t.end[0] for t in tokens):
            output.append(line)
            continue
        depth = 0
        boundaries: list[int] = []
        for token in tokens:
            if token.type in (tokenize.NEWLINE, tokenize.NL, tokenize.ENDMARKER):
                continue
            if depth > 0 and token.start[1] > 0:
                boundaries.append(token.start[1])
            if token.type == tokenize.OP:
                if token.string in ('(', '[', '{'):
                    depth += 1
                elif token.string in (')', ']', '}'):
                    depth -= 1
        pieces: list[str] = []
        remaining = text
        offset = 0
        prefix = indentation
        while len(prefix + remaining) > limit:
            choices = [b for b in boundaries if offset < b <= offset + limit - len(prefix)]
            if not choices:
                break
            end = max(choices)
            pieces.append(prefix + text[offset:end].rstrip())
            offset = end
            remaining = text[offset:]
            prefix = indentation + '    '
        pieces.append(prefix + remaining)
        output.extend(pieces if max(map(len, pieces)) <= limit else [line])
    return '\n'.join(output) + ('\n' if source.endswith('\n') else '')
