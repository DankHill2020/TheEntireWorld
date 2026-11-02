"""Headless checks for public Garden discovery and Kingdom runtime forwarding."""

import unittest
from types import SimpleNamespace

from tech_connector.api import GameEngineAPINamespace, SceneViewerAPINamespace


class _Entitlement:
    def to_dict(self):
        return {"license": "test"}


def _api():
    return SimpleNamespace(
        _require_unlocked=lambda: _Entitlement(),
        _tag=lambda entitlement, operation: {"operation": operation},
        project_root="",
    )


class GardenKingdomAPITests(unittest.TestCase):
    def test_garden_search_and_describe_use_registered_commands(self):
        garden = SceneViewerAPINamespace(_api())
        garden._viewer = lambda: SimpleNamespace(commands=lambda: [
            {"key": "modeling.bevel_edges", "label": "Bevel Edges",
             "department": "modeling", "subjects": ["mesh"],
             "missing_qualification_gates": ["live route"]},
            {"key": "scene.compose_usd", "label": "Compose USD",
             "department": "pipeline", "subjects": ["scene"]},
        ])

        found = garden.search("bevel", department="modeling").unwrap()["value"]
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["commands"][0]["key"], "modeling.bevel_edges")
        self.assertEqual(garden.describe("modeling.bevel_edges").unwrap()["value"]["missing_qualification_gates"], ["live route"])
        self.assertFalse(garden.describe("missing.command").ok)
        self.assertFalse(garden.search(limit=0).ok)

    def test_kingdom_runtime_methods_forward_to_engine(self):
        calls = []

        class Engine:
            def audit_runtime(self, runtime, **kwargs):
                calls.append(("audit", runtime, kwargs))
                return {"ready": False}

            def qualify_runtime(self, runtime, **kwargs):
                calls.append(("qualify", runtime, kwargs))
                return {"determinism": {"ok": True}}

            def solve_grounded_animation(self, *args, **kwargs):
                calls.append(("ground", args, kwargs))
                return {"pose": "evaluated"}

            def step_vehicle(self, *args, **kwargs):
                calls.append(("vehicle", args, kwargs))
                return {"wheel_count": 4}

        kingdom = GameEngineAPINamespace(_api())
        kingdom._engine = lambda: Engine()
        runtime = object()
        self.assertFalse(kingdom.audit_runtime(runtime).unwrap()["value"]["ready"])
        self.assertTrue(kingdom.qualify_runtime(runtime, ticks=5).unwrap()["value"]["determinism"]["ok"])
        self.assertEqual(kingdom.solve_grounded_animation(runtime, [], {}, None).unwrap()["value"]["pose"], "evaluated")
        self.assertEqual(kingdom.step_vehicle(runtime, [], (), (), {}, None).unwrap()["value"]["wheel_count"], 4)
        self.assertEqual([call[0] for call in calls], ["audit", "qualify", "ground", "vehicle"])
        self.assertEqual(calls[1][2]["ticks"], 5)


if __name__ == "__main__":
    unittest.main()
