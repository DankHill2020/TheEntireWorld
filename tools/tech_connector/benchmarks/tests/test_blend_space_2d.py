"""2D locomotion/aim blend behavior, geometry and continuity regression checks."""
import unittest
import math
import random
from tech_connector.game_engine.assets.animation_asset_service import evaluate_blend_space
from tech_connector.game_engine.assets.blend_space_interpolation import _topology


def space(points):
    return {"dimensions":2,"samples":[{"id":str(i),"position":list(p)} for i,p in enumerate(points)]}


class BlendSpace2DTests(unittest.TestCase):
    def assert_weights(self,values,x,y):
        result=evaluate_blend_space(values,x=x,y=y)
        self.assertTrue(result);self.assertAlmostEqual(1,sum(result.values()))
        self.assertTrue(all(math.isfinite(w) and w>=0 for w in result.values()))
        return result

    def test_triangle_linear_reproduction(self):
        values=space([(0,0),(2,0),(0,2)])
        result=self.assert_weights(values,.5,.5)
        self.assertEqual({"0":.5,"1":.25,"2":.25},result)

    def test_outside_triangle_projects_to_edge(self):
        values=space([(0,0),(2,0),(0,2)])
        result=self.assert_weights(values,2,2)
        self.assertEqual({"1":.5,"2":.5},result)

    def test_outside_corner_clamps(self):
        self.assertEqual({"0":1},self.assert_weights(space([(0,0),(2,0),(0,2)]),-1,-1))

    def test_collinear_diagonal_projects_and_interpolates(self):
        values=space([(0,0),(1,1),(4,4)])
        self.assertEqual({"1":.5,"2":.5},self.assert_weights(values,2,3))

    def test_single_and_two_sample_layouts(self):
        self.assertEqual({"0":1},self.assert_weights(space([(2,5)]),100,-40))
        self.assertEqual({"0":.5,"1":.5},self.assert_weights(space([(0,0),(0,2)]),1,1))

    def test_duplicate_positions_share_and_same_clip_aggregates(self):
        self.assertEqual({"0":.5,"1":.5},self.assert_weights(space([(0,0),(0,0)]),0,0))
        values={"dimensions":2,"samples":[{"clip_asset_id":"walk","position":[0,0]},{"clip_asset_id":"walk","position":[1,0]}]}
        self.assertEqual({"walk":1},self.assert_weights(values,.3,0))

    def test_authored_samples_are_exact(self):
        points=[(0,0),(0,1),(1,0),(1,1),(.3,.4)]
        for i,p in enumerate(points):self.assertEqual({str(i):1},self.assert_weights(space(points),*p))

    def test_aim_grid_reproduces_query_and_is_continuous(self):
        points=[(x,y) for x in (-90,0,90) for y in (-45,0,45)];values=space(points)
        for x in range(-85,90,5):
            weights=self.assert_weights(values,x,12)
            self.assertAlmostEqual(x,sum(points[int(k)][0]*w for k,w in weights.items()),places=7)
            self.assertAlmostEqual(12,sum(points[int(k)][1]*w for k,w in weights.items()),places=7)
            nearby=self.assert_weights(values,x+1e-5,12)
            self.assertLess(sum(abs(weights.get(k,0)-nearby.get(k,0)) for k in set(weights)|set(nearby)),1e-4)

    def test_sample_order_does_not_change_geometry(self):
        values=space([(0,0),(1,0),(0,1),(1,1),(.3,.4)])
        before=self.assert_weights(values,.6,.6)
        random.Random(7).shuffle(values["samples"])
        self.assertEqual(before,self.assert_weights(values,.6,.6))

    def test_random_interior_queries_reproduce_position(self):
        rng=random.Random(42);points=[(0,0),(0,1),(1,0),(1,1)]+[(rng.random(),rng.random()) for _ in range(36)]
        values=space(points)
        for _ in range(300):
            x,y=rng.random(),rng.random();weights=self.assert_weights(values,x,y)
            self.assertLessEqual(len(weights),3)
            self.assertAlmostEqual(x,sum(points[int(k)][0]*w for k,w in weights.items()),places=7)
            self.assertAlmostEqual(y,sum(points[int(k)][1]*w for k,w in weights.items()),places=7)

    def test_topology_reused_when_only_query_changes(self):
        _topology.cache_clear();values=space([(0,0),(1,0),(0,1)])
        self.assert_weights(values,.2,.2);self.assert_weights(values,.3,.3)
        self.assertGreaterEqual(_topology.cache_info().hits,1)

    def test_nonfinite_query_rejected(self):
        with self.assertRaises(ValueError):evaluate_blend_space(space([(0,0)]),x=float("nan"),y=0)

    def test_editor_plot_click_updates_inputs_and_live_weights(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        from tech_connector.ui.game_engine.asset_specialized_editors import BlendSpaceEditorWidget
        app=QApplication.instance() or QApplication([])
        widget=BlendSpaceEditorWidget();values=space([(-1,-1),(1,-1),(-1,1),(1,1)])
        values["axes"]=[{"minimum":-1,"maximum":1},{"minimum":-1,"maximum":1}]
        widget.load_settings(values);widget.resize(850,600);widget.show();app.processEvents()
        try:
            rect=widget.plot._rect();QTest.mouseClick(widget.plot,Qt.LeftButton,pos=QPoint(round(rect.left()+rect.width()*.75),round(rect.top()+rect.height()*.25)))
            self.assertAlmostEqual(.5,widget.x.value(),delta=.015);self.assertAlmostEqual(.5,widget.y.value(),delta=.015)
            self.assertEqual(widget.x.value(),widget.settings()["preview"]["x"])
            self.assertTrue(widget.plot._weights)
            capture=os.environ.get("TC_BLEND_CAPTURE_DIR")
            if capture:
                folder=__import__("pathlib").Path(capture);folder.mkdir(parents=True,exist_ok=True)
                widget.grab().save(str(folder/"blend_space_editor.png"))
        finally:widget.close();widget.deleteLater();app.processEvents()
