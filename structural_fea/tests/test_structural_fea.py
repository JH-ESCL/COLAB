"""structural_fea 회귀 테스트: 보 이론 비교, 평형, 모멘트 하중, 예제 브래킷.

실행: python -m pytest structural_fea/tests -q   (저장소 루트에서)
"""
import os

import gmsh
import numpy as np
import pytest

from structural_fea import api

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E, NU, L, H = 205000.0, 0.3, 200.0, 20.0
I = H ** 4 / 12
MAT = {"E": E, "nu": NU}


@pytest.fixture(scope="module")
def beam(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("beam") / "cantilever.step")
    gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, L, H, H); gmsh.model.occ.synchronize(); gmsh.write(p); gmsh.finalize()
    return api.StructuralModel(p, mesh_size=5)


FIX = [{"name": "고정", "select": {"plane": ["x", 0]}}]
TIP = {"plane": ["x", L]}


def test_cantilever_tip_force_matches_timoshenko(beam):
    r = beam.solve(FIX, [{"name": "끝단", "select": TIP, "force": [0, 0, -1000]}], MAT)
    G = E / (2 * (1 + NU))
    d = 1000 * L ** 3 / (3 * E * I) + 1000 * L / (5 / 6 * H * H * G)
    assert r["max_displacement"] == pytest.approx(d, rel=0.01)
    assert r["load_displacements"]["끝단"][2] == pytest.approx(-d, rel=0.02)
    assert r["equilibrium_error"] < 1e-6


def test_cantilever_end_moment(beam):
    M = 2.0e5                                   # N·mm, y 축 둘레 → 끝단 처짐 M L² / (2 E I)
    r = beam.solve(FIX, [{"name": "모멘트", "select": TIP, "moment": [0, M, 0]}], MAT)
    assert np.allclose(r["summary"]["하중 합계 (N)"], 0, atol=1e-6)
    uz = r["load_displacements"]["모멘트"][2]
    assert abs(uz) == pytest.approx(M * L ** 2 / (2 * E * I), rel=0.02)
    assert uz < 0                               # +My 는 +x 끝을 아래(−z)로 굽힘


def test_moment_about_point_equals_offset_force(beam):
    F = [0, 0, -1000]
    a = beam.solve(FIX, [{"name": "a", "select": TIP, "force": F, "moment": [0, 0, 0], "about": [L, 10, 10]}], MAT)
    b = beam.solve(FIX, [{"name": "b", "select": TIP, "force": F}], MAT)
    assert a["max_displacement"] == pytest.approx(b["max_displacement"], rel=1e-9)
    # 끝면 도심에서 y 로 50 mm 떨어진 점의 힘 = 도심 힘 + 비틀림 모멘트 (x 축)
    c = beam.solve(FIX, [{"name": "c", "select": TIP, "force": F, "moment": [0, 0, 0], "about": [L, 60, 10]}], MAT)
    d = beam.solve(FIX, [{"name": "d", "select": TIP, "force": F, "moment": [50 * -1000, 0, 0]}], MAT)
    assert c["max_displacement"] == pytest.approx(d["max_displacement"], rel=1e-9)


def test_errors_are_reported(beam):
    with pytest.raises(api.S.FEAError):
        beam.solve([], [{"select": TIP, "force": [0, 0, -1]}], MAT)
    with pytest.raises(api.S.FEAError):
        beam.solve(FIX, [{"select": {"plane": ["x", 999]}, "force": [0, 0, -1]}], MAT)


def test_bracket_example_regression():
    import json
    cfg = json.load(open(os.path.join(HERE, "example_loads.json"), encoding="utf-8"))
    r = api.solve_step(os.path.join(HERE, "bracket.step"), cfg["supports"], cfg["loads"], cfg["material"],
                       mesh_size=cfg["mesh"]["size"], gravity=cfg["gravity"])
    # 이전 세션 기록값 (요소 4 mm): 최대 von Mises 117.4 MPa 부근, 평형 오차 0
    assert r["equilibrium_error"] < 1e-6
    assert 100 < r["max_von_mises"] < 140
    assert r["safety_factor"] > 1.5
