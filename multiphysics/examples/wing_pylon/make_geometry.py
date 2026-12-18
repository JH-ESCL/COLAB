"""예제 형상(STEP) 생성: 날개(wing.step)와 H형강 지지 기둥(pylon.step). 둘 다 단위 mm.

  wing.step  : NACA 0012 직사각형 날개, 시위 800 mm, 스팬 3200 mm. 앞전 x = 0, 시위면 z = 0.
  pylon.step : H-100x100x6x8 (mm) 형강 기둥, 높이 950 mm (z = -1000 ~ -50 mm).
               플랜지는 x = ±50 mm 에 있어 x 방향 하중(항력)·y 축 모멘트(피치)에 강축으로 버팀.

사용:  python make_geometry.py [출력 폴더]
"""
import os
import sys

import gmsh

HERE = os.path.dirname(os.path.abspath(__file__))


def _aero_wing():
    """aero_analysis/examples/make_example_step.py 의 NACA 날개 생성기 (같은 이름 모듈과 섞이지 않게 경로로 읽음)."""
    import importlib.util

    p = os.path.join(HERE, "..", "..", "..", "aero_analysis", "examples", "make_example_step.py")
    spec = importlib.util.spec_from_file_location("_aero_make_example_step", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.wing

CHORD, SPAN = 800.0, 3200.0   # 날개 [mm]
# H형강 치수 [mm]: 춤 H (x 방향), 플랜지 폭 B (y 방향), 웨브 두께 tw, 플랜지 두께 tf
H, B, TW, TF = 100.0, 100.0, 6.0, 8.0
Z0, Z1 = -1000.0, -50.0


def make(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")      # STEP 단위 mm (같은 프로세스의 다른 설정과 무관하게)

    wing = _aero_wing()
    gmsh.model.add("wing")
    wing("0012", "0012", CHORD, CHORD, SPAN / 2, 0.0)
    gmsh.model.occ.synchronize()
    gmsh.write(os.path.join(out_dir, "wing.step"))
    gmsh.model.remove()

    gmsh.model.add("pylon")
    occ = gmsh.model.occ
    L = Z1 - Z0
    f1 = occ.addBox(-H / 2, -B / 2, Z0, TF, B, L)
    f2 = occ.addBox(H / 2 - TF, -B / 2, Z0, TF, B, L)
    w = occ.addBox(-H / 2 + TF, -TW / 2, Z0, H - 2 * TF, TW, L)
    occ.fuse([(3, f1)], [(3, f2), (3, w)])
    occ.synchronize()
    gmsh.write(os.path.join(out_dir, "pylon.step"))
    gmsh.finalize()


def section_properties():
    """H형강 단면 성질 [mm 단위]: 면적 A, y축(강축) 단면2차모멘트 Iy, 최외단 거리 c."""
    A = 2 * B * TF + (H - 2 * TF) * TW
    Iy = B * H ** 3 / 12 - (B - TW) * (H - 2 * TF) ** 3 / 12
    Ix = 2 * TF * B ** 3 / 12 + (H - 2 * TF) * TW ** 3 / 12
    return {"A": A, "Iy": Iy, "Ix": Ix, "c": H / 2, "L": Z1 - Z0}


if __name__ == "__main__":
    make(sys.argv[1] if len(sys.argv) > 1 else HERE)
