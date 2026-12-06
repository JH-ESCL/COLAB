"""검증 테스트:  python -m pytest tests -q   (또는 python tests/test_validation.py)

1. 영향계수(입체각, ∫1/r dS) 수식 = 수치 적분
2. ISA 표준대기 값
3. 구 주위 퍼텐셜 유동: Cp = 1 - 9/4 sin²θ, 합력 0 (달랑베르)
4. NACA0012 직사각형 날개 AR=6, α=5°: 양력선/양력면 이론 CL ≈ 0.37~0.40
5. M=8 구, 수정 Newton법: CD = Cp_max / 2
6. 지면 효과(영상법) = 거울상 구 2개를 직접 푼 결과
7. Ahmed body (경사 25°, 지면·후면 압력 모델): 풍동 CD ≈ 0.285 근처
8. 형상 방향(orientation)·단위 자동: y 가 위인 파일을 돌려 읽으면 원래 형상과 같음
9. STL 입력: 단위 추정·다시 나누기, 정점 군집화로 패널 수 줄이기
10. 땅에 붙은 물체(바닥면 제거 + 영상법) = 두 배 높이 물체를 자유 공간에서 푼 결과
11. auto 판정: 날개 → 양력 해석, 구 → 후면 압력, 비행선(타원체) → 둘 다 끔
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
    cfg = load_config({"geometry": {"step_file": os.path.join(EX, step), "unit_scale": 1.0, "mesh": mesh},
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
    cfg = load_config({"geometry": {"step_file": os.path.join(EX, "sphere.step"), "unit_scale": 1.0,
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
        cfg = load_config({"geometry": {"step_file": step, "fuse": False, "unit_scale": 1.0,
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


def _gmsh_write(path, build):
    import gmsh
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("t")
    build(gmsh.model.occ)
    gmsh.model.occ.synchronize()
    if path.endswith(".stl"):
        gmsh.option.setNumber("Mesh.MeshSizeMax", 20)
        gmsh.model.mesh.generate(2)
    gmsh.write(path)
    gmsh.finalize()


def _mesh(path, **geo):
    cfg = load_config({"geometry": {"step_file": path, "mesh": {"max_panels": 3000}, **geo},
                       "flow": {"mach": 0.1}})
    return load_step(cfg["geometry"], QUIET), cfg


def test_orientation_and_units():
    import tempfile
    d = tempfile.mkdtemp()
    a, b = os.path.join(d, "a.step"), os.path.join(d, "b.step")
    _gmsh_write(a, lambda o: o.addBox(0, -100, 50, 1000, 200, 300))           # mm: x 앞→뒤, z 위
    # 같은 상자를 파일 좌표 (X, Y, Z) = (-y, z, -x) 로: 위 = +Y, 앞→뒤 = -Z
    _gmsh_write(b, lambda o: o.addBox(-100, 50, -1000, 200, 300, 1000))
    m1, _ = _mesh(a)                                                           # unit_scale auto (mm 헤더)
    m2, _ = _mesh(b, orientation={"forward": "-z", "up": "+y"})
    assert np.allclose(m1.bbox, [[0, -0.1, 0.05], [1.0, 0.1, 0.35]], atol=1e-6)
    assert np.allclose(m2.bbox, m1.bbox, atol=1e-6)
    m3, _ = _mesh(a, orientation={"rotate_deg": [0, 90, 0]})                  # 피치 90°: 중심 기준
    ext = m3.bbox[1] - m3.bbox[0]
    assert np.allclose(ext, [0.3, 0.2, 1.0], atol=1e-6)
    assert np.allclose((m3.bbox[0] + m3.bbox[1]) / 2, (m1.bbox[0] + m1.bbox[1]) / 2, atol=1e-6)


def test_stl_input():
    import tempfile
    from aero.geometry import SurfaceMesh, cluster_decimate
    d = tempfile.mkdtemp()
    p = os.path.join(d, "ball.stl")
    _gmsh_write(p, lambda o: o.addSphere(0, 0, 0, 500))                       # mm 수치, 단위 정보 없음
    m, _ = _mesh(p)
    assert m.open_edges == 0 and m.n <= 3000
    assert abs(m.area.sum() - 4 * np.pi * 0.25) < 0.02 * np.pi              # mm 로 추정 → r = 0.5 m
    n2, t2, f2 = cluster_decimate(m.nodes, m.tris, m.face, 0.15)
    m2 = SurfaceMesh(n2, t2, f2)
    assert m2.n < m.n / 3 and m2.open_edges == 0
    assert abs(m2.volume - 4 / 3 * np.pi * 0.125) < 0.15 * (4 / 3 * np.pi * 0.125)


def test_ground_contact():
    """땅(z=0)에 붙은 상자 = 높이 두 배 상자를 자유 공간에서 푼 것의 위쪽 절반."""
    import tempfile
    from aero.auto import remove_ground_contact
    d = tempfile.mkdtemp()
    one, two = os.path.join(d, "one.step"), os.path.join(d, "two.step")
    _gmsh_write(one, lambda o: o.addBox(0, -500, 0, 1000, 1000, 1500))
    _gmsh_write(two, lambda o: o.addBox(0, -500, -1500, 1000, 1000, 3000))
    F = []
    for path, ground in ((one, True), (two, False)):
        cfg = load_config({"geometry": {"step_file": path, "mesh": {"size_max": 0.12, "curvature_points": 0,
                                                                   "max_panels": 4000}},
                           "flow": {"mach": 1e-3},
                           "analysis": {"ground": {"enabled": ground, "z": "contact"}}})
        m = load_step(cfg["geometry"], QUIET)
        if ground:
            m, z = remove_ground_contact(m, QUIET)
            cfg["analysis"]["ground"]["z"] = z
            assert abs(z) < 1e-9 and m.open_edges > 0
        _, cp, _ = PanelSolver(m, cfg, QUIET).solve(np.array([1.0, 0, 0]))
        up = m.centroid[:, 2] > 0
        front = up & (m.normal[:, 0] < -0.99)
        F.append((cp[front] * m.area[front]).sum() / m.area[front].sum())
    print(f"ground contact: front mean Cp {F[0]:.4f} vs doubled box {F[1]:.4f}")
    assert abs(F[0] - F[1]) < 0.03


def test_auto_settings():
    import tempfile
    from aero import auto
    d = tempfile.mkdtemp()
    ell = os.path.join(d, "ell.step")

    def airship(o):
        s = o.addSphere(0, 0, 0, 250)
        o.dilate([(3, s)], 0, 0, 0, 4, 1, 1)
    _gmsh_write(ell, airship)
    cases = [(os.path.join(EX, "wing.step"), 1.0, True, False),
             (os.path.join(EX, "sphere.step"), 1.0, False, True),
             (ell, "auto", False, False)]
    for path, us, lift, base in cases:
        m, cfg = _mesh(path, unit_scale=us)
        r = auto.resolve(cfg, m, "panel", QUIET)
        a = r["analysis"]
        print(os.path.basename(path), a["lifting"], a["base_pressure"]["enabled"], r["reference"]["area"])
        assert a["lifting"] is lift and a["base_pressure"]["enabled"] is base
        assert r["reference"]["area"] == ("planform" if lift else "frontal")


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
