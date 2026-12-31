"""Qt controls for browsing Unreal Blueprint nodes."""

from __future__ import annotations

try:
    from PySide6 import QtWidgets
except ImportError:
    from PySide2 import QtWidgets


class BlueprintNodeSearchDockWidget(QtWidgets.QTableWidget):
    """Custom table widget providing structured item handling and column headers."""

    def __init__(self, rows: int = 0, columns: int = 0, parent=None):
        super().__init__(rows, columns, parent)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.horizontalHeader().setStretchLastSection(True)

    def populate(self, headers: list[str], row_data: list[list[str]]) -> None:
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setRowCount(len(row_data))
        for row_index, row in enumerate(row_data):
            for column_index, value in enumerate(row):
                self.setItem(row_index, column_index, QtWidgets.QTableWidgetItem(str(value)))
