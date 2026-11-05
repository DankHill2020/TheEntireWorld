from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest

from tech_connector.services.application_command_service import ApplicationCommandService
from tech_connector.services.project_library_service import ProjectLibraryService


class ProjectLibraryServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "Project"
        (self.root / "scenes" / "hero").mkdir(parents=True)
        (self.root / "textures").mkdir()
        (self.root / ".git").mkdir()
        (self.root / "scenes" / "hero" / "hero_rig.ma").write_text("maya scene", encoding="utf-8")
        (self.root / "scenes" / "hero" / "hero_anim.mb").write_bytes(b"maya binary")
        (self.root / "textures" / "hero_base.png").write_bytes(b"png")
        (self.root / ".env").write_text("SECRET=blocked", encoding="utf-8")
        (self.root / ".git" / "config").write_text("blocked", encoding="utf-8")
        self.opened: list[Path] = []
        self.service = ProjectLibraryService(
            lambda: [self.root],
            opener=lambda path: self.opened.append(path) is None or True,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_refresh_and_browse_expose_only_approved_project_metadata(self):
        result = self.service.refresh()
        self.assertTrue(result["ok"])
        self.assertEqual(result["scanned"], 3)

        root_listing = self.service.browse()
        self.assertEqual([folder["name"] for folder in root_listing["folders"]], ["scenes", "textures"])
        self.assertEqual(root_listing["files"], [])
        self.assertNotIn(str(self.root), json.dumps(root_listing))

        scene_listing = self.service.browse(
            root_id=root_listing["root_id"], folder="scenes/hero",
        )
        self.assertEqual({item["name"] for item in scene_listing["files"]}, {"hero_rig.ma", "hero_anim.mb"})
        self.assertTrue(all("_path" not in item for item in scene_listing["files"]))

    def test_search_open_and_preflight_use_opaque_file_ids(self):
        self.service.refresh()
        search = self.service.browse(query="hero_rig")
        file_record = search["files"][0]
        self.assertTrue(file_record["file_id"].startswith("file_"))
        self.assertNotIn("hero", file_record["file_id"])

        opened = self.service.open_file(file_record["file_id"])
        self.assertTrue(opened["ok"])
        self.assertEqual(self.opened, [self.root / "scenes" / "hero" / "hero_rig.ma"])

        ready = self.service.preflight(
            [file_record["file_id"]],
            {"id": "maya-pipeline", "name": "Publish", "host": "maya"},
        )
        self.assertTrue(ready["ready"])
        incompatible = self.service.preflight(
            [file_record["file_id"]],
            {"id": "unreal-pipeline", "name": "Build", "host": "unreal"},
        )
        self.assertFalse(incompatible["ready"])
        self.assertTrue(incompatible["blockers"])

    def test_incremental_refresh_removes_deleted_files(self):
        self.service.refresh()
        target = self.root / "textures" / "hero_base.png"
        target.unlink()
        result = self.service.refresh()
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(self.service.browse(query="hero_base")["files"], [])

    def test_unknown_file_id_and_folder_traversal_are_rejected(self):
        self.service.refresh()
        with self.assertRaises(KeyError):
            self.service.details("file_not_registered")
        with self.assertRaises(ValueError):
            self.service.browse(folder="../private")


class _AppServiceStub:
    def __init__(self, root: Path):
        self._root = root
        self.settings = {"active_project": str(root), "model": "test"}

    def project_roots(self):
        return [str(self._root)]


class ProjectLibraryCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "Project"
        (self.root / "scenes").mkdir(parents=True)
        (self.root / "workflows").mkdir()
        (self.root / "scenes" / "shot01.ma").write_text("scene", encoding="utf-8")
        workflow = {
            "host": "maya",
            "function": "publish_shot",
            "goal": "Validate and publish a Maya shot",
            "slots": {},
            "selected_capabilities": [],
        }
        (self.root / "workflows" / "publish.workflow.json").write_text(json.dumps(workflow), encoding="utf-8")
        (self.root / "workflows" / "publish.py").write_text(
            "def publish_shot():\n    return {'published': True}\n",
            encoding="utf-8",
        )
        self.command_service = ApplicationCommandService(_AppServiceStub(self.root))
        self.command_service.project_library._opener = lambda _path: True

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_commands_browse_preflight_and_create_confirmable_plan(self):
        browse = self.command_service.execute("browse_project_library", {"query": "shot01"})
        self.assertTrue(browse["ok"])
        file_id = browse["files"][0]["file_id"]
        pipeline_id = self.command_service.execute("list_project_library_pipelines")["pipelines"][0]["id"]

        preflight = self.command_service.execute(
            "preflight_project_batch",
            {"file_ids": [file_id], "pipeline_id": pipeline_id},
        )
        self.assertTrue(preflight["ready"])
        plan = self.command_service.execute(
            "create_project_batch_plan",
            {"file_ids": [file_id], "pipeline_id": pipeline_id},
        )
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["job"]["status"], "awaiting_confirmation")
        self.assertNotIn(str(self.root), json.dumps(plan))

    def test_remote_index_refresh_is_a_tracked_background_job(self):
        response = self.command_service.execute("refresh_project_library_index", {"full": False})
        self.assertTrue(response["ok"])
        job_id = response["job"]["job_id"]
        deadline = time.time() + 5
        job = None
        while time.time() < deadline:
            job = self.command_service.job_store.get(job_id)
            if job and job.status in {"completed", "failed"}:
                break
            time.sleep(0.02)
        self.assertIsNotNone(job)
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.current_step, "Project index ready")

    def test_approved_batch_runs_each_file_through_desktop_adapter(self):
        class DesktopAdapter:
            def __init__(self):
                self.calls = []

            def _pipeline_bridge_port(self, host):
                return 7010 if host == "maya" else None

            def _pipeline_runtime_source(self, code, function_name, slots, root):
                self.calls.append((code, function_name, slots, root))
                return "runtime source"

            def _execute_pipeline_via_bridge(self, host, source, timeout=120):
                return True, {"ok": True, "result": {"published": True}}

            def _parse_pipeline_bridge_output(self, raw):
                return raw

        adapter = DesktopAdapter()
        self.command_service.desktop_window = adapter
        self.command_service.app_service.settings["mobile_batch_file_settle_seconds"] = 0
        browse = self.command_service.execute("browse_project_library", {"query": "shot01"})
        file_id = browse["files"][0]["file_id"]
        pipeline_id = self.command_service.execute("list_project_library_pipelines")["pipelines"][0]["id"]
        plan = self.command_service.execute(
            "create_project_batch_plan",
            {"file_ids": [file_id], "pipeline_id": pipeline_id},
        )
        approved = self.command_service.execute("approve_project_batch", {"job_id": plan["job"]["job_id"]})
        self.assertTrue(approved["ok"])
        deadline = time.time() + 5
        job = None
        while time.time() < deadline:
            job = self.command_service.job_store.get(plan["job"]["job_id"])
            if job and job.status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        self.assertIsNotNone(job)
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.result["completed_count"], 1)
        self.assertEqual(adapter.calls[0][1], "publish_shot")
        self.assertEqual(adapter.calls[0][3], self.root.resolve())

    def test_batch_fails_closed_without_desktop_execution_adapter(self):
        self.command_service.app_service.settings["mobile_batch_file_settle_seconds"] = 0
        browse = self.command_service.execute("browse_project_library", {"query": "shot01"})
        pipeline_id = self.command_service.execute("list_project_library_pipelines")["pipelines"][0]["id"]
        plan = self.command_service.execute(
            "create_project_batch_plan",
            {"file_ids": [browse["files"][0]["file_id"]], "pipeline_id": pipeline_id},
        )
        self.command_service.execute("approve_project_batch", {"job_id": plan["job"]["job_id"]})
        deadline = time.time() + 5
        job = None
        while time.time() < deadline:
            job = self.command_service.job_store.get(plan["job"]["job_id"])
            if job and job.status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        self.assertEqual(job.status, "failed")
        self.assertIn("adapter is unavailable", job.result["items"][0]["error"])


if __name__ == "__main__":
    unittest.main()
