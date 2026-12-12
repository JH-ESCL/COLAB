"""구조-동역학-공력 연동 해석 (one-way / two-way coupled multiphysics).

    STEP 형상 ─► 공력 해석 (aero_analysis: 패널법)        표면 압력 → 힘·모멘트 [N, N·m]
             ─► 다물체 동역학 (dynamics_fem: dynfem mbd)   공력 하중 시간이력 → 조인트 반력 시간이력
             ─► 구조 FEM (structural_fea: step_fea 정적, 또는 dynfem run)  임계 시각의 조인트 반력 → 응력·변위

솔버는 같은 저장소의 형제 폴더(aero_analysis/, dynamics_fem/, structural_fea/)에 있으며, 이 패키지는
그 둘과 structural_fea/ (step_fea) 를 import 경로에 올리고 단계 사이의 하중·단위·좌표 변환만 담당합니다.
"""
import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
for _p in (_ROOT, os.path.join(_ROOT, "aero_analysis"), os.path.join(_ROOT, "dynamics_fem")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)          # structural_fea 는 저장소 루트에서 패키지로 import

from .pipeline import run_coupled, load_coupled_config  # noqa: E402

__all__ = ["run_coupled", "load_coupled_config"]
