"""Offline preview checks without starting Blender or writing over existing files."""
from types import SimpleNamespace

import numpy as np
import pytest

from blender_tools import asset_preview as preview


def _analyze(visible, rgb, emission=0, projected=16):
    scene = np.array([[visible] * 4] * 4)
    pixels = np.full((4, 4, 3), rgb, dtype=np.float32)
    item = {"name": "Inset", "material": "Paint"}
    return preview._inspect_pixels(pixels, scene, [(projected, [0, 0, 4, 4])],
                                   [(item, 0, "Inset")], {"Paint": {"emission": emission}})


def test_measured_visibility_and_color_separate_coverage_from_brightness():
    rows, findings = _analyze(0, [0.4, 0.2, 0.1], projected=32)
    assert rows[0]["visibility"] == 0.5 and rows[0]["visible_pixels"] == 16
    assert rows[0]["mean_rgb"] == [0.4, 0.2, 0.1]
    assert {finding["code"] for finding in findings} == {"frame_clipping"}
    hidden, flags = _analyze(-1, [1, 1, 1])
    assert hidden[0]["mean_rgb"] is None and hidden[0]["visibility"] == 0
    assert {item["code"] for item in flags} == {"frame_clipping", "not_visible"}


def test_overbright_emission_requires_real_pixels():
    rows, flags = _analyze(0, [1, 1, 0.99], emission=12)
    assert rows[0]["near_white_fraction"] == 1
    assert any(finding["code"] == "washed_out_emission" for finding in flags)
    _, flags = _analyze(0, [0.75, 0.35, 0.1], emission=12)
    assert not any(finding["code"] == "washed_out_emission" for finding in flags)


def test_new_png_only_and_invalid_geometry_rejected_before_loading_host(tmp_path):
    still = tmp_path / "sample.png"
    still.write_bytes(b"prior result")
    for path in (still, tmp_path / "bad.jpg", "relative.png", tmp_path / "missing" / "sample.png"):
        with pytest.raises(ValueError, match="PNG"):
            preview.render_asset_preview("Lamp", str(path))
    assert still.read_bytes() == b"prior result"
    with pytest.raises(ValueError):
        preview.preview_asset_draft("Lamp", [], [], str(tmp_path / "new.png"))
    assert not (tmp_path / "new.png").exists()


def test_temporary_scene_disposes_only_owned_ids_on_failure():
    scene, part, unrelated = object(), object(), object()
    removed = []
    data = SimpleNamespace(scenes=SimpleNamespace(new=lambda _: scene),
                           user_map=lambda subset: {obj: {scene} for obj in subset},
                           batch_remove=lambda ids: removed.extend(ids))
    with pytest.raises(ValueError, match="failed"):
        with preview._temporary_scene(SimpleNamespace(data=data)) as (temp, owned):
            assert temp == scene
            owned.append(part)
            raise ValueError("failed")
    assert removed == [scene, part]
    data.user_map = lambda subset: {part: {unrelated}}
    removed.clear()
    with pytest.raises(RuntimeError, match="another user"):
        with preview._temporary_scene(SimpleNamespace(data=data)) as (_, owned):
            owned.append(part)
    assert not removed


def test_three_views_check_sibling_files_before_starting_the_renderer(tmp_path):
    target = tmp_path / "bracket.png"
    outputs = preview._outputs(target)
    assert [p.name for p in outputs] == ["bracket.png", "bracket_left.png", "bracket_rear.png"]
    assert len({view[2] for view in preview._VIEWS}) == 3
    assert any(view[2][1] > 0 for view in preview._VIEWS)
    outputs[1].write_bytes(b"existing")
    with pytest.raises(ValueError, match="PNG"):
        preview.render_asset_preview("Fixture", str(target))
    assert outputs[1].read_bytes() == b"existing"
    assert not target.exists() and not outputs[2].exists()


def test_collision_during_publication_rolls_back_only_our_files(tmp_path):
    staged = preview._outputs(tmp_path / "source.png")
    outputs = preview._outputs(tmp_path / "result.png")
    for path in staged:
        path.write_bytes(b"draft")
    outputs[0].write_bytes(b"unrelated")
    with pytest.raises(FileExistsError):
        preview._publish(staged, outputs)
    assert outputs[0].read_bytes() == b"unrelated"
    assert all(not path.exists() for path in outputs[1:])
    assert all(path.read_bytes() == b"draft" for path in staged)


def test_pixel_sampling_uses_each_views_actual_resolution():
    labels = np.full((9, 12), -1)
    labels[5:8, 2:6] = 0
    pixels = np.zeros((9, 12, 3), dtype=np.float32)
    pixels[5:8, 2:6] = [0.21, 0.36, 0.47]
    part = dict(name="Band", material="Coat")
    rows, findings = preview._inspect_pixels(pixels, labels, [(12, [2, 1, 6, 4])],
                                             [(part, 0, "Band")], {"Coat": {}})
    assert rows[0]["visible_pixels"] == 12
    assert rows[0]["mean_rgb"] == [0.21, 0.36, 0.47]
    assert findings == []
