"""연동 해석 검증.

  1. 동압 배율 이력: 1-cosine 돌풍 최대 배율, MBD 식(INTERP) 과 파이썬 함수 일치
  2. 전체 파이프라인 (예제를 거칠게):
     - t=0 (정적 평형)에서 구조가 받는 하중 = 날개 자유물체도 (공력 + 중력), 힘 요소(스프링 토크) 포함
     - 공력 CL 이 양력선 이론 범위
     - 구조 FEM 끝단 변위 = 외팔보 이론 (5 % 이내), FE 바닥 반력 = 가한 하중 (step_fea, dynfem 둘 다)
     - 결과 파일(summary.json, report.md, 그림) 생성
"""
import copy
import json
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from coupled import load_coupled_config, run_coupled  # noqa: E402
from coupled.config import LoadHistory  # noqa: E402
from coupled.stages import pick_instants  # noqa: E402

EX = os.path.join(HERE, "..", "examples", "wing_pylon")


# ---------------------------------------------------------------- 1. 하중 이력
def test_gust_history_peak_and_expression():
    h = LoadHistory({"type": "gust_1cos", "t0": 0.1, "duration": 0.2, "dV": 10.0}, 30.0)
    assert h.factor(0.0) == pytest.approx(1.0)
    assert h.factor(0.2) == pytest.approx((40 / 30) ** 2)          # 돌풍 중앙
    assert h.factor(0.5) == pytest.approx(1.0)
    from dynfem.mbd.expr import Expression

    e = Expression(h.expression(1.0, n=401))
    for t in (0.0, 0.13, 0.2, 0.27, 0.9):
        assert e.value(time=t) == pytest.approx(float(h.factor(t)), rel=2e-4)


def test_table_history_and_constant():
    h = LoadHistory({"type": "table", "time": [0, 1, 2], "velocity": [10, 20, 10]}, 10.0)
    assert h.factor(1.0) == pytest.approx(4.0)
    assert h.velocity(0.5) == pytest.approx(np.sqrt(np.interp(0.5, [0, 1, 2], [1, 4, 1])) * 10)
    assert LoadHistory({"type": "constant"}, 5.0).expression(1.0) == "1"
    with pytest.raises(ValueError):
        LoadHistory({"type": "gust_1cos", "t0": 0}, 1.0)


def test_pick_instants():
    t = np.linspace(0, 1, 11)
    F = np.zeros((11, 3))
    F[3, 2] = 5
    M = np.zeros((11, 3))
    M[7, 1] = -9
    out = pick_instants(t, F, M, ["max_force", "max_moment", 0.3])
    assert [o["index"] for o in out] == [3, 7]
    assert out[0]["label"] == "max_force+t=0.3s"


# ---------------------------------------------------------------- 2. 전체 파이프라인
@pytest.fixture(scope="module", params=["step_fea", "dynfem"])
def coarse(request, tmp_path_factory):
    """예제를 거칠게 실행. 구조 단계는 두 백엔드(step_fea, dynfem) 모두."""
    cfg = load_coupled_config(os.path.join(EX, "wing_pylon.yaml"))
    if request.param == "dynfem":
        import yaml

        with open(os.path.join(EX, "structure_dynfem.yaml"), encoding="utf-8") as fh:
            st = yaml.safe_load(fh)
        st["_base_dir"] = EX
        cfg["structure"].update(solver="dynfem", input=st)
        cfg["coupling"]["mbd_to_structure"]["where"] = {"plane": {"axis": "z", "value": "max"}}
    if not os.path.exists(cfg["aero"]["input"]["geometry"]["step_file"]):
        sys.path.insert(0, EX)
        import make_geometry

        make_geometry.make(EX)
    cfg = copy.deepcopy(cfg)
    cfg["aero"]["input"]["geometry"]["mesh"].update(max_panels=1200)
    cfg["mbd"]["input"]["analysis"]["dynamic"].update(end_time=0.35, steps=140)
    if request.param == "dynfem":
        cfg["structure"]["input"]["mesh"]["size"] = 10
    else:
        cfg["structure"]["input"]["mesh_size"] = 10
    cfg["coupling"]["mbd_to_structure"]["instants"] = ["max_force"]
    cfg["output"]["dir"] = str(tmp_path_factory.mktemp("coupled"))
    S = run_coupled(cfg, quiet=True)
    return cfg, S


def test_t0_free_body_equilibrium(coarse):
    """정적 평형(t=0)에서 구조가 받는 힘·모멘트 = 날개에 작용하는 공력 + 중력 (관성 0)."""
    cfg, S = coarse
    aero, mbd, st = (S["_stages"][k] for k in ("aero", "mbd", "structure"))
    part = mbd["summary"]["parts"][0]
    m, cm = part["mass_kg"], np.asarray(part["cm"]) * 1e-3           # mm → m (초기 무게중심)
    g = np.array([0, 0, -9.80665])
    P = mbd["joint_location"] * 1e-3
    F_exp = aero["F_N"] + m * g
    np.testing.assert_allclose(mbd["F_on_structure_N"][0], F_exp, atol=1e-3 * np.linalg.norm(F_exp))
    # 정적 평형 후 날개가 회전한 만큼 무게중심도 회전 (힌지 기준)
    th = np.radians(mbd["joint_angle"][1][0])
    R = np.array([[np.cos(th), 0, np.sin(th)], [0, 1, 0], [-np.sin(th), 0, np.cos(th)]])
    r_cm = P + R @ (cm - P)
    M_exp = aero["M_Nm"] + np.cross(r_cm - P, m * g)
    np.testing.assert_allclose(mbd["T_on_structure_Nm"][0], M_exp, atol=2e-3 * np.linalg.norm(M_exp))
    # 스프링 토크가 빠지면 피치 모멘트 전달이 틀림 → 포함 확인
    assert mbd["forces_included"] == ["pitch_spring"]
    # 면 중심 모멘트 = 힌지 모멘트 + (P − c) × F
    c = st["interface_center_m"]
    np.testing.assert_allclose(st["M_face_Nm"][0], mbd["T_on_structure_Nm"][0]
                               + np.cross(P - c, mbd["F_on_structure_N"][0]), atol=1e-9)


def test_aero_lift_range(coarse):
    _, S = coarse
    a = S["aero"]
    # 양력선 이론: AR=4, α=6° → CL ≈ 2π·AR/(AR+2)·α ≈ 0.44 (두께·점성 효과로 약간 낮음)
    assert 0.33 < a["CL"] < 0.46
    assert a["Cm"] > 0                        # 힌지(40 % 시위)가 공력 중심 뒤 → 기수 들기
    assert S["mbd"]["max_load_factor"] == pytest.approx((40 / 30) ** 2, rel=1e-3)


def test_structure_beam_theory_and_equilibrium(coarse):
    _, S = coarse
    for c in S["structure"]["cases"]:
        b = c["beam_check"]
        fe = c["interface_displacement"][b["_k"]]
        assert fe == pytest.approx(b["tip_disp"], rel=0.05)
        R = np.asarray(c["reaction_total_N"])
        np.testing.assert_allclose(R, -np.asarray(c["F_N"]), atol=1e-3 * np.linalg.norm(c["F_N"]))
        assert c["max_von_mises_MPa"] > b["sigma_root_MPa"] * 0.9


def test_outputs_written(coarse):
    cfg, _ = coarse
    od = cfg["output"]["dir"]
    for f in ("summary.json", "report.md", "log.txt", "01_aero_load_history.png", "02_joint_angle.png",
              "03_interface_loads.png", "04_structure_peak_stress.png", "aero/summary.json", "mbd/results.csv"):
        assert os.path.exists(os.path.join(od, f)), f
    with open(os.path.join(od, "summary.json"), encoding="utf-8") as fh:
        js = json.load(fh)
    assert js["structure"]["cases"][0]["max_von_mises_MPa"] > 0
    for c in js["structure"]["cases"]:
        assert os.path.exists(os.path.join(c["dir"], c["vm_image"])), c["vm_image"]


# ---------------------------------------------------------------- 3. 양방향
def _cantilever(tmp_path, L=200.0, H=20.0):
    import gmsh

    p = str(tmp_path / "cantilever.step")
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")      # 앞선 dynfem 이 남긴 단위(m) 설정을 되돌림
    gmsh.model.occ.addBox(0, 0, 0, L, H, H)
    gmsh.model.occ.synchronize()
    gmsh.write(p)
    gmsh.finalize()
    return p


def test_condensed_stiffness_matches_beam_theory(tmp_path):
    """step_fea 6×6 축약 유연도 = 외팔보 이론 (끝단 힘·모멘트)."""
    from coupled.stages import _StepFeaBackend
    from coupled.two_way import condense_stiffness

    L, H, E = 200.0, 20.0, 205000.0
    inp = {"step_file": _cantilever(tmp_path, L, H), "mesh_size": 4,
           "material": {"E": E, "nu": 0.3}, "supports": [{"name": "root", "select": {"plane": ["x", 0]}}]}
    be = _StepFeaBackend(inp, {"plane": ["x", L]}, lambda *a: None)
    c = condense_stiffness(be, lambda *a: None)
    C = c["C"]                                          # SI
    EI = E * 1e6 * (H * 1e-3) ** 4 / 12
    Lm = L * 1e-3
    G = E / 2.6 * 1e6
    shear = Lm / (5 / 6 * G * (H * 1e-3) ** 2)           # Timoshenko 전단 처짐
    assert C[2, 2] == pytest.approx(Lm ** 3 / (3 * EI) + shear, rel=0.04)       # uz / Fz
    assert C[4, 4] == pytest.approx(Lm / EI, rel=0.04)                          # θy / My
    assert C[2, 4] == pytest.approx(-Lm ** 2 / (2 * EI), rel=0.04)              # uz / My (θy+ → uz−)
    assert C[0, 0] == pytest.approx(Lm / (E * 1e6 * (H * 1e-3) ** 2), rel=0.04)  # 축방향
    assert c["asymmetry"] < 1e-3
    assert c["mass_kg"] == pytest.approx(7.85e-6 * L * H * H, rel=1e-6)


def test_two_way_requires_step_fea():
    cfg = load_coupled_config(os.path.join(EX, "wing_pylon.yaml"))
    import yaml

    raw = yaml.safe_load(open(os.path.join(EX, "wing_pylon.yaml"), encoding="utf-8"))
    raw["_base_dir"] = EX
    raw["structure"] = {"solver": "dynfem", "input": "structure_dynfem.yaml"}
    raw["coupling"]["mode"] = "two_way"
    with pytest.raises(ValueError):
        load_coupled_config(raw)
    assert cfg["coupling"]["mode"] == "one_way"


@pytest.fixture(scope="module")
def two_way(tmp_path_factory):
    cfg = load_coupled_config(os.path.join(EX, "wing_pylon.yaml"), mode="two_way")
    cfg["aero"]["input"]["geometry"]["mesh"].update(max_panels=1200)
    cfg["mbd"]["input"]["analysis"]["dynamic"].update(end_time=0.35, steps=140)
    cfg["structure"]["input"]["mesh_size"] = 16                     # 축약용 직접 분해 메모리 절약
    cfg["coupling"]["mbd_to_structure"]["instants"] = ["max_force"]
    cfg["output"]["dir"] = str(tmp_path_factory.mktemp("two_way"))
    return cfg, run_coupled(cfg, quiet=True)


def test_two_way_static_aeroelastic_equilibrium(two_way):
    """t=0: 힌지 축 모멘트 평형 (공력(α_eff) + 중력 + 스프링 = 0), 정적 비틀림 = 닫힌 해."""
    cfg, S = two_way
    aero, mbd = S["_stages"]["aero"], S["_stages"]["mbd"]
    rec = mbd["rec"]
    part = mbd["summary"]["parts"][0]
    m, cm = part["mass_kg"], np.asarray(part["cm"]) * 1e-3
    P = np.asarray(cfg["coupling"]["aero_to_mbd"]["point"]) * 1e-3
    th = np.radians(mbd["pitch_deg"][0])
    R = np.array([[np.cos(th), 0, np.sin(th)], [0, 1, 0], [-np.sin(th), 0, np.cos(th)]])
    Mg = np.cross(R @ (cm - P), m * np.array([0, 0, -9.80665]))[1]
    Ms = rec.data["pitch_spring.torque"][0] * 1e-3                  # N·mm → N·m (날개가 받는 값)
    Ma = mbd["aero_M_Nm"][0, 1]
    assert abs(Ma + Mg + Ms) < 1e-3 * abs(Ma)
    # 닫힌 해: kt·θ = M(α0) + dM/dα·θ + Mg (선형 공력, 작은 각)
    from coupled.two_way import aero_tables

    al, _, Mt = aero_tables(aero["_res"], "total")
    a0 = np.radians(aero["alpha_deg"])
    dM = np.interp(a0 + 0.02, al, Mt[:, 1]) - np.interp(a0 - 0.02, al, Mt[:, 1])
    kt = 31440 * 1e-3 * 180 / np.pi                                   # N·m/rad
    th_pred = (aero["M_Nm"][1] + Mg) / (kt - dM / 0.04)
    assert np.radians(mbd["joint_angle"][1][0]) == pytest.approx(th_pred, rel=0.03)
    assert mbd["alpha_eff_deg"][0] > aero["alpha_deg"] + 1.0         # 정적 공탄성 비틀림으로 받음각 증가


def test_two_way_interface_force_balance(two_way):
    """t=0: 구조가 받는 힘 = 공력(α_eff) + (날개 + 지지점 집중 질량) 무게."""
    _, S = two_way
    mbd = S["_stages"]["mbd"]
    m = sum(p["mass_kg"] for p in mbd["summary"]["parts"])
    F_exp = mbd["aero_F_N"][0] + m * np.array([0, 0, -9.80665])
    np.testing.assert_allclose(mbd["F_on_structure_N"][0], F_exp, atol=2e-3 * np.linalg.norm(F_exp))
    c = S["structure"]["cases"][0]
    np.testing.assert_allclose(c["reaction_total_N"], -np.asarray(c["F_N"]), atol=1e-2)
    # 양방향은 단방향보다 하중이 큼 (공력 강성 저하 → 피치 증폭)
    assert S["mbd"]["max_joint_force_N"] > 1000.0                  # 단방향 예제는 794 N
