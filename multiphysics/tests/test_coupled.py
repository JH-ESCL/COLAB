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
