"""Identity-based asset reveal without blocking the editor on a project scan."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING
from PySide6.QtCore import QSignalBlocker, QTimer

if TYPE_CHECKING:
    from .asset_browser import AssetBrowserWidget


def reveal_asset(browser: AssetBrowserWidget, asset_id: str) -> bool:
    record = browser.database.asset(str(asset_id))
    if record is None:
        browser.statusMessage.emit("This asset is no longer registered.")
        return False
    try:
        folder = record.source_path.resolve().parent.relative_to(browser.project_root).as_posix()
        folder = "" if folder == "." else folder
    except ValueError:
        folder = ""
    browser._pending_reveal_asset_id = record.asset_id
    browser._reveal_refresh_attempts = 0
    with ExitStack() as signals:
        for widget in (browser.search_edit, browser.collection_combo, browser.favorites_button, browser.folder_tree):
            signals.enter_context(QSignalBlocker(widget))
        browser.search_edit.clear()
        browser._family_filter = ""
        browser.family_button.setText("All Types")
        browser._collection_filter = ""
        browser.collection_combo.setCurrentIndex(0)
        browser.favorites_button.setChecked(False)
        browser.set_folder_filter(folder)
        browser._select_folder_tree_path(folder)
    if not finish_reveal(browser):
        browser.statusMessage.emit("Locating asset in the background…")
    return True


def finish_reveal(browser: AssetBrowserWidget) -> bool:
    from .asset_browser import ASSET_ID_ROLE, ASSET_PATH_ROLE

    asset_id = getattr(browser, "_pending_reveal_asset_id", "")
    if not asset_id:
        return False
    record = browser.database.asset(asset_id)
    if record is None:
        browser._pending_reveal_asset_id = ""
        browser.statusMessage.emit("The asset was removed before it could be located.")
        return False
    row = next((browser.asset_tree.topLevelItem(i) for i in range(browser.asset_tree.topLevelItemCount())
                if browser.asset_tree.topLevelItem(i).data(0, ASSET_ID_ROLE) == asset_id), None)
    if row is None or row.isHidden() or Path(str(row.data(0, ASSET_PATH_ROLE))).resolve() != record.source_path.resolve():
        attempts = getattr(browser, "_reveal_refresh_attempts", 0)
        if attempts >= 2:
            browser._pending_reveal_asset_id = ""
            browser.statusMessage.emit("Asset could not be located after refreshing the browser.")
        elif browser._asset_refresh_task is None:
            browser._reveal_refresh_attempts = attempts + 1
            QTimer.singleShot(0, browser.refresh_async)
        return False
    grid = next((browser.asset_grid.item(i) for i in range(browser.asset_grid.count())
                 if browser.asset_grid.item(i).data(ASSET_ID_ROLE) == asset_id), None)
    browser._syncing_asset_selection = True
    try:
        browser.asset_tree.clearSelection()
        browser.asset_grid.clearSelection()
        browser.asset_tree.setCurrentItem(row)
        row.setSelected(True)
        browser.asset_tree.scrollToItem(row)
        if grid is not None:
            browser.asset_grid.setCurrentItem(grid)
            grid.setSelected(True)
            browser.asset_grid.scrollToItem(grid)
    finally:
        browser._syncing_asset_selection = False
    browser._pending_reveal_asset_id = ""
    browser._update_inspector()
    target = browser.asset_grid if browser.view_combo.currentData() == "thumbnails" else browser.asset_tree
    target.setFocus()
    browser.statusMessage.emit("Asset located in Content Browser.")
    return True
