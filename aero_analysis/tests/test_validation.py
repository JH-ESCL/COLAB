"""검증 테스트:  python -m pytest tests -q   (또는 python tests/test_validation.py)

1. 영향계수(입체각, ∫1/r dS) 수식 = 수치 적분
2. ISA 표준대기 값
3. 구 주위 퍼텐셜 유동: Cp = 1 - 9/4 sin²θ, 합력 0 (달랑베르)
4. NACA0012 직사각형 날개 AR=6, α=5°: 양력선/양력면 이론 CL ≈ 0.37~0.40
5. M=8 구, 수정 Newton법: CD = Cp_max / 2
6. 지면 효과(영상법) = 거울상 구 2개를 직접 푼 결과
7. Ahmed body (경사 25°, 지면·후면 압력 모델): 풍동 CD ≈ 0.285 근처
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
EX = os.path.join(ROOT, "examples")

from aero import atmosphere, newtonian                      # noqa: E402
from aero.config import freestream_dir, load_config         # noqa: E402
from aero.geometry import load_step                         # noqa: E402
from aero.panel import PanelSolver, influence, trefftz      # noqa: E402

QUIET = lambda *a, **k: None                                # noqa: E731


def test_influence_quadrature():
    v = np.array([[[0, 0, 0], [1, 0, 0], [0.3, 0.8, 0]]], float)
    n = np.array([[0, 0, 1.0]])
    nq = 800
    s = (np.arange(nq) + 0.5) / nq
    u, w = np.meshgrid(s, s)
    keep = u + w < 1
    Q = v[0, 0] + np.outer(u[keep], v[0, 1]) + np.outer(w[keep], v[0, 2])
    dA = 0.4 / keep.sum()
    for P in ([0.3, 0.3, 0.5], [2, 1, -0.7], [-0.5, 0.2, 0.0]):
        P = np.array(P, float)
        r = np.linalg.norm(P - Q, axis=1)
        S_ref = (1 / r).sum() * dA
        O_ref = ((P - Q) @ n[0] / r**3).sum() * dA
        om, S = influence(P[None], v, n)
        assert abs(S[0, 0] - S_ref) < 2e-3 * abs(S_ref)
        assert abs(om[0, 0] - O_ref) < 2e-3 * max(abs(O_ref), 1e-2)


def test_isa():
    T, p, rho = atmosphere.isa(0.0)
    assert abs(T - 288.15) < 1e-9 and abs(p - 101325) < 1e-6 and abs(rho - 1.225) < 1e-3
    T, p, _ = atmosphere.isa(11000 * 6356766 / (6356766 - 11000))   # 지오퍼텐셜 11 km
    assert abs(T - 216.65) < 1e-3 and abs(p - 22632.1) < 1.0


def _solver(step, **mesh):
    cfg = load_config({"geometry": {"step_file": os.path.join(EX, step), "mesh": mesh},
                       "flow": {"mach": 1e-4}})
    m = load_step(cfg["geometry"], QUIET)
    return m, PanelSolver(m, cfg, QUIET)


def test_sphere_potential_flow():
    m, s = _solver("sphere.step", size_max=0.06, curvature_points=0, max_panels=3000)
    V, cp, _ = s.solve(np.array([1.0, 0, 0]))
    th = np.arccos(np.clip(-m.centroid[:, 0] / np.linalg.norm(m.centroid, axis=1), -1, 1))
    exact = 1 - 2.25 * np.sin(th) ** 2
    rms = np.sqrt(np.mean((cp - exact) ** 2))
    F = -(cp[:, None] * m.normal * m.area[:, None]).sum(0) / m.area.sum()
    print(f"sphere: N={m.n} Cp RMS err={rms:.4f}, |F|/A={np.linalg.norm(F):.2e}")
    assert rms < 0.02
    assert np.linalg.norm(F) < 1e-3


def test_rectangular_wing_lift():
    m, s = _solver("wing.step", curvature_points=16, max_panels=4000)
    a = 5.0
    v = freestream_dir(a, 0)
    V, cp, mu = s.solve(v)
    F = -(cp[:, None] * m.normal * m.area[:, None]).sum(0)
    eL = np.array([-np.sin(np.radians(a)), 0, np.cos(np.radians(a))])
    CL = F @ eL / 6.0
    Di, Lt = trefftz(m, s.wA, s.wB, s.wT, mu, v, s.last_wdir)
    e = (Lt / 6) ** 2 / (np.pi * 6 * Di / 6)
    print(f"wing AR6: N={m.n} CL={CL:.4f}, CL_Trefftz={Lt / 6:.4f}, e={e:.3f}")
    assert 0.35 < CL < 0.44
    assert abs(Lt / 6 - CL) < 0.08 * CL
    assert 0.85 < e < 1.15


def test_newtonian_sphere():
    cfg = load_config({"geometry": {"step_file": os.path.join(EX, "sphere.step"),
                                    "mesh": {"size_max": 0.04, "curvature_points": 30}},
                       "flow": {"mach": 8.0}})
    m = load_step(cfg["geometry"], QUIET)
    _, cp, cpm = newtonian.solve(m, np.array([1.0, 0, 0]), 8.0)
    CD = (-(cp[:, None] * m.normal * m.area[:, None]).sum(0))[0] / (np.pi * 0.25)
    print(f"Newtonian sphere M=8: CD={CD:.4f} (theory {cpm / 2:.4f})")
    assert abs(CD - cpm / 2) < 0.01 * cpm / 2


def _sphere_step(path, centers, r=0.5):
    import gmsh
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("s")
    for c in centers:
        gmsh.model.occ.addSphere(*c, r)
    gmsh.model.occ.synchronize()
    gmsh.write(path)
    gmsh.finalize()


def test_ground_image():
    """지면(z=0) 위 구 = 자유 공간의 거울상 구 2개 (같은 힘, 같은 Cp)."""
    import tempfile
    d = tempfile.mkdtemp()
    one, two = os.path.join(d, "one.step"), os.path.join(d, "two.step")
    _sphere_step(one, [(0, 0, 0.75)])
    _sphere_step(two, [(0, 0, 0.75), (0, 0, -0.75)])
    F = []
    for step, ground in ((one, True), (two, False)):
        cfg = load_config({"geometry": {"step_file": step, "fuse": False,
                                        "mesh": {"size_max": 0.08, "curvature_points": 0, "max_panels": 4000}},
                           "flow": {"mach": 1e-4}, "analysis": {"ground": {"enabled": ground, "z": 0.0}}})
        m = load_step(cfg["geometry"], QUIET)
        _, cp, _ = PanelSolver(m, cfg, QUIET).solve(np.array([1.0, 0, 0]))
        up = m.centroid[:, 2] > 0
        F.append(-(cp[up, None] * m.normal[up] * m.area[up, None]).sum(0) / (np.pi * 0.25))
    print(f"ground image: CZ={F[0][2]:.4f}, mirror pair CZ={F[1][2]:.4f}, CX={F[0][0]:.4f}")
    assert F[0][2] < -0.05                          # 지면 쪽으로 끌림
    assert abs(F[0][2] - F[1][2]) < 0.05 * abs(F[1][2])
    assert abs(F[0][0]) < 0.01


def test_ahmed_body():
    from aero.solver import run_analysis
    import tempfile
    cfg = load_config(os.path.join(EX, "ahmed_body.yaml"))
    cfg["output"].update(dir=tempfile.mkdtemp(), save_figures=False, save_panels_csv=False)
    res = run_analysis(cfg, QUIET, make_plots=False)
    CD = res.cases[0]["coef"]["total"]["CD"]
    print(f"Ahmed body 25°: CD={CD:.3f} (wind tunnel ~0.285)")
    assert 0.24 < CD < 0.36


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
