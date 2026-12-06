"""Rigid multibody (MBD) verification against analytical solutions. Run: pytest -q tests"""
import math
import os

import numpy as np
import pytest
from scipy.special import ellipk

from dynfem.mbd.expr import Expression
from dynfem.mbd.run import run_mbd

HERE = os.path.dirname(os.path.abspath(__file__))
EX = os.path.join(HERE, "..", "examples")
G = 9806.65   # mm/s^2


def cfg(tmp_path, **kw):
    c = {"_base_dir": str(tmp_path), "model": {"name": "t", "gravity": [0, 0, -G]},
         "output": {"dir": str(tmp_path / "out"), "plots": False, "animation": False, "vtk": False}}
    c.update(kw)
    return c


def zero_crossings(t, x):
    return np.array([t[i] - x[i] * (t[i + 1] - t[i]) / (x[i + 1] - x[i])
                     for i in range(len(x) - 1) if x[i] < 0 <= x[i + 1]])


# --------------------------------------------------------------------------
def test_expressions():
    assert Expression("30d").value() == pytest.approx(math.radians(30))
    f, f1, f2 = Expression("STEP(time, 0, 0, 1, 10)").jet(0.5)
    assert (f, f1, f2) == pytest.approx((5.0, 15.0, 0.0))
    f, f1, f2 = Expression("HAVSIN(time, 0, 0, 2, 4)").jet(1.0)
    assert (f, f1, f2) == pytest.approx((2.0, math.pi, 0.0))
    f, f1, f2 = Expression("sin(2*pi*time)^2").jet(0.125)
    w = 2 * math.pi
    assert f1 == pytest.approx(w * math.sin(2 * w * 0.125))
    assert f2 == pytest.approx(2 * w * w * math.cos(2 * w * 0.125))
    with pytest.raises(ValueError):
        Expression("__import__('os')")
    with pytest.raises(ValueError):
        Expression("time.real")


def test_simple_pendulum_period_and_reaction(tmp_path):
    th0 = 30.0
    S, rec = run_mbd(cfg(tmp_path, parts=[{"name": "bob", "mass": 1.0, "cm": [0, 0, -1000]}],
                         joints=[{"name": "pin", "type": "revolute", "i": "bob", "location": [0, 0, 0],
                                  "axis": [0, 1, 0], "initial_angle": th0}],
                         analysis={"dynamic": {"end_time": 4.2, "steps": 420}}), quiet=True)
    assert S["verify"]["dof"] == 1
    T = np.diff(zero_crossings(rec.t, rec.data["bob.x_mm"])).mean()
    T_exact = 4 * math.sqrt(1.0 / 9.80665) * ellipk(math.sin(math.radians(th0) / 2) ** 2)
    assert T == pytest.approx(T_exact, rel=1e-5)
    # pin force at the bottom: m g (3 - 2 cos th0)
    assert rec.data["pin.F_mag_N"].max() == pytest.approx(9.80665 * (3 - 2 * math.cos(math.radians(th0))), rel=1e-4)
    assert np.ptp(rec.data["energy.total_J"]) < 1e-5


def test_physical_pendulum_from_step(tmp_path):
    """100x10x10 mm steel bar from STEP pivoting about its end (y axis)."""
    step = os.path.join(EX, "cantilever", "cantilever.step")
    S, rec = run_mbd(cfg(tmp_path, geometry={"step_file": step},
                         parts=[{"name": "bar", "volumes": [1], "material": "steel"}],
                         joints=[{"name": "pin", "type": "revolute", "i": "bar", "location": [0, 5, 5],
                                  "axis": [0, 1, 0]}],
                         analysis={"dynamic": {"end_time": 1.5, "steps": 600}}), quiet=True)
    m = 7850 * 0.1 * 0.01 * 0.01  # kg
    p = S["parts"][0]
    assert p["mass_kg"] == pytest.approx(m, rel=1e-9)
    assert p["cm"] == pytest.approx([50, 5, 5], abs=1e-9)
    assert np.diag(p["inertia_kg_len2"]) == pytest.approx([m * 200 / 12, m * (1e4 + 100) / 12, m * (1e4 + 100) / 12], rel=1e-9)
    # released horizontally: compound pendulum with 90 deg amplitude
    I_O = m * (0.1 ** 2 + 0.01 ** 2) / 12 + m * 0.05 ** 2
    Leq = I_O / (m * 0.05)
    T_exact = 4 * math.sqrt(Leq / 9.80665) * ellipk(math.sin(math.pi / 4) ** 2)
    T = np.diff(zero_crossings(rec.t, rec.data["pin.ang_vel_deg/s"])).mean()
    assert T == pytest.approx(T_exact, rel=1e-4)


def test_slider_crank_kinematics_and_power(tmp_path):
    import yaml

    c = yaml.safe_load(open(os.path.join(EX, "mbd_slider_crank", "slider_crank.yaml"), encoding="utf-8"))
    c["_base_dir"] = os.path.join(EX, "mbd_slider_crank")
    c["forces"] = []                                   # conservative: no spring damping / gas load
    c["analysis"] = {"dynamic": {"end_time": 0.5, "steps": 200}}
    c["output"] = {"dir": str(tmp_path / "out"), "plots": False, "animation": False, "vtk": False}
    S, rec = run_mbd(c, quiet=True)
    v = S["verify"]
    assert v["dof"] == 0 and v["gruebler"] == -3 and sum(len(r["equations"]) for r in v["redundant"]) == 3
    t = rec.t
    th = math.pi / 2 + 4 * math.pi * t
    x = 50 * np.cos(th) + np.sqrt(150 ** 2 - (50 * np.sin(th)) ** 2)
    assert np.max(np.abs(rec.data["slider.x_mm"] - x)) < 1e-3
    # crank pin centripetal acceleration r w^2
    a = np.hypot(rec.data["crank_pin_pt.ax_mm/s2"], rec.data["crank_pin_pt.ay_mm/s2"])
    assert a == pytest.approx(50 * (4 * math.pi) ** 2, rel=1e-4)
    # motor work = change of mechanical energy (no dissipation)
    P = rec.data["drive.power_W"]
    W = np.sum(0.5 * (P[1:] + P[:-1]) * np.diff(t))
    dE = rec.data["energy.total_J"][-1] - rec.data["energy.total_J"][0]
    assert W == pytest.approx(dE, abs=2e-3 * np.max(np.abs(rec.data["energy.kinetic_J"])) + 1e-6)
    # instantaneous check: P = dE/dt
    dEdt = np.gradient(rec.data["energy.total_J"], t)
    assert np.max(np.abs(dEdt[5:-5] - P[5:-5])) < 0.02 * np.max(np.abs(P))


def test_spring_mass_frequency_and_static(tmp_path):
    m, k = 2.0, 5.0      # kg, N/mm -> w = sqrt(5000/2) = 50 rad/s
    base = dict(parts=[{"name": "block", "mass": m, "cm": [0, 0, 0], "inertia": [100, 100, 100]}],
                joints=[{"name": "guide", "type": "translational", "i": "block", "location": [0, 0, 0],
                         "axis": [0, 0, 1]}],
                forces=[{"name": "k", "type": "spring", "i": "block", "j": "ground", "i_point": [0, 0, 0],
                         "j_point": [0, 0, 100], "k": k, "free_length": 100}])
    S, rec = run_mbd(cfg(tmp_path / "s", **base, analysis={"static": True}), quiet=True)
    z_static = -m * 9.80665 / k      # mm
    assert S["static"]["parts"]["block"][2] == pytest.approx(z_static, rel=1e-6)
    assert S["static"]["reactions"]["guide"]["F_N"] == pytest.approx([0, 0, 0], abs=1e-6)
    S, rec = run_mbd(cfg(tmp_path / "d", **base, analysis={"dynamic": {"end_time": 1.0, "steps": 500}}), quiet=True)
    z = rec.data["block.z_mm"] - z_static
    T = np.diff(zero_crossings(rec.t, z)).mean()
    assert T == pytest.approx(2 * math.pi / 50.0, rel=1e-4)
    assert rec.data["block.z_mm"].min() == pytest.approx(2 * z_static, rel=1e-4)   # released at free length
    assert S["verify"]["dof"] == 1


def test_torque_free_tumbling_conserves_energy_and_momentum(tmp_path):
    J = np.array([100.0, 200.0, 300.0])          # kg mm^2
    w0 = np.array([1.0, 360.0, 1.0])            # deg/s, near the unstable intermediate axis
    c = cfg(tmp_path, parts=[{"name": "body", "mass": 1.0, "cm": [0, 0, 0], "inertia": J.tolist(),
                              "initial_angular_velocity": w0.tolist()}],
            analysis={"dynamic": {"end_time": 10.0, "steps": 500, "integrator": "DOP853", "rtol": 1e-10, "atol": 1e-12}})
    c["model"]["gravity"] = [0, 0, 0]
    S, rec = run_mbd(c, quiet=True)
    from dynfem.mbd.rigid import quat_to_mat
    H, wb = [], []
    for y in rec.Y:
        A = quat_to_mat(y[3:7] / np.linalg.norm(y[3:7]))
        H.append(A @ np.diag(J) @ A.T @ y[10:13])
        wb.append(A.T @ y[10:13])                       # body-frame angular velocity
    H = np.array(H)
    assert np.ptp(np.linalg.norm(H, axis=1)) / np.linalg.norm(H[0]) < 1e-6
    assert np.ptp(H, axis=0) == pytest.approx(0, abs=1e-6 * np.linalg.norm(H[0]))
    ke = rec.data["energy.kinetic_J"]
    assert np.ptp(ke) / ke[0] < 1e-6
    # intermediate-axis instability (tennis-racket effect): body y component changes sign
    assert np.array(wb)[:, 1].min() < 0


def test_free_fall_and_projectile(tmp_path):
    S, rec = run_mbd(cfg(tmp_path, parts=[{"name": "p", "mass": 1.0, "cm": [0, 0, 0], "initial_velocity": [100, 0, 500]}],
                         analysis={"dynamic": {"end_time": 0.2, "steps": 20}}), quiet=True)
    t = rec.t
    np.testing.assert_allclose(rec.data["p.x_mm"], 100 * t, rtol=1e-5, atol=1e-6)
    np.testing.assert_allclose(rec.data["p.z_mm"], 500 * t - 0.5 * G * t ** 2, rtol=1e-5, atol=1e-6)
    assert S["verify"]["dof"] == 6


def test_sliding_ball_rolls_at_five_sevenths(tmp_path):
    R = 20.0
    c = cfg(tmp_path, parts=[{"name": "ball", "mass": 0.3, "cm": [0, 0, R], "inertia": [0.4 * 0.3 * R * R] * 3,
                              "initial_velocity": [700, 0, 0]}],
            forces=[{"name": "floor", "type": "contact", "sphere": {"part": "ball", "center": [0, 0, R], "radius": R},
                     "plane": {"part": "ground", "point": [0, 0, 0], "normal": [0, 0, 1]},
                     "stiffness": 1e5, "exponent": 1.5, "damping": 0.5, "penetration": 0.01,
                     "mu_static": 0.3, "mu_dynamic": 0.2, "v_static": 0.5, "v_dynamic": 5.0}],
            analysis={"dynamic": {"end_time": 0.4, "steps": 200}})
    S, rec = run_mbd(c, quiet=True)
    assert rec.data["ball.vx_mm/s"][-1] == pytest.approx(500.0, rel=2e-3)    # 5/7 * 700
    wy = np.radians(rec.data["ball.wy_deg/s"][-1])
    assert R * wy == pytest.approx(rec.data["ball.vx_mm/s"][-1], rel=2e-3)   # rolling without slip
    # resting penetration (m g / k)^(1/e)
    pen = rec.data["floor.penetration"][-1]
    assert pen == pytest.approx((0.3 * 9.80665 / 1e5) ** (1 / 1.5), rel=1e-2)


def test_torsion_spring_and_joint_initial_velocity(tmp_path):
    Jz = 500.0                     # kg mm^2
    kt = 10.0                      # N mm / deg
    c = cfg(tmp_path, parts=[{"name": "rotor", "mass": 1.0, "cm": [0, 0, 0], "inertia": [500, 500, Jz]}],
            joints=[{"name": "axle", "type": "revolute", "i": "rotor", "location": [0, 0, 0], "axis": [0, 0, 1],
                     "initial_velocity": 90.0}],
            forces=[{"name": "ts", "type": "torsion_spring", "i": "rotor", "j": "ground", "location": [0, 0, 0],
                     "axis": [0, 0, 1], "kt": kt}],
            analysis={"dynamic": {"end_time": 0.6, "steps": 300}})
    S, rec = run_mbd(c, quiet=True)
    assert rec.data["axle.ang_vel_deg/s"][0] == pytest.approx(90.0, rel=1e-9)
    w = math.sqrt((kt * 1e-3 * 180 / math.pi) / (Jz * 1e-6))       # rad/s
    T = np.diff(zero_crossings(rec.t, rec.data["axle.ang_vel_deg/s"])).mean()
    assert T == pytest.approx(2 * math.pi / w, rel=1e-4)
    assert np.max(np.abs(rec.data["axle.angle_deg"])) == pytest.approx(math.degrees(math.radians(90) / w), rel=1e-4)


def test_bushing_static_and_dof_counts(tmp_path):
    c = cfg(tmp_path, parts=[{"name": "box", "mass": 3.0, "cm": [0, 0, 0], "inertia": [1000, 1000, 1000]}],
            forces=[{"name": "mount", "type": "bushing", "i": "box", "j": "ground", "location": [0, 0, 0],
                     "K": [100, 100, 50], "C": [1, 1, 1], "KT": [1e4, 1e4, 1e4], "CT": [10, 10, 10]}],
            analysis={"static": True})
    S, _ = run_mbd(c, quiet=True)
    assert S["static"]["parts"]["box"][2] == pytest.approx(-3 * 9.80665 / 50, rel=1e-6)
    for kind, dof in (("spherical", 3), ("universal", 2), ("cylindrical", 2), ("planar", 3), ("fixed", 0),
                      ("inplane", 5), ("inline", 4), ("perpendicular", 5)):
        j = {"name": "j", "type": kind, "i": "box", "location": [0, 0, 0], "axis": [0, 0, 1]}
        if kind == "universal":
            j.update(axis_i=[1, 0, 0], axis_j=[0, 1, 0])
        S, _ = run_mbd(cfg(tmp_path / kind, parts=c["parts"], joints=[j], analysis={}), quiet=True)
        assert S["verify"]["dof"] == dof, kind


def test_bad_input_messages(tmp_path):
    with pytest.raises(ValueError, match="없는 부품"):
        run_mbd(cfg(tmp_path, parts=[{"name": "a", "mass": 1, "cm": [0, 0, 0]}],
                    joints=[{"type": "revolute", "i": "b", "location": [0, 0, 0]}], analysis={}), quiet=True)
    with pytest.raises(ValueError, match="revolute/cylindrical"):
        run_mbd(cfg(tmp_path, parts=[{"name": "a", "mass": 1, "cm": [0, 0, 0]}],
                    joints=[{"name": "s", "type": "spherical", "i": "a", "location": [0, 0, 0]}],
                    motions=[{"joint": "s", "type": "rotation", "function": "time"}], analysis={}), quiet=True)
