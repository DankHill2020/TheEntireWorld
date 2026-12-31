"""Locate Maya windows and Qt classes in indexed project files."""

from __future__ import annotations

import re
from pathlib import Path
from tech_connector.services.file_index_service import FileIndexService

from .project_search_scope import (
    _active_project_roots,
    detect_search_scope,
)


def _maya_qt_ui_evidence_rows(
    active_path: str | None = None,
    project_roots: list[str] | tuple[str, ...] | None = None,
) -> list[dict]:
    """Return first-party Qt classes and launchers relevant to Maya UI planning."""
    from tech_connector.knowledge.search import search_index_classes, search_index_symbols

    resolved_project_roots = list(project_roots or _active_project_roots(active_path))
    classes: list[dict] = []
    seen: set[tuple[str, str, int]] = set()
    raw_classes: list[dict] = []
    for base_term in ("QtWidgets.QDialog", "QtWidgets.QWidget", "QtWidgets.QMainWindow"):
        raw_classes.extend(
            search_index_classes(
                terms=[base_term],
                limit=120,
                active_path=active_path,
                scope=detect_search_scope("Maya project UI classes"),
                project_roots=resolved_project_roots,
            )
        )
    raw_classes.extend(
        FileIndexService(db_path=Path()).find_python_declaration_candidates(
            ["QtWidgets", "QDialog", "QWidget", "QMainWindow"],
            resolved_project_roots,
            kinds=("class",),
            path_hints=("maya", "custom_qt", "qt", "ui"),
            limit=160,
        )
    )
    for row in raw_classes:
        path = str(row.get("path") or "")
        normalized_path = path.replace("\\", "/").lower()
        if "/maya_tools/" not in normalized_path and "/custom_qt/" not in normalized_path:
            continue
        source = str(row.get("source") or "")
        # The Qt base often follows several mixins on separate lines.
        # Stop at the end of the declaration so a widget in the body cannot match.
        signature = str(row.get("signature") or "")
        base_match = re.match(r"class\s+\w+\s*\(([^)]*)\)", source.lstrip())
        if not base_match:
            base_match = re.match(r"(?:class\s+)?\w+\s*\(([^)]*)\)", signature.lstrip())
        base_class = " ".join(base_match.group(1).split()).rstrip(",") if base_match else ""
        if not re.search(r"\b(?:QtWidgets\.)?Q(?:Dialog|Widget|MainWindow)\b", base_class):
            continue
        key = (
            path.lower(),
            str(row.get("qualname") or row.get("name") or "").lower(),
            int(row.get("start_line") or 0),
        )
        if key in seen:
            continue
        seen.add(key)
        item = dict(row)
        item["base_class"] = base_class
        item["maya_hosted"] = "/maya_tools/" in normalized_path
        parent_evidence = ""
        if "wrapInstance(" in source:
            parent_evidence = "wrapInstance(..., QtWidgets.QMainWindow)"
        elif re.search(r"get_(?:maya_)?main_window", source, re.I):
            parent_evidence = "Maya main-window parent helper"
        item["parent_evidence"] = parent_evidence
        item["api_evidence"] = [
            api_name
            for api_name in (
                "getExistingDirectory",
                "getOpenFileName",
                "getOpenFileNames",
                "getSaveFileName",
            )
            if api_name in source
        ]
        item["planning_score"] = (
            (100 if item["maya_hosted"] else 50)
            + (40 if parent_evidence else 0)
        )
        classes.append(item)

    launch_rows = search_index_symbols(
        ["launch", "show"],
        limit=300,
        active_path=active_path,
        class_bias=False,
        scope=detect_search_scope("Maya project UI classes"),
        project_roots=resolved_project_roots,
    )
    launch_rows.extend(
        FileIndexService(db_path=Path()).find_python_declaration_candidates(
            ["launch", "show"],
            resolved_project_roots,
            kinds=("function",),
            path_hints=("maya", "custom_qt", "qt", "ui"),
            limit=160,
        )
    )
    for item in classes:
        class_name = str(item.get("name") or "")
        class_path = str(item.get("path") or "").lower()
        launchers = []
        for row in launch_rows:
            if str(row.get("kind") or "") != "function":
                continue
            if str(row.get("path") or "").lower() != class_path:
                continue
            source = str(row.get("source") or "")
            if class_name in source and ".show(" in source:
                launchers.append(
                    {
                        "name": row.get("qualname") or row.get("name"),
                        "line": row.get("start_line"),
                    }
                )
        item["launchers"] = launchers

    return sorted(
        classes,
        key=lambda item: (
            -int(item.get("planning_score") or 0),
            str(item.get("path") or "").lower(),
            int(item.get("start_line") or 0),
        ),
    )


def _format_maya_qt_ui_evidence(rows: list[dict]) -> str:
    if not rows:
        return "No indexed first-party Maya Qt UI classes were found."
    lines = [
        "Existing Maya Qt UI evidence:",
        "",
        "Maya-hosted windows:",
    ]
    hosted = [row for row in rows if row.get("maya_hosted")]
    reusable = [row for row in rows if not row.get("maya_hosted")]
    for row in hosted[:10]:
        detail = f"base `{row.get('base_class')}`"
        if row.get("parent_evidence"):
            detail += f"; parent pattern `{row.get('parent_evidence')}`"
        launchers = row.get("launchers") or []
        if launchers:
            detail += "; launcher " + ", ".join(
                f"`{launcher.get('name')}` line `{launcher.get('line')}`"
                for launcher in launchers
            )
        lines.append(
            f"- `{row.get('qualname') or row.get('name')}` in `{row.get('path')}` "
            f"line `{row.get('start_line')}` - {detail}"
        )
    if reusable:
        lines.extend(["", "Reusable Qt components:"])
        for row in reusable[:10]:
            detail = f"base `{row.get('base_class')}`"
            if row.get("api_evidence"):
                detail += "; API `" + "`, `".join(row["api_evidence"]) + "`"
            lines.append(
                f"- `{row.get('qualname') or row.get('name')}` in `{row.get('path')}` "
                f"line `{row.get('start_line')}` - {detail}"
            )
    lines.extend(
        [
            "",
            "Planning constraint: decide whether to reuse these classes or use their "
            "Maya parenting, lifecycle, and launch conventions before proposing a new UI class.",
            "Source: local project knowledge index.",
        ]
    )
    return "\n".join(lines)


def _answer_maya_qt_ui_class_question(
    question: str,
    *,
    active_path: str | None = None,
    project_roots: list[str] | tuple[str, ...] | None = None,
) -> str | None:
    lower = (question or "").lower()
    if "maya" not in lower and "maya" not in str(active_path or "").lower():
        return None
    if not re.search(r"\b(qt|pyside|ui|widget|dialog|window)\b", lower):
        return None
    if not re.search(r"\b(class|classes|existing|reuse|pattern|open|launch|tool|tools)\b", lower):
        return None
    if "browse" in lower and re.search(r"\b(directory|folder|path)\b", lower):
        for root_text in project_roots or ():
            source_path = Path(root_text) / "custom_qt" / "custom_widgets.py"
            try:
                source = source_path.read_text(encoding="utf-8-sig")
            except OSError:
                continue
            match = re.search(r"(?m)^class\s+BrowseDirectory\b", source)
            if not match:
                continue
            line = source.count("\n", 0, match.start()) + 1
            next_class = re.search(r"(?m)^class\s+", source[match.end():])
            end = match.end() + next_class.start() if next_class else len(source)
            class_source = source[match.start():end]
            api_evidence = [
                name
                for name in ("QFileDialog", "getExistingDirectory")
                if name in class_source
            ]
            lines = [
                "Yes. Best match: `BrowseDirectory`",
                f"File: `{source_path.resolve()}`",
                f"Line: `{line}`",
            ]
            if api_evidence:
                lines.append(
                    "Supporting API evidence: "
                    + ", ".join(f"`{name}`" for name in api_evidence)
                )
            lines.extend([
                "",
                "Source: verified first-party project source.",
            ])
            return "\n".join(lines)
    return _format_maya_qt_ui_evidence(
        _maya_qt_ui_evidence_rows(active_path, project_roots)
    )
