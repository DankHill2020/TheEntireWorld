"""Python syntax highlighting for the code editor."""

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat


class SimpleCodeHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)

        self.keyword_format = QTextCharFormat()
        self.keyword_format.setForeground(QColor("#7aa2f7"))
        self.keyword_format.setFontWeight(QFont.Bold)

        self.string_format = QTextCharFormat()
        self.string_format.setForeground(QColor("#9ece6a"))

        self.comment_format = QTextCharFormat()
        self.comment_format.setForeground(QColor("#565f89"))

        self.number_format = QTextCharFormat()
        self.number_format.setForeground(QColor("#ff9e64"))

        self.function_format = QTextCharFormat()
        self.function_format.setForeground(QColor("#bb9af7"))
        self.function_format.setFontWeight(QFont.Bold)

        self.class_format = QTextCharFormat()
        self.class_format.setForeground(QColor("#2ac3de"))
        self.class_format.setFontWeight(QFont.Bold)

        self.keywords = {
            "False", "None", "True", "and", "as", "assert", "async", "await",
            "break", "class", "continue", "def", "del", "elif", "else", "except",
            "finally", "for", "from", "global", "if", "import", "in", "is",
            "lambda", "nonlocal", "not", "or", "pass", "raise", "return",
            "try", "while", "with", "yield", "self",
        }
        keyword_alternatives = "|".join(
            re.escape(word) for word in sorted(self.keywords)
        )
        self._string_patterns = (
            re.compile(r'"[^"\\]*(\\.[^"\\]*)*"'),
            re.compile(r"'[^'\\]*(\\.[^'\\]*)*'"),
        )
        self._number_pattern = re.compile(r"\b\d+(?:\.\d+)?\b")
        self._keyword_pattern = re.compile(
            rf"\b(?:{keyword_alternatives})\b"
        )
        self._function_pattern = re.compile(
            r"\bdef\s+([A-Za-z_][A-Za-z0-9_]*)"
        )
        self._class_pattern = re.compile(
            r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)"
        )

    def highlightBlock(self, text):
        comment_index = text.find("#")
        if comment_index >= 0:
            self.setFormat(comment_index, len(text) - comment_index, self.comment_format)

        for pattern in self._string_patterns:
            for m in pattern.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), self.string_format)

        for m in self._number_pattern.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self.number_format)

        for m in self._keyword_pattern.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self.keyword_format)

        for m in self._function_pattern.finditer(text):
            self.setFormat(m.start(1), len(m.group(1)), self.function_format)
        for m in self._class_pattern.finditer(text):
            self.setFormat(m.start(1), len(m.group(1)), self.class_format)
