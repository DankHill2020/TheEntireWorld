"""Browse, open and preview assets in the selected workspace."""

from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QTimer


class AssetWorkspaceMixin:
    """Browse, open and preview assets in the selected workspace."""

    def _build_assets_workspace_tab(self):
        from tech_connector.services.project_directory_service import resolve_project_directories
        from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget
        from tech_connector.ui.game_engine.asset_editor_routing import AssetEditorRouter

        directories = resolve_project_directories(getattr(self, "settings", {}) or {})
        browser = AssetBrowserWidget(
            directories.game_project,
            parent=self,
            defer_initial_refresh=True,
        )
        router = AssetEditorRouter()
        router.register("garden", "Garden", self._open_asset_in_garden)
        specialized_routes = {"garden", "ophanim", "texture", "media", "code_graph", "generic"}
        editor_ids = {
            descriptor.editor_id for descriptor in browser.registry.all()
            if descriptor.editor_id not in specialized_routes
        }
        for editor_id in sorted(editor_ids):
            router.register(editor_id, "Asset Editor", self._open_asset_in_dedicated_editor)
        router.register("ophanim", "Ophanim", self._open_asset_in_ophanim)
        router.register("texture", "Ophanim", self._open_asset_in_ophanim)
        router.register("media", "Ophanim", self._open_asset_in_ophanim)
        router.register("code_graph", "Editor", self._open_asset_in_code_editor)
        for editor_id in ("generic",):
            router.register(editor_id, "Assets", self._open_asset_in_assets_inspector)
        self.asset_editor_router = router
        browser.assetActivated.connect(self._open_asset_from_browser)
        browser.assetPlacementRequested.connect(self._place_asset_from_browser)
        browser.statusMessage.connect(self._show_asset_browser_status)
        self.asset_browser = browser
        return browser

    def _ensure_assets_workspace_loaded(self) -> bool:
        """Hydrate the Content Browser once, after its placeholder can paint."""

        if bool(getattr(self, "_assets_workspace_tab_loaded", False)):
            return True
        if bool(getattr(self, "_assets_workspace_tab_loading", False)):
            return False
        self._assets_workspace_tab_loading = True
        placeholder = getattr(self, "_assets_workspace_tab", None)
        try:
            browser = self._build_assets_workspace_tab()
            replaced = False
            for container in (
                getattr(self, "workspace_tabs", None),
                getattr(self, "workspace_anchor_tabs", None),
            ):
                if container is None:
                    continue
                for index in range(container.count()):
                    if container.widget(index) is placeholder or container.tabText(index) == "Assets":
                        was_current = container.currentIndex() == index
                        container.removeTab(index)
                        container.insertTab(index, browser, "Assets")
                        if was_current:
                            container.setCurrentIndex(index)
                        replaced = True
                        break
                if replaced:
                    break
            if not replaced:
                return False
            self._assets_workspace_tab = browser
            self._assets_workspace_tab_loaded = True
            if placeholder is not None and placeholder is not browser:
                placeholder.deleteLater()
            QTimer.singleShot(0, browser.refresh_async)
            return True
        finally:
            self._assets_workspace_tab_loading = False

    def _show_asset_browser_status(self, message: str) -> None:
        text = str(message or "")
        if not text:
            return
        status = getattr(self, "status_label", None)
        if status is not None and hasattr(status, "setText"):
            status.setText(text)
        append = getattr(self, "append", None)
        if callable(append):
            append(f"\n[Assets] {text}\n")

    def _open_asset_from_browser(self, path: str, type_id: str, _asset_id: str = "") -> None:
        source = str(path or "")
        kind = str(type_id or "")
        if not source:
            return
        browser = getattr(self, "asset_browser", None)
        descriptor = browser.registry.descriptor(kind) if browser is not None else None
        router = getattr(self, "asset_editor_router", None)
        if descriptor is None or router is None:
            self._show_asset_browser_status(f"No editor route is registered for {Path(source).name}.")
            return
        receipt = router.open(source, descriptor, _asset_id)
        self._show_asset_browser_status(receipt.message)

    def _place_asset_from_browser(self, path: str, type_id: str, asset_id: str = "") -> bool:
        self.open_garden_workspace_tab()
        viewer = self._garden_viewer_widget()
        place = getattr(viewer, "place_asset_from_browser", None)
        if not callable(place):
            self._show_asset_browser_status("Garden is not ready to place this asset yet.")
            return False
        placed = bool(place({
            "path": str(path or ""),
            "type_id": str(type_id or ""),
            "asset_id": str(asset_id or ""),
            "name": Path(str(path or "Asset")).name,
        }))
        if placed:
            self._show_asset_browser_status(f"Placed {Path(path).name} in the current Garden level.")
        return placed

    def _open_asset_in_garden(self, path: str, descriptor, asset_id: str) -> bool:
        self.open_garden_workspace_tab()
        viewer = self._garden_viewer_widget()
        if viewer is None:
            return False
        if descriptor.type_id == "tc.level":
            loaded, _message = viewer.load_federated_scene_file(path, interactive=True)
            return bool(loaded)
        if hasattr(viewer, "select_asset_for_authoring"):
            return bool(viewer.select_asset_for_authoring(path, descriptor.type_id, asset_id))
        return True

    def _open_asset_in_ophanim(self, path: str, descriptor, _asset_id: str) -> bool:
        self.open_ophanim_workspace_tab()
        editor = getattr(self, "_ophanim_workspace_tab", None)
        if editor is None:
            return False
        loader_name = "load_project_file" if descriptor.type_id == "tc.image_project" else "load_image"
        loader = getattr(editor, loader_name, None)
        return bool(loader(path)) if callable(loader) else False

    def _open_asset_in_code_editor(self, path: str, _descriptor, _asset_id: str) -> bool:
        if not hasattr(self, "open_file_at_line"):
            return False
        self.open_file_at_line(path, 1)
        return True

    def _open_asset_in_assets_inspector(self, _path: str, _descriptor, _asset_id: str) -> bool:
        self._ensure_visible_workspace_tab("Assets")
        return True

    def _build_asset_editor_workspace_tab(self):
        from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor

        browser = getattr(self, "asset_browser", None)
        if browser is None:
            self._ensure_assets_workspace_loaded()
            browser = getattr(self, "asset_browser", None)
        if browser is None:
            return None
        editor = DedicatedAssetEditor(
            browser.project_root, browser.database, browser.registry, parent=self
        )
        editor.previewRequested.connect(self._preview_asset_from_dedicated_editor)
        editor.locateRequested.connect(self._locate_asset_in_browser)
        editor.statusMessage.connect(self._show_asset_browser_status)
        self.dedicated_asset_editor = editor
        return editor

    def _open_asset_in_dedicated_editor(self, _path: str, _descriptor, asset_id: str) -> bool:
        self._show_workspace_tab(
            "Asset Editor", "_asset_editor_workspace_tab", self._build_asset_editor_workspace_tab
        )
        editor = getattr(self, "dedicated_asset_editor", None)
        return bool(editor and editor.open_asset(asset_id))

    def _preview_asset_from_dedicated_editor(self, path: str, type_id: str, asset_id: str) -> None:
        browser = getattr(self, "asset_browser", None)
        descriptor = browser.registry.descriptor(type_id) if browser is not None else None
        if descriptor is None:
            return
        if type_id in {"tc.texture", "tc.video", "tc.image_project"}:
            self._open_asset_in_ophanim(path, descriptor, asset_id)
        else:
            self.open_garden_workspace_tab()
            viewer = self._garden_viewer_widget()
            placeable = {
                "tc.static_mesh", "tc.skeletal_mesh", "tc.prefab", "tc.effect_system",
                "tc.simulation_profile", "tc.audio_clip", "tc.behavior", "tc.gameplay_graph",
            }
            if viewer is not None and type_id in placeable and hasattr(viewer, "place_asset_from_browser"):
                self._place_asset_from_browser(path, type_id, asset_id)
            else:
                self._open_asset_in_garden(path, descriptor, asset_id)

    def _locate_asset_in_browser(self, asset_id: str) -> None:
        from tech_connector.ui.game_engine.asset_browser import ASSET_ID_ROLE

        self._ensure_assets_workspace_loaded()
        self._ensure_visible_workspace_tab("Assets")
        browser = getattr(self, "asset_browser", None)
        if browser is None:
            return
        browser.search_edit.clear()
        browser.set_family_filter("")
        browser.set_folder_filter("")
        for index in range(browser.asset_tree.topLevelItemCount()):
            item = browser.asset_tree.topLevelItem(index)
            if str(item.data(0, ASSET_ID_ROLE) or "") == str(asset_id):
                browser.asset_tree.setCurrentItem(item)
                browser.asset_tree.scrollToItem(item)
                break
