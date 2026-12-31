from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from tech_connector.knowledge.build_knowledge_index_v2 import index_file, init_db, stale_file_plan
from tech_connector.services.knowledge_background_service import KnowledgeBuildPhase, KnowledgeBuildWorker


class TestKnowledgeBootstrapIndex(unittest.TestCase):

    def setUp(self):
        from tech_connector.project_analysis import capability_registry

        # Even an in-memory file index registers capabilities as a side effect.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        registry = patch.object(capability_registry, "DB_PATH", Path(directory.name) / "capabilities.db")
        registry.start()
        self.addCleanup(registry.stop)

    def test_bom_and_import_only_files_use_complete_python_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)
            tool = root / "tool.py"
            tool.write_text("def build(): return 42\n", encoding="utf-8-sig")
            self.assertTrue(index_file(conn, root, tool))
            self.assertEqual(conn.execute("SELECT name FROM symbols").fetchall(), [("build",)])
            facade = root / "facade.py"
            facade.write_text("#" * 360000 + "\nfrom tool import build\n", encoding="utf-8-sig")
            self.assertTrue(index_file(conn, root, facade))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM imports").fetchone(), (1,))

    def test_refresh_tracks_moved_functions_and_preserves_other_registrations(self):
        from tech_connector.knowledge.build_knowledge_index_v2 import clear_files
        from tech_connector.project_analysis import capability_registry as registry

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)
            old, new = root / "tools.py", root / "jobs.py"
            old.write_text("def run(): pass\nclass Jobs:\n    def run(self): pass\n", encoding="utf-8")
            self.assertTrue(index_file(conn, root, old))
            registry.register_capability({"name": "workflow", "source_file": str(old)})
            with sqlite3.connect(str(registry.DB_PATH)) as db:
                self.addCleanup(db.close)

                def names(path):
                    rows = db.execute("SELECT name FROM capabilities WHERE source_file = ?", (str(path),))
                    return {row[0] for row in rows}

                self.assertEqual(names(old), {"run", "Jobs", "Jobs.run", "workflow"})
                new.write_text("def run(): pass\n", encoding="utf-8")
                old.write_text("from jobs import run\n", encoding="utf-8")
                self.assertTrue(index_file(conn, root, new))
                self.assertTrue(index_file(conn, root, old))
                self.assertEqual(names(old), {"workflow"})
                self.assertEqual(names(new), {"run"})
                self.assertEqual(clear_files(conn, [new]), 1)
                self.assertEqual(names(new), set())
                self.assertEqual(names(old), {"workflow"})

    def test_registry_reconciles_rebuilt_index_without_erasing_manual_or_incomplete_source(self):
        from tech_connector.project_analysis import capability_registry as registry

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root / "tools.py"
            first, rebuilt = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
            for conn in (first, rebuilt):
                self.addCleanup(conn.close)
                init_db(conn)
            file.write_text("def export_data(): pass\ndef inspect_data(): pass\n", encoding="utf-8")
            self.assertTrue(index_file(first, root, file))
            registry.register_capability({
                "name": "inspect_data", "source_file": str(file), "signature": "inspect_data()",
                "lineno": 2, "docstring": "Maintained by the project",
            })
            registry.register_from_symbol({
                "name": "linked", "file": str(file), "kind": "function",
                "start_line": 3, "operation_keys": ["scene.inspect"],
            })
            db = sqlite3.connect(str(registry.DB_PATH))
            self.addCleanup(db.close)

            def records():
                return dict(db.execute("SELECT name, docstring FROM capabilities WHERE source_file=?",
                                       (str(file),)))

            file.write_text("def export_data(\n", encoding="utf-8")
            self.assertTrue(index_file(rebuilt, root, file))
            self.assertIn("export_data", records())
            file.write_text("from actions import export_data\ndef inspect_data(): pass\n", encoding="utf-8")
            self.assertTrue(index_file(rebuilt, root, file))
            self.assertEqual(records(), {"inspect_data": "Maintained by the project", "linked": ""})
            file.write_text("from actions import export_data, inspect_data\n", encoding="utf-8")
            self.assertTrue(index_file(rebuilt, root, file))
            self.assertEqual(records(), {"inspect_data": "Maintained by the project", "linked": ""})

    def test_unchanged_file_gets_new_module_path_when_root_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            package = root / "package"
            package.mkdir()
            source = package / "actions.py"
            source.write_text("import sys", encoding="utf-8")
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)
            index_file(conn, package, source)
            changed, missing, _ = stale_file_plan(conn, [root])
            self.assertEqual((changed, missing), ([(root, source)], []))
            index_file(conn, *changed[0])
            self.assertEqual(conn.execute("SELECT module FROM files").fetchone(), ("package.actions",))
            self.assertEqual(stale_file_plan(conn, [root])[0], [])

    def test_package_only_refresh_preserves_shared_module_namespace(self):
        from tech_connector.knowledge import build_knowledge_index_v2 as builder

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            app = root / "package"
            app.mkdir()
            (root / "unrelated.py").write_text("other = 1", encoding="utf-8")
            source = app / "actions.py"
            source.write_text("import sys", encoding="utf-8")
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)
            with patch.multiple(builder, APP_ROOT=app, TOOLS_ROOT=root):
                self.assertTrue(index_file(conn, app, source))
                self.assertEqual(conn.execute("SELECT module FROM files").fetchall(), [("package.actions",)])
                self.assertFalse(index_file(conn, root, source))
                self.assertEqual(stale_file_plan(conn, [app])[0], [])

    def test_package_imports_link_to_initializer_without_claiming_missing_submodules(self):
        from tech_connector.knowledge.build_knowledge_index_v2 import rebuild_dependency_graph

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "library" / "__init__.py"
            module.parent.mkdir()
            module.write_text("token = 4", encoding="utf-8")
            user = root / "use.py"
            user.write_text("from library import token\nfrom library.missing import other\n", encoding="utf-8")
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)
            index_file(conn, root, module)
            index_file(conn, root, user)
            rebuild_dependency_graph(conn)
            self.assertEqual(conn.execute(
                "SELECT import_name, target_path FROM file_dependencies"
            ).fetchall(), [("library.token", str(module))])
            self.assertEqual(conn.execute(
                "SELECT import_name FROM module_resolution_errors"
            ).fetchall(), [("library.missing.other",)])

    def test_unreal_asset_metadata_tracks_single_and_bulk_refresh(self):
        from tech_connector.knowledge.build_knowledge_index_v2 import clear_file, clear_files

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)
            first, second = root / "one.uplugin", root / "two.uplugin"
            for path in (first, second):
                path.write_text("{}", encoding="utf-8")
                index_file(conn, root, path)
            conn.execute("INSERT INTO unreal_assets(file_id,asset_type) VALUES(900,'uplugin')")
            init_db(conn)
            self.assertEqual(conn.execute("SELECT count(*) FROM unreal_assets").fetchone(), (2,))
            conn.execute("PRAGMA foreign_keys = ON")
            clear_file(conn, first)
            self.assertEqual(conn.execute("SELECT count(*) FROM unreal_assets").fetchone(), (1,))
            clear_files(conn, [second])
            self.assertEqual(conn.execute("SELECT count(*) FROM unreal_assets").fetchone(), (0,))
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertTrue(first.exists() and second.exists())

    def test_symbols_only_bootstrap_is_completed_by_rich_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "tool.py"
            source.write_text(
                "import os\n\n"
                "class RigTool:\n"
                "    def build(self):\n"
                "        return os.getcwd()\n",
                encoding="utf-8",
            )
            conn = sqlite3.connect(":memory:")
            self.addCleanup(conn.close)
            init_db(conn)

            self.assertTrue(index_file(conn, root, source, symbols_only=True))
            cur = conn.cursor()
            cur.execute("SELECT id, sha1 FROM files WHERE path = ?", (str(source),))
            file_id, sha1 = cur.fetchone()
            self.assertTrue(str(sha1).startswith("bootstrap:"))
            cur.execute("SELECT COUNT(*) FROM symbols WHERE file_id = ?", (file_id,))
            self.assertGreater(cur.fetchone()[0], 0)
            cur.execute("SELECT COUNT(*) FROM chunks WHERE file_id = ?", (file_id,))
            self.assertEqual(cur.fetchone()[0], 0)

            changed, missing, counts = stale_file_plan(conn, [root])
            self.assertEqual(missing, [])
            self.assertEqual(counts["changed"], 1)
            self.assertEqual(changed[0][1], source)

            self.assertTrue(index_file(conn, root, source, symbols_only=False))
            cur.execute("SELECT id, sha1 FROM files WHERE path = ?", (str(source),))
            file_id, sha1 = cur.fetchone()
            self.assertFalse(str(sha1).startswith("bootstrap:"))
            cur.execute("SELECT COUNT(*) FROM chunks WHERE file_id = ?", (file_id,))
            self.assertGreater(cur.fetchone()[0], 0)

    def test_bootstrap_worker_runs_symbols_first_without_graph(self) -> None:
        worker = KnowledgeBuildWorker(
            project_root="C:/example/project",
            phase=KnowledgeBuildPhase.BOOTSTRAP_SYMBOLS,
            python_exe="python",
        )
        label, cmd = worker._phase_cmds()[0]
        self.assertEqual(label, "Bootstrap files / symbols")
        self.assertIn("--symbols-only", cmd)
        self.assertIn("--no-graph", cmd)
        self.assertNotIn("--graph-only", cmd)

    def test_bootstrap_worker_can_import_package_from_child_process(self) -> None:
        worker = KnowledgeBuildWorker(
            project_root="C:/example/project",
            phase=KnowledgeBuildPhase.BOOTSTRAP_SYMBOLS,
            python_exe="python",
        )
        cwd, env = worker._subprocess_context()
        checkout_root = Path(__file__).resolve().parents[3]
        self.assertEqual(checkout_root, cwd)
        self.assertEqual("C:/example/project", env["TECH_CONNECTOR_PROJECT_ROOT"])
        self.assertEqual(str(cwd), env["PYTHONPATH"].split(os.pathsep)[0])


if __name__ == "__main__":
    unittest.main()
