"""Precise bounded feedback for model-authored Python syntax errors."""
from __future__ import annotations

def syntax_repair_diagnostic(error: SyntaxError) -> str:
    """Report the location and offending source without changing its meaning.

    :param error: Parser diagnostic from the exact model response.
    :return: Bounded source excerpt and a location suitable for repair feedback.
    """
    line = (error.text or '').rstrip('\r\n')
    offset = max(0, (error.offset or 1) - 1)
    start = max(0, offset - 100)
    excerpt = line[start:start + 240]
    caret = ' ' * min(239, max(0, offset - start)) + '^'
    location = f"line {error.lineno or '?'}, column {error.offset or '?'}"
    detail = f"{error.msg} ({location})"
    if excerpt:
        detail += '\n' + excerpt + '\n' + caret
    if 'string' in error.msg.lower() or 'EOL' in error.msg:
        detail += ('\nCheck quote closure and Python backslash escaping in this literal. '
                   'Preserve the requested string value; do not remove validation or change data to make it parse.')
    return detail
