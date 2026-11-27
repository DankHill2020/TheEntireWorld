"""Behavioral editor/asset navigation checks with real Qt widgets and asset records."""
import os,time,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt,QTimer,QThreadPool
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtTest import QTest
from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget,ASSET_ID_ROLE,ASSET_PATH_ROLE
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow
from tech_connector.game_engine.integration.editor_navigation_request_service import EditorNavigationRequestService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

class EditorNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.widgets=[]
    def tearDown(self):
        for w in self.widgets:
            for timer in w.findChildren(QTimer):timer.stop()
        # Deliver deferred startup/reveal requests before joining their workers.
        for _ in range(3):
            self.app.processEvents();QThreadPool.globalInstance().waitForDone(5000)
        self.app.processEvents()
        for w in self.widgets:
            for timer in w.findChildren(QTimer):timer.stop()
            w.close();w.deleteLater()
        self.app.processEvents();self.temp.cleanup()
    def browser(self,refresh=True):
        b=AssetBrowserWidget(self.root,defer_initial_refresh=True);self.widgets.append(b)
        a=b.operations.create_asset('tc.material','Zulu',folder='Assets/Props')
        other=b.operations.create_asset('tc.data','Alpha',folder='Assets/Data')
        if refresh:b.refresh()
        return b,a,other
    def window(self):
        w=EngineWorkspaceWindow(self.root,viewport_factory=lambda parent:QWidget(parent));self.widgets.append(w)
        w.resize(1400,900);w.show();self.app.processEvents();self.app.processEvents();return w
    def wait_until(self,predicate):
        end=time.monotonic()+5
        while not predicate() and time.monotonic()<end:self.app.processEvents();QTest.qWait(10)
        self.assertTrue(predicate())
    def test_thumbnail_filter_uses_identity_after_details_sort(self):
        b,target,other=self.browser();b.asset_tree.sortItems(0,Qt.DescendingOrder);b.search_edit.setText('Alpha')
        visible=[b.asset_grid.item(i).data(ASSET_ID_ROLE) for i in range(b.asset_grid.count()) if not b.asset_grid.item(i).isHidden()]
        self.assertEqual([other.asset_id],visible)
    def test_reveal_clears_obstructing_filters_and_selects_both_views(self):
        b,target,_=self.browser();b.set_family_filter('No such family');b.set_folder_filter('Assets/Data');b.show_favorites();b.search_edit.setText('does not match')
        self.assertTrue(b.reveal_asset(target.asset_id))
        self.assertEqual('Assets/Props',b._folder_filter);self.assertEqual('',b._family_filter);self.assertEqual('',b._collection_filter);self.assertEqual('',b.search_edit.text())
        self.assertEqual(target.asset_id,b.asset_tree.currentItem().data(0,ASSET_ID_ROLE));self.assertEqual(target.asset_id,b.asset_grid.currentItem().data(ASSET_ID_ROLE));self.assertFalse(b.asset_grid.currentItem().isHidden())
    def test_reveal_missing_inventory_scans_off_the_ui_thread(self):
        b,target,_=self.browser(False);collect=b._collect_refresh_inventory
        def slow_inventory():time.sleep(.15);return collect()
        with patch.object(b,'_collect_refresh_inventory',side_effect=slow_inventory):
            start=time.monotonic();self.assertTrue(b.reveal_asset(target.asset_id));self.assertLess(time.monotonic()-start,.1)
            self.wait_until(lambda:b.asset_grid.currentItem() is not None and b.asset_grid.currentItem().data(ASSET_ID_ROLE)==target.asset_id)
    def test_missing_asset_does_not_reset_filters(self):
        b,_,_=self.browser();b.search_edit.setText('Alpha');self.assertFalse(b.reveal_asset('missing'));self.assertEqual('Alpha',b.search_edit.text())
    def test_content_browser_hotkey_toggles_without_default_viewport_cost(self):
        w=self.window();self.assertFalse(w.content_dock.isVisible());height=w.viewport.height()
        QTest.keyClick(w.viewport,Qt.Key_Space,Qt.ControlModifier);self.app.processEvents();self.assertTrue(w.content_dock.isVisible());self.assertTrue(w.content_browser_action.isChecked())
        QTest.keyClick(w.asset_browser.search_edit,Qt.Key_Space,Qt.ControlModifier);self.app.processEvents();self.assertFalse(w.content_dock.isVisible());self.assertGreaterEqual(w.viewport.height(),height)
    def test_requested_browser_works_in_short_window_and_restores_after_focus(self):
        w=self.window();w.resize(1400,620);self.app.processEvents();w.show_content_browser();self.app.processEvents();self.assertTrue(w.content_dock.isVisible());self.assertGreater(w.viewport.height(),250)
        w.details_dock.hide();w.toggle_viewport_focus();self.app.processEvents();self.assertFalse(w.content_dock.isVisible());w.toggle_viewport_focus();self.app.processEvents();self.assertTrue(w.content_dock.isVisible());self.assertFalse(w.details_dock.isVisible())
    def test_reveal_retries_an_inventory_that_predates_the_asset(self):
        b,_,_=self.browser(False);stale=b._collect_refresh_inventory()
        target=b.operations.create_asset('tc.data','NewlyCreated',folder='Assets/Settings');fresh=b._collect_refresh_inventory()
        with patch.object(b,'_collect_refresh_inventory',side_effect=[stale,fresh]) as collector:
            self.assertTrue(b.refresh_async());self.assertTrue(b.reveal_asset(target.asset_id))
            self.wait_until(lambda:b.asset_grid.currentItem() is not None and b.asset_grid.currentItem().data(ASSET_ID_ROLE)==target.asset_id)
            self.assertEqual(2,collector.call_count)
    def test_editor_browse_shortcut_reveals_the_open_asset(self):
        w=self.window();target=w.asset_browser.operations.create_asset('tc.data','GameSettings',folder='Assets/Settings');w.asset_browser.refresh()
        self.assertTrue(w.open_asset_id(target.asset_id));w.asset_editor.properties_toggle.setChecked(True);self.app.processEvents()
        w.asset_editor.properties.setFocus();QTest.keyClick(w.asset_editor.properties,Qt.Key_B,Qt.ControlModifier);self.app.processEvents()
        self.assertTrue(w.content_dock.isVisible());self.assertEqual(target.asset_id,w.asset_browser.asset_grid.currentItem().data(ASSET_ID_ROLE))
    def test_locate_deleted_asset_does_not_open_drawer(self):
        w=self.window();self.assertFalse(w.locate_asset('missing'));self.assertFalse(w.content_dock.isVisible())
    def test_reveal_refreshes_a_moved_asset_with_stale_inventory(self):
        b,target,_=self.browser()
        b.operations.move_asset(target.asset_id,'Assets/Moved')
        expected=b.database.asset(target.asset_id).source_path.resolve()
        self.assertTrue(b.reveal_asset(target.asset_id))
        self.wait_until(lambda:b.asset_grid.currentItem() is not None and Path(str(b.asset_grid.currentItem().data(ASSET_PATH_ROLE))).resolve()==expected)
        self.assertFalse(b.asset_grid.currentItem().isHidden())
        self.assertFalse(b.asset_tree.currentItem().isHidden())
    def test_prompt_navigation_queue_opens_asset_graph_function_and_window(self):
        w=self.window();target=w.asset_browser.operations.create_asset('tc.gameplay_class','PromptHero',folder='Assets/Gameplay')
        w.asset_browser.refresh();TCEditorAPI(self.root,database=w.database).gameplay_classes.update(target.asset_id,{'functions':[{'name':'UseTimeAbility','authority':'any','inputs':[],'outputs':[]}]})
        requests=EditorNavigationRequestService(self.root)
        requests.enqueue('open_graph',{'asset_id':target.asset_id,'graph_name':'Event Graph'})
        w._process_editor_navigation_requests();self.app.processEvents()
        self.assertEqual(target.asset_id,w.asset_editor.asset_id);self.assertEqual('Event Graph',w.asset_editor.pages.tabText(w.asset_editor.pages.currentIndex()))
        requests.enqueue('open_function',{'asset_id':target.asset_id,'function_name':'UseTimeAbility'})
        w._process_editor_navigation_requests();self.app.processEvents()
        self.assertEqual('Class Definition',w.asset_editor.pages.tabText(w.asset_editor.pages.currentIndex()))
        function_editor=next(widget for key,widget in w.asset_editor._specialized_widgets if key=='__gameplay_class__')
        self.assertEqual('UseTimeAbility',function_editor.functions.item(function_editor.functions.currentRow(),0).text())
        requests.enqueue('open_window',{'window_name':'Output Log'})
        w._process_editor_navigation_requests();self.app.processEvents();self.assertTrue(w.output_dock.isVisible())
