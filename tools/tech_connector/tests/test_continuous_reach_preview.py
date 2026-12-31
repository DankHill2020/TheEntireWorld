import json
from math import hypot

import pytest

from tech_connector.game_engine.assets.continuous_reach_preview import preview_continuous_reach
from tech_connector.services.dcc_literal_request_service import recognize_registered_literal_request


def _scene():
    return {"bounds":[0,0,12,10],"origin":[2,5],"budget":7.9,"sample_step":0.25,
            "obstacles":[[[4,3],[6,3],[6,7],[4,7]]],"probes":[[8,5],[9,5],[5,5],[4,5]]}


def test_point_distances_do_not_depend_on_overlay_spacing_and_keep_holes():
    spec=_scene()
    fine=preview_continuous_reach(spec)
    coarse=preview_continuous_reach({**spec,"sample_step":0.5})
    assert fine["probe_paths"]==coarse["probe_paths"]
    fit,long,blocked,boundary=fine["probe_paths"]
    assert fit["reachable"] and fit["distance"]==pytest.approx(2*hypot(2,2)+2)
    assert not long["reachable"] and long["distance"]==pytest.approx(hypot(2,2)+2+hypot(3,2))
    assert blocked["distance"] is None and boundary["distance"]==2.0
    assert len(fit["path"])==4 and any(r["hole"] for r in fine["region_rings"])
    assert coarse["reach_area"]<fine["reach_area"]


def test_concave_obstacle_keeps_free_point_between_arms():
    spec=_scene()
    spec.update(budget=15,origin=[9,6],probes=[[5,5],[4,5],[5,8]],
        obstacles=[[[3,3],[7,3],[7,4],[4.5,4],[4.5,7],[7,7],[7,8],[3,8]]])
    out=preview_continuous_reach(spec)["probe_paths"]
    assert out[0]["distance"]==pytest.approx(hypot(4,1))
    assert not out[1]["reachable"] and out[1]["distance"] is None
    assert out[2]["distance"]>hypot(4,2)
    assert out[2]["reachable"]


def test_polygon_input_and_preview_work_are_bounded():
    spec=_scene()
    with pytest.raises(ValueError,match="20,000 cells"):
        preview_continuous_reach({**spec,"sample_step":0.01})
    with pytest.raises(ValueError,match="edges intersect"):
        preview_continuous_reach({**spec,"obstacles":[[[4,3],[6,7],[4,7],[6,3]]]})
    with pytest.raises(ValueError,match="must not touch"):
        preview_continuous_reach({**spec,"obstacles":spec["obstacles"]+[[[6,4],[8,4],[8,5],[6,5]]]})


def test_exact_preview_does_not_discard_an_additional_action():
    spec=_scene()
    prompt=("In Tech Connector, preview continuous movement reach for this arena "+json.dumps(spec)+
            ". Charge route distance around obstacles, check exact point paths, and return a conservative polygonal overlay that preserves holes.")
    result=recognize_registered_literal_request(prompt)
    assert result["operation"].key=="editor.preview_continuous_reach"
    assert not result["operation"].mutates_project
    assert result["parsed"]["params"]=={"spec":spec}
    assert not recognize_registered_literal_request(prompt+" Then save a scene asset.")
