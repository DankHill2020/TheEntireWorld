"""Hardware tests skip only when the D3D11 gas backend is unavailable."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from tech_connector.game_engine.runtime import gas_compute
from tech_connector.game_engine.runtime.volume_dynamics import _gas_step


@pytest.fixture(scope="module")
def hardware():
    if not gas_compute.available():
        pytest.skip(gas_compute.diagnostic())
    yield gas_compute.diagnostic()
    gas_compute.release()


def initial():
    # Non-cubic grid, non-aligned dispatch tails, asymmetric gradients in all three axes.
    z, y, x = np.ogrid[:5, :7, :11]
    q = np.empty((5, 7, 11, 5), dtype=np.float64)
    q[..., 0] = 1. + .04*x - .01*z + .02*y
    q[..., 1] = 3. - z + x
    q[..., 2] = y + z*.5 - 2.
    q[..., 3] = x - 4. + y*.2
    q[..., 4] = 2.5e5 + 300.*x - 200.*y + 500.*z
    return q


def advance(q, **changes):
    config = dict(dt=3e-5, substeps=3, spacing=(.21, .18, .25), gamma=1.4,
                  gas_constant=287.05, conductivity=4., boundary="reflecting")
    return gas_compute.simulate(q, **{**config, **changes})


@pytest.mark.parametrize("changes", [
    {"dt": 0.}, {"dt": float("inf")}, {"gamma": 1.}, {"gamma": 1.+1e-12},
    {"gas_constant": 0.}, {"conductivity": -1.}, {"boundary": "outflow"}, {"spacing": [1., 2.]},
    {"spacing": [1., 0., 1.]}, {"substeps": False}, {"substeps": 0}, {"substeps": 2**32},
])
def test_invalid_parameters_before_hardware_discovery(changes, monkeypatch):
    monkeypatch.setattr(gas_compute, "_library", lambda: pytest.fail("Unexpected hardware request."))
    with pytest.raises(ValueError):
        advance(initial(), **changes)
    assert gas_compute.last_dispatch() == {}


def test_invalid_shape_and_dtype_before_hardware_discovery(monkeypatch):
    monkeypatch.setattr(gas_compute, "_library", lambda: pytest.fail("Unexpected hardware request."))
    a = initial()
    for wrong in (a[..., :4], a.astype(np.float32), a[:, :, ::-1], a[0], a[:0]):
        with pytest.raises(ValueError):
            advance(wrong)


@pytest.mark.parametrize("boundary,steps", [
    ("periodic", 1), ("periodic", 8), ("reflecting", 1), ("reflecting", 7),
])
def test_device_vs_numpy_conserved_state(hardware, boundary, steps):
    source = initial()
    source.flags.writeable = False
    result = advance(source, substeps=steps, boundary=boundary)
    report = gas_compute.last_dispatch()
    reference = source
    for _ in range(steps):
        reference = _gas_step(reference, 3e-5, (.21, .18, .25), 1.4, 287.05, 4., boundary == "reflecting")
    assert result.flags.c_contiguous and result.dtype == np.float64
    assert not np.shares_memory(source, result)
    np.testing.assert_array_equal(source, initial())
    fields = np.maximum(1., np.max(np.abs(reference), axis=(0, 1, 2)))
    assert np.max(np.abs(reference-result)/fields) < 1e-5
    totals = result.sum(axis=(0, 1, 2))
    start = source.sum(axis=(0, 1, 2))
    np.testing.assert_allclose(totals[[0, 4]], start[[0, 4]], rtol=2e-6)
    if boundary == "periodic":
        np.testing.assert_allclose(totals[1:4], start[1:4], rtol=2e-5, atol=1e-4)
    assert report["adapter"] == hardware and report["succeeded"]
    assert 0. < report["max_cfl"] <= 1 and report["substeps"] == steps
    assert report["precision"] == "float32" and report["buffer_bytes"] == source.size * 12 + 64


def test_insulated_fourier_flux_at_corner_and_combined_cfl(hardware):
    q = initial()
    q[..., 0] = 1.
    q[..., 1:4] = 0.
    q[..., 4] = 300. * 287.05 / .4
    q[0, 0, 0, 4] = 330. * 287.05 / .4
    adiabatic = advance(q, substeps=1, conductivity=0.)
    conducting = advance(q, substeps=1, conductivity=10_000.)
    factor = sum(1/d**2 for d in (.21, .18, .25))
    # One neighbor per axis is cooler. The other face is an insulated wall.
    loss = 3e-5 * 10_000. * 30. * factor
    assert adiabatic[0, 0, 0, 4]-conducting[0, 0, 0, 4] == pytest.approx(loss, abs=.1)
    c = np.sqrt(1.4*287.05*330.)
    bound = 3e-5 * (c*sum(1/d for d in (.21, .18, .25)) + 2*10_000.*.4/287.05*factor)
    assert gas_compute.last_dispatch()["max_cfl"] == pytest.approx(bound, rel=2e-6)
    with pytest.raises(ValueError, match="CFL"):
        advance(q, substeps=1, conductivity=1.e6)


@pytest.mark.parametrize("index,value", [(0, -1.), (0, 0.), (4, -2.), (2, np.nan), (4, np.inf)])
def test_device_rejects_invalid_cell_without_modifying_source(hardware, index, value):
    source = initial()
    source[-1, -1, -1, index] = value
    original = source.copy()
    with pytest.raises(ValueError):
        advance(source)
    np.testing.assert_array_equal(source, original)
    assert not gas_compute.last_dispatch()["succeeded"]


def test_cfl_is_checked_on_later_substeps_and_failure_is_atomic(hardware):
    q = np.zeros((3, 3, 25, 5))
    q[..., 0] = 1.
    q[..., 4] = 250_000.
    q[..., :12, 4] *= 10.
    args = dict(dt=.998/(3*np.sqrt(1.4e6)), spacing=(1., 1., 1.), conductivity=0.)
    expected = advance(q, substeps=1, **args)
    assert gas_compute.last_dispatch()["max_cfl"] < 1.
    original = q.copy()
    with pytest.raises(ValueError, match="CFL"):
        advance(q, substeps=8, **args)
    assert gas_compute.last_dispatch()["max_cfl"] > 1.
    np.testing.assert_array_equal(q, original)
    np.testing.assert_array_equal(advance(q, substeps=1, **args), expected)


def test_dispatch_sessions_keep_independent_state_and_telemetry(hardware):
    def run(steps):
        result = advance(initial()*steps, substeps=steps)
        return result, gas_compute.last_dispatch()["substeps"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(run, (1, 4)))
    for steps, (result, observed) in zip((1, 4), runs):
        assert steps == observed
        np.testing.assert_array_equal(result, run(steps)[0])


def test_reused_storage_replaces_grid_constants_and_statistics(hardware):
    source = initial()
    expected = advance(source, substeps=2, dt=1e-6)
    expected_peak = gas_compute.last_dispatch()["max_cfl"]
    # Same count, different axes, strides, constants, boundary and final buffer.
    other = np.ascontiguousarray(source.transpose(1, 2, 0, 3)) * 2.
    other[..., 4] *= 1.25
    widths = (.27, .32, .22)
    actual = advance(other, substeps=3, dt=4e-5, boundary="periodic",
                     gamma=1.3, gas_constant=298., conductivity=13., spacing=widths)
    assert gas_compute.last_dispatch()["max_cfl"] > expected_peak
    ref = other
    for _ in range(3):
        ref = _gas_step(ref, 4e-5, widths, 1.3, 298., 13., False)
    scale = np.maximum(1., np.max(np.abs(ref), axis=(0, 1, 2)))
    assert np.max(np.abs(ref-actual)/scale) < 1e-5
    np.testing.assert_array_equal(advance(source, substeps=2, dt=1e-6), expected)
    assert gas_compute.last_dispatch()["max_cfl"] == expected_peak


def test_grid_resize_large_transient_and_release(hardware):
    q = initial()
    expected = advance(q)
    for n in (8, 32, 33, 8):
        # 32 cubed fits the 2 MiB budget, 33 cubed uses transient buffers.
        uniform = np.empty((n, n, n, 5), dtype=np.float64)
        uniform[...] = (1., 0., 0., 0., 250000.)
        np.testing.assert_array_equal(advance(uniform, substeps=2), uniform)
    np.testing.assert_array_equal(advance(q), expected)
    gas_compute.release()
    gas_compute.release()
    assert gas_compute.last_dispatch() == {}
    np.testing.assert_array_equal(advance(q), expected)
    assert gas_compute.last_dispatch()["adapter"] == hardware
