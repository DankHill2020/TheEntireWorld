"""Project tree roots must not show the same files through nested folders."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tech_connector.models import project
from tech_connector.services.tool_bundle_service import compose_project_roots_with_bundles
from tech_connector.services import tool_bundle_service


class ProjectRootOverlapTests(unittest.TestCase):
    def test_parent_project_contains_automatic_tools_root(self):
        parent = project.TOOLS_ROOT.parent
        roots = project.project_roots({"active_project": str(parent), "extra_dirs": []})
        self.assertEqual(roots, [str(parent)])

    def test_later_parent_replaces_child_without_losing_other_folder(self):
        with TemporaryDirectory() as temporary:
            base = Path(temporary)
            child = base / "project" / "tools"
            parent = child.parent
            sibling = base / "other"
            self.assertEqual(
                project.non_overlapping_roots([child, sibling, parent]),
                [str(sibling), str(parent)],
            )

    def test_composed_roots_remove_nested_folder(self):
        with TemporaryDirectory() as temporary:
            parent = Path(temporary) / "project"
            child = parent / "tools"
            roots = compose_project_roots_with_bundles(
                {}, [str(parent), str(child)], None
            )
            self.assertEqual(roots, (str(parent),))

    def test_active_project_is_not_removed_when_legacy_settings_also_register_it_as_bundle(self):
        with TemporaryDirectory() as temporary:
            project_root = Path(temporary) / "project"
            project_root.mkdir()
            bundle = object()
            access = type("Access", (), {
                "bundle": type("Bundle", (), {"root": project_root})(),
                "decision": type("Decision", (), {"allowed": False})(),
            })()
            original = tool_bundle_service.evaluate_tool_bundles
            tool_bundle_service.evaluate_tool_bundles = lambda *_args, **_kwargs: (access,)
            try:
                roots = compose_project_roots_with_bundles(
                    {"active_project": str(project_root)},
                    [str(project_root)],
                    None,
                )
            finally:
                tool_bundle_service.evaluate_tool_bundles = original
            self.assertEqual(roots, (str(project_root),))


if __name__ == "__main__":
    unittest.main()
