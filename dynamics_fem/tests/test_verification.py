"""Verification against analytical solutions. Run: pytest -q tests"""
import math
import os

import numpy as np
import pytest

from dynfem.elements import SimplexElement, tet_rule, tri_rule
from dynfem.run import run

HERE = os.path.dirname(os.path.abspath(__file__))
STEP = os.path.join(HERE, "..", "examples", "cantilever", "cantilever.step")

# 100 x 10 x 10 mm steel bar
E, NU, RHO = 210e9, 0.3, 7850.0
L, B = 0.1, 0.01
I = B ** 4 / 12
A = B * B
P = 100.0
DELTA_EB = P * L ** 3 / (3 * E * I)                              # 0.1905 mm
F1_EB = 1.875104 ** 2 / (2 * math.pi) * math.sqrt(E * I / (RHO * A * L ** 4))   # 835.3 Hz


def base_cfg(tmp_path, **analysis):
    return {
        "_base_dir": str(tmp_path),
        "geometry": {"step_file": STEP, "unit": "mm"},
        "mesh": {"size": 5.0, "order": 2},
        "materials": [{"name": "steel", "E": E, "nu": NU, "density": RHO, "yield_strength": 250e6}],
        "constraints": [{"name": "root", "type": "fixed", "where": {"plane": {"axis": "x", "value": "min"}}}],
        "loads": [{"name": "tip", "type": "force", "where": {"plane": {"axis": "x", "value": "max"}},
                   "vector": [0, 0, -P], "time": {"type": "step"}}],
        "damping": {"type": "none"},
        "analysis": analysis,
        "probes": [{"name": "tip", "point": [100, 5, 5]}],
        "output": {"dir": str(tmp_path / "out"), "vtk": False, "plots": False, "animation": False},
    }


# --------------------------------------------------------------------------
# element level
# --------------------------------------------------------------------------
@pytest.mark.parametrize("deg", [1, 2, 3, 4, 5])
def test_tet_quadrature_exact(deg):
    q, w = tet_rule(deg)
    for a in range(deg + 1):
        for b in range(deg + 1 - a):
            for c in range(deg + 1 - a - b):
                exact = math.factorial(a) * math.factorial(b) * math.factorial(c) / math.factorial(a + b + c + 3)
                num = np.sum(w * q[:, 0] ** a * q[:, 1] ** b * q[:, 2] ** c)
                assert num == pytest.approx(exact, rel=1e-12, abs=1e-15)


@pytest.mark.parametrize("deg", [1, 2, 3, 4])
def test_tri_quadrature_exact(deg):
    q, w = tri_rule(deg)
    for a in range(deg + 1):
        for b in range(deg + 1 - a):
            exact = math.factorial(a) * math.factorial(b) / math.factorial(a + b + 2)
            assert np.sum(w * q[:, 0] ** a * q[:, 1] ** b) == pytest.approx(exact, rel=1e-12)


def test_tet10_shape_functions():
    loc = [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, .5, 0, 0, .5, .5, 0, 0, .5, 0, 0, 0, .5, 0, .5, .5, .5, 0, .5]
    el = SimplexElement(3, loc)
    assert el.order == 2
    np.testing.assert_allclose(el.N(el.local), np.eye(10), atol=1e-14)   # Kronecker delta
    x = np.random.default_rng(0).dirichlet([1, 1, 1, 1], 20)[:, 1:]
    np.testing.assert_allclose(el.N(x).sum(axis=1), 1.0)
    np.testing.assert_allclose(el.dN(x).sum(axis=1), 0.0, atol=1e-13)
    assert el.vtk_permutation()[:4] == [0, 1, 2, 3]


# --------------------------------------------------------------------------
# cantilever beam
# --------------------------------------------------------------------------
def test_static_and_modal(tmp_path):
    cfg = base_cfg(tmp_path, static=True, modal={"n_modes": 6})
    cfg["mesh"]["size"] = 2.5
    S = run(cfg, quiet=True)
    assert S["mass_kg"] == pytest.approx(RHO * L * A, rel=1e-6)
    # beam theory (shear adds ~0.8%, clamped Poisson effect stiffens slightly)
    assert S["static"]["max_displacement"] * 1e-3 == pytest.approx(DELTA_EB, rel=0.015)
    # bending stress at the root sigma = M c / I (stress concentration at clamp corners raises the peak)
    sigma_root = P * L * (B / 2) / I
    assert S["static"]["max_von_mises_MPa"] * 1e6 > 0.9 * sigma_root
    # reaction balances the applied load
    assert S["static"]["reactions_N"]["root"][2] == pytest.approx(P, rel=1e-6)
    f = S["modal"]["frequencies_Hz"]
    assert f[0] == pytest.approx(F1_EB, rel=0.015)
    assert f[1] == pytest.approx(f[0], rel=1e-3)      # square section: degenerate pair
    assert S["static"]["safety_factor"]["steel"]["safety_factor"] == pytest.approx(
        250 / S["static"]["max_von_mises_MPa"], rel=1e-9)


def test_free_free_rigid_modes(tmp_path):
    cfg = base_cfg(tmp_path, modal={"n_modes": 8})
    cfg["constraints"] = []
    S = run(cfg, quiet=True)
    f = np.array(S["modal"]["frequencies_Hz"])
    assert np.all(f[:6] < 1.0)                 # six rigid-body modes
    assert f[6] > 1000.0                       # first free-free bending mode (~5.3 kHz)


def test_direct_vs_modal_transient_step(tmp_path):
    common = dict(end_time=0.0015, time_step=5e-6, output_frames=5)
    d = run(base_cfg(tmp_path / "d", static=True, modal={"n_modes": 30},
                     transient={"method": "direct", **common}), quiet=True)
    m = run(base_cfg(tmp_path / "m", modal={"n_modes": 30}, transient={"method": "modal", **common}), quiet=True)
    td = np.genfromtxt(tmp_path / "d" / "out" / "time_history.csv", delimiter=",", names=True)
    tm = np.genfromtxt(tmp_path / "m" / "out" / "time_history.csv", delimiter=",", names=True)
    uz_d, uz_m = td["tip_uz_mm"], tm["tip_uz_mm"]
    assert np.max(np.abs(uz_d - uz_m)) < 0.03 * np.max(np.abs(uz_d))
    # undamped suddenly applied load: peak ~ 2 x static (first mode carries ~97% of the tip deflection)
    daf = d["transient"]["dynamic_amplification_disp"]
    assert 1.85 < daf < 2.05
    # first peak at half the first natural period
    t_peak = td["time_s"][np.argmin(uz_d[td["time_s"] < 1.0 / F1_EB])]
    assert t_peak == pytest.approx(0.5 / d["modal"]["frequencies_Hz"][0], rel=0.05)
    # reaction force oscillates around the applied load: its mean over one natural period is P
    rz = td["reaction_root_Fz_N"]
    one_period = td["time_s"] <= 1.0 / d["modal"]["frequencies_Hz"][0]
    assert np.mean(rz[one_period]) == pytest.approx(P, rel=0.05)


@pytest.mark.parametrize("method", ["modal", "direct"])
def test_modal_damping_decay(tmp_path, method):
    zeta = 0.03
    cfg = base_cfg(tmp_path, modal={"n_modes": 10},
                   transient={"method": method, "end_time": 0.01, "time_step": 1e-5, "output_frames": 2})
    cfg["damping"] = {"type": "modal", "ratio": zeta}
    cfg["loads"][0]["time"] = {"type": "half_sine", "duration": 2e-4}
    S = run(cfg, quiet=True)
    th = np.genfromtxt(tmp_path / "out" / "time_history.csv", delimiter=",", names=True)
    t, u = th["time_s"], th["tip_uz_mm"]
    sel = t > 1e-3
    t, u = t[sel], u[sel]
    pk = [i for i in range(1, len(u) - 1) if u[i] > u[i - 1] and u[i] >= u[i + 1] and u[i] > 0]
    peaks = u[pk]
    n = 4
    delta = np.log(peaks[0] / peaks[n]) / n
    zeta_est = delta / math.sqrt(4 * math.pi ** 2 + delta ** 2)
    assert zeta_est == pytest.approx(zeta, rel=0.1)


def test_harmonic_low_frequency_is_static(tmp_path):
    cfg = base_cfg(tmp_path, static=True, harmonic={"frequencies": [1.0, 2.0], "method": "direct"})
    cfg["damping"] = {"type": "rayleigh", "alpha": 1.0, "beta": 1e-7}
    S = run(cfg, quiet=True)
    assert S["harmonic"]["peak_disp_amplitude"] == pytest.approx(S["static"]["max_displacement"], rel=1e-3)
    cfg = base_cfg(tmp_path / "m", static=True, modal={"n_modes": 40}, harmonic={"frequencies": [1.0, 2.0]})
    cfg["damping"] = {"type": "modal", "ratio": 0.02}
    S2 = run(cfg, quiet=True)
    assert S2["harmonic"]["peak_disp_amplitude"] == pytest.approx(S2["static"]["max_displacement"], rel=0.03)


def test_harmonic_direct_matches_modal_with_modal_damping(tmp_path):
    h = {"freq_range": [700, 950], "n_points": 6, "include_modes": False}
    runs = {}
    for meth in ("direct", "modal"):
        cfg = base_cfg(tmp_path / meth, modal={"n_modes": 40}, harmonic={**h, "method": meth})
        cfg["damping"] = {"type": "modal", "ratio": 0.02}
        runs[meth] = np.genfromtxt(tmp_path / meth / "out" / "frequency_response.csv", delimiter=",", names=True) \
            if run(cfg, quiet=True) else None
    np.testing.assert_allclose(runs["direct"]["tip_uz_amp_mm"], runs["modal"]["tip_uz_amp_mm"], rtol=0.02)


def test_harmonic_resonance_peak(tmp_path):
    cfg = base_cfg(tmp_path, modal={"n_modes": 10}, harmonic={"freq_range": [500, 1200], "n_points": 50})
    cfg["damping"] = {"type": "modal", "ratio": 0.02}
    S = run(cfg, quiet=True)
    assert S["harmonic"]["peak_freq_Hz"] == pytest.approx(S["modal"]["frequencies_Hz"][0], rel=0.01)


# --------------------------------------------------------------------------
# loads
# --------------------------------------------------------------------------
def test_pressure_moment_and_body_loads(tmp_path):
    from dynfem.assembly import assemble, material_arrays
    from dynfem.geometry import build_mesh
    from dynfem.loads import build_loads

    mesh = build_mesh(STEP, 0.004, 2)
    Em, num, rho = material_arrays(mesh, [{"E": E, "nu": NU, "density": RHO}])
    K, M = assemble(mesh, Em, num, rho)
    specs = [
        {"name": "p", "type": "pressure", "value": 1e6, "where": {"plane": {"axis": "x", "value": "max"}}},
        {"name": "p_top", "type": "pressure", "value": 2e5, "where": {"surfaces": [6]}},
        {"name": "m", "type": "moment", "vector": [3.0, 0, 0], "where": {"plane": {"axis": "x", "value": "max"}}},
        {"name": "g", "type": "acceleration", "vector": [0, 0, -9.81]},
    ]
    loads = {ld.name: ld for ld in build_loads(mesh, M, specs, 1e-3, str(tmp_path))}
    R = lambda ld: ld.vector.reshape(-1, 3).sum(axis=0)
    # 1 MPa on the 10x10 mm end face pushes in -x with 100 N
    np.testing.assert_allclose(R(loads["p"]), [-100.0, 0, 0], atol=1e-8)
    # 0.2 MPa on the 100x10 mm top face (z=10) pushes down with 200 N
    np.testing.assert_allclose(R(loads["p_top"]), [0, 0, -200.0], atol=1e-8)
    # pure torque: zero net force, moment about any point = 3 N m about x
    Fm = loads["m"].vector.reshape(-1, 3)
    np.testing.assert_allclose(Fm.sum(axis=0), 0, atol=1e-9)
    mom = np.cross(mesh.nodes, Fm).sum(axis=0)
    np.testing.assert_allclose(mom, [3.0, 0, 0], atol=1e-9)
    # gravity: total weight
    np.testing.assert_allclose(R(loads["g"]), [0, 0, -9.81 * RHO * L * A], rtol=1e-9, atol=1e-12)


def test_base_acceleration_reaction(tmp_path):
    a_g = 50.0
    cfg = base_cfg(tmp_path, modal={"n_modes": 6},
                   transient={"method": "direct", "end_time": 0.02, "time_step": 1e-4, "output_frames": 2})
    cfg["loads"] = [{"name": "shake", "type": "base_acceleration", "vector": [0, 0, a_g],
                     "time": {"type": "ramp", "t0": 0.0, "t1": 0.015}}]
    cfg["damping"] = {"type": "modal", "ratio": 0.05}
    run(cfg, quiet=True)
    th = np.genfromtxt(tmp_path / "out" / "time_history.csv", delimiter=",", names=True)
    # quasi-static: support must push the whole mass with m * a_g
    assert th["reaction_root_Fz_N"][-1] == pytest.approx(RHO * L * A * a_g, rel=0.02)


def test_bad_selector_message(tmp_path):
    cfg = base_cfg(tmp_path, static=True)
    cfg["constraints"][0]["where"] = {"surfaces": [99]}
    with pytest.raises(ValueError, match="존재하지 않는 면"):
        run(cfg, quiet=True)
