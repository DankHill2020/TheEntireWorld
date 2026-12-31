"""Offline parity of detached and docked structure rendering and streaming."""
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTreeWidget

from tech_connector.app.main_window_editor import MainWindowEditorMixin, ProjectFolderLoadWorker
from tech_connector.editor.editor_widget import CodeEditor


def test_structure_views_share_cache_without_stale_results(tmp_path):
    app = QApplication.instance() or QApplication([])
    editor = CodeEditor()
    editor.file_path = str(tmp_path / "nested.py")
    editor.setPlainText("class Snapshot:\n    async def inspect(self): pass")
    window = MainWindowEditorMixin()
    window.current_file_path = editor.file_path
    window.open_editors = {editor.file_path: editor}
    window.settings = {"editor_structure_sort": "natural"}
    window.editor_structure_tree = QTreeWidget()
    container = SimpleNamespace(currentWidget=lambda: editor)
    detached = QTreeWidget()
    window.refresh_editor_structure()
    cache = editor._tech_connector_structure_cache
    window.refresh_editor_structure_for_container(container, detached)
    assert editor._tech_connector_structure_cache is cache
    for tree in (window.editor_structure_tree, detached):
        parent = tree.topLevelItem(0)
        assert parent.font(0).bold() and parent.isExpanded()
        assert parent.toolTip(0) == "class Snapshot"
        child = parent.child(0)
        assert child.font(0).italic()
        assert child.data(0, Qt.UserRole) == {"line": 2, "kind": "async function", "name": "inspect"}

    editor.setPlainText("def updated(): pass")
    window.refresh_editor_structure()
    assert window.editor_structure_tree.topLevelItem(0).data(0, Qt.UserRole)["name"] == "updated"
    editor.setPlainText("# no symbols")
    window.refresh_editor_structure_for_container(container, detached)
    window.refresh_editor_structure()
    for tree in (window.editor_structure_tree, detached):
        assert tree.topLevelItemCount() == 1
        assert tree.topLevelItem(0).text(0) == "No Python structure"


def test_folder_batches_preserve_order_and_counts(tmp_path):
    app = QApplication.instance() or QApplication([])
    for name in ("c", "b", "A", "d", "y"):
        (tmp_path / name).mkdir()
        (tmp_path / (name + ".py")).touch()
    (tmp_path / "ignored.bin").touch()
    worker = ProjectFolderLoadWorker(str(tmp_path),batch_size=8)
    seen, completed = [], []
    worker.batch_ready.connect(lambda path, items, count: seen.append((items, count)))
    worker.completed.connect(lambda path, count: completed.append((path, count)))
    worker.run()
    assert completed == [(str(tmp_path), 10)]
    assert [(len(items), count) for items, count in seen] == [(8, 8), (2, 10)]
    for items, _ in seen:
        assert items == sorted(items,key=lambda item: (item[2] != "folder", item[0].casefold()))
    assert len({item[1] for items, _ in seen for item in items}) == 10
