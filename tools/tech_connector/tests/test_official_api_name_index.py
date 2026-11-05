"""Offline checks for vendor API names exposed in guide and desktop search."""

import json
import unittest
from pathlib import Path

from tech_connector.scripts.build_official_api_name_index import extract
from tech_connector.services.official_api_reference_service import search_official_api_references


INDEX = Path(__file__).resolve().parents[1] / "docs" / "official_api_name_index.json"


class OfficialAPINameIndexTests(unittest.TestCase):
    def test_blender_type_link_has_callable_namespace(self):
        source = ("blender", "bpy classes", "4.5", "https://docs.blender.org/api/4.5/bpy.types.html")
        found = extract(source, '<a href="bpy.types.Action.html">Action(bpy_struct)</a>')
        self.assertEqual(found[0]["name"], "bpy.types.Action")
        self.assertEqual(found[0]["url"], "https://docs.blender.org/api/4.5/bpy.types.Action.html")

    def test_painter_member_uses_official_anchor(self):
        source = (
            "substance_painter", "Python members", "current",
            "https://experienceleague.adobe.com/en/docs/substance-3d-dev/painter-python/api/genindex",
        )
        markup = '<a href="/en/docs/substance-3d-dev/painter-python/api/project#substance_painter.project.open">open()</a>'
        found = extract(source, markup)
        self.assertEqual(found[0]["name"], "substance_painter.project.open")
        self.assertTrue(found[0]["url"].startswith("https://experienceleague.adobe.com/"))

    def test_gimp_python_namespace_uses_official_class_and_function_links(self):
        source = ("gimp", "Gimp classes and functions", "3.0",
                  "https://developer.gimp.org/api/3.0/libgimp/")
        found = extract(source, '<a href="class.Item.html">Item</a><a href="func.brushes_get_list.html">brushes_get_list</a>')
        self.assertEqual([item["name"] for item in found], ["Gimp.Item", "Gimp.brushes_get_list"])

    def test_refreshed_snapshot_is_unique_and_searchable(self):
        payload = json.loads(INDEX.read_text(encoding="utf-8"))
        counts = payload["counts"]
        self.assertGreater(counts["blender/bpy operators/4.5"], 2000)
        self.assertGreater(counts["blender/bpy classes/4.5"], 1500)
        self.assertGreater(counts["substance_painter/Python members/current"], 400)
        self.assertGreater(counts["gimp/Gimp classes and functions/3.0"], 500)
        keys = [(item["host"], item["family"], item["version"], item["name"])
                for item in payload["entries"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(item["url"].startswith("https://") for item in payload["entries"]))
        for host, name in (("blender", "bpy.ops.object.add"),
                           ("substance_painter", "substance_painter.project.open")):
            result = search_official_api_references(name, host=host)
            self.assertTrue(any(item["name"] == name for item in result["results"]))


if __name__ == "__main__":
    unittest.main()
