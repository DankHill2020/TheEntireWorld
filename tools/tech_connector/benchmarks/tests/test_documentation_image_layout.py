"""Behavior checks for readable in-app guide images and chapter navigation."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from pathlib import Path
import tempfile
import unittest
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage,QColor
from tech_connector.ui.documentation_browser import DocumentationBrowser,_PAGES


class DocumentationImageLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_large_images_fit_and_resize_without_rewriting_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);image=QImage(2000,1000,QImage.Format_RGB32);image.fill(QColor("green"));image.save(str(root/"sample.png"))
            before=(root/"sample.png").read_bytes();(root/"guide.md").write_text("# Sample guide\n\n![Real UI capture](sample.png)",encoding="utf-8")
            dialog=DocumentationBrowser(docs_root=root)
            try:
                dialog.resize(1200,800);dialog.show();self.app.processEvents();dialog.open_page(root/"guide.md");self.app.processEvents()
                def size():
                    block=dialog.browser.document().begin()
                    while block.isValid():
                        it=block.begin()
                        while not it.atEnd():
                            f=it.fragment()
                            if f.isValid() and f.charFormat().isImageFormat():
                                value=f.charFormat().toImageFormat();return value.width(),value.height()
                            it+=1
                        block=block.next()
                    self.fail("Screenshot missing from guide")
                width,height=size();self.assertLessEqual(width,dialog.browser.viewport().width());self.assertAlmostEqual(2,width/height)
                self.assertEqual(0,dialog.browser.horizontalScrollBar().maximum())
                dialog.resize(900,700);self.app.processEvents();self.app.processEvents();smaller,_=size();self.assertLess(smaller,width)
                self.assertEqual(before,(root/"sample.png").read_bytes())
            finally:dialog.close();dialog.deleteLater();self.app.processEvents()
    def test_new_chapters_open_from_the_in_app_page_list(self):
        dialog=DocumentationBrowser()
        try:
            for title,relative in _PAGES:
                if relative not in {
                    "MCP_USER_GUIDE.md",
                    "UNREAL_MCP_AUTODETECTION_WALKTHROUGH.md",
                    "ui/GARDEN.md", "ui/OPHANIM.md",
                    "ui/DCC_WORKFLOWS.md", "ui/ENGINE_EDITORS.md",
                    "ui/ENGINE_ANIMATION.md", "ui/CONVERSION.md",
                }:continue
                row=next(i for i in range(dialog.page_list.count()) if dialog.page_list.item(i).text()==title)
                dialog.page_list.setCurrentRow(row);self.app.processEvents()
                self.assertEqual(dialog.docs_root/relative,dialog.current_page)
                self.assertTrue(dialog.browser.toPlainText().strip())
        finally:dialog.close();dialog.deleteLater();self.app.processEvents()

    def test_mcp_guide_covers_setup_status_safety_and_troubleshooting(self):
        docs_root=Path(__file__).resolve().parents[2]/"docs"
        body=(docs_root/"MCP_USER_GUIDE.md").read_text(encoding="utf-8")
        for phrase in (
            "Restore built-in MCP tools", "Configured", "Capability Status",
            "Import selected", "TECH_CONNECTOR_MCP_ALLOW_MUTATION",
            "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION", "## Troubleshooting",
        ):
            self.assertIn(phrase,body)

    def test_unreal_mcp_walkthrough_covers_detection_and_recovery(self):
        docs_root=Path(__file__).resolve().parents[2]/"docs"
        body=(docs_root/"UNREAL_MCP_AUTODETECTION_WALKTHROUGH.md").read_text(encoding="utf-8")
        for phrase in (
            "nearest repository root", "Automatically use detected MCP servers",
            "Mcp-Session-Id", "monolith_proxy.exe", "busy or slow",
            "ue_python.py", "Yarin", "What automatic detection does not do",
        ):
            self.assertIn(phrase,body)

    def test_public_product_index_has_garden_and_ophanim_only(self):
        docs_root=Path(__file__).resolve().parents[2]/"docs"
        index=(docs_root/"ui"/"README.md").read_text(encoding="utf-8")
        product_section=index.split("## Choose a product",1)[1].split("## Work in the desktop",1)[0]
        self.assertIn("[The Garden World Editor](GARDEN.md)",product_section)
        self.assertIn("[Ophanim Image and Texture Editor](OPHANIM.md)",product_section)
        self.assertNotIn("Kingdom]",product_section)
        garden=(docs_root/"ui"/"GARDEN.md").read_text(encoding="utf-8")
        for feature in ("Content Browser", "Play", "Simulate", "build profiles", "project packaging", "api.kingdom"):
            self.assertIn(feature,garden)

    def test_engine_inventory_covers_every_registered_type(self):
        from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
        dialog=DocumentationBrowser()
        try:
            body=(dialog.docs_root/"ui/ENGINE_EDITORS.md").read_text(encoding="utf-8")
            for descriptor in builtin_asset_type_registry().all():
                self.assertIn("`"+descriptor.type_id+"`",body)
        finally:dialog.close();dialog.deleteLater();self.app.processEvents()
