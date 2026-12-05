"""STEP 형상 기반 공력 해석 패키지.

STEP → 표면 삼각형 메시(gmsh) → 패널법(아음속) / 수정 Newton법(초·극초음속)
→ 표면마찰 추정 → 관심 영역(ROI) 하중 적분 → matplotlib 출력.
"""
from .config import load_config
from .solver import run_analysis

__all__ = ["load_config", "run_analysis"]
