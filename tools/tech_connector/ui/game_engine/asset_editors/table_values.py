"""Read and format values shared by asset editor tables."""

from __future__ import annotations
from copy import deepcopy
import json
from typing import Any
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem


def _number_or_default(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _render_json(value: Any) -> str:
    import json
    if value is None:
        return ""
    if isinstance(value, (dict, list, bool, int, float)):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def _parse_cell_value(text: str) -> Any:
    value = str(text).strip()
    if not value: return None
    try: return json.loads(value)
    except Exception: return value


def _get_nested_value(values: dict[str, Any], path: str) -> Any:
    current: Any = values
    for part in str(path).split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _set_nested_value(values: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in str(path).split(".") if part]
    if not parts:
        return
    current = values
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = deepcopy(value)


def _append_table_row(table: QTableWidget, values) -> None:
    row = table.rowCount(); table.insertRow(row)
    for column, value in enumerate(values): table.setItem(row, column, QTableWidgetItem(str(value)))


def _parse_index_ranges(text: str, vertex_count: int) -> list[int]:
    result: set[int] = set()
    for token in (value.strip() for value in str(text).split(",")):
        if not token:
            continue
        if "-" in token:
            first, last = (int(value.strip()) for value in token.split("-", 1))
            result.update(range(min(first, last), max(first, last) + 1))
        else:
            result.add(int(token))
    if any(value < 0 or value >= int(vertex_count) for value in result):
        raise IndexError("A fixed vertex is outside the imported garment vertex range.")
    return sorted(result)


def _table_float(table: QTableWidget, row: int, column: int) -> float:
    item = table.item(row, column)
    try:
        return float(item.text()) if item is not None else 0.0
    except ValueError:
        return 0.0


def _table_text(table: QTableWidget, row: int, column: int) -> str:
    item = table.item(row, column)
    return item.text().strip() if item is not None else ""


def _cell_is_checked(table: QTableWidget, row: int, column: int) -> bool:
    return _table_text(table, row, column).casefold() in {"1", "true", "yes", "on"}


def _parse_vector(value: str, fallback: tuple[float, float, float]) -> list[float]:
    try:
        parts = [float(part.strip()) for part in value.replace(";", ",").split(",")]
    except ValueError:
        return list(fallback)
    return parts if len(parts) == 3 else list(fallback)


def _json_text(value: Any) -> str:
    if value is None: return ""
    if isinstance(value, str): return value
    return json.dumps(value, separators=(",", ":"))


def _is_int(value: Any) -> bool:
    try:
        int(str(value).strip())
        return True
    except (TypeError, ValueError):
        return False


def _safe_int(value: Any, default: int = 0) -> int:
    return int(str(value).strip()) if _is_int(value) else int(default)


def _is_float(value: Any) -> bool:
    try:
        float(str(value).strip())
        return True
    except (TypeError, ValueError):
        return False


def _safe_float(value: Any, default: float = 0.0) -> float:
    return float(str(value).strip()) if _is_float(value) else float(default)


def _value_type(value: Any) -> str:
    if isinstance(value, bool): return "bool"
    if isinstance(value, int): return "int"
    if isinstance(value, float): return "float"
    if isinstance(value, (list, tuple)) and len(value) in {2, 3, 4}: return f"vector{len(value)}"
    return "string"
