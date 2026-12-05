"""예제 STEP 형상 생성 (gmsh OCC).

  wing_body.step : NACA 2412 테이퍼 후퇴익 + 타원체 동체  (단위 mm)
  wing.step      : NACA 0012 직사각형 날개 AR=6           (단위 m, 검증용)
  sphere.step    : 반지름 0.5 m 구                         (단위 m, 검증용)

사용:  python examples/make_example_step.py [출력 폴더]
"""
import os
import sys

import gmsh
import numpy as np


def naca4(code, n=40):
    """NACA 4자리 단면 (뒷전 닫힘). 반환: 윗면(뒷전→앞전) + 아랫면(앞전→뒷전) 점 (x, z)."""
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    beta = np.linspace(0, np.pi, n)
    x = 0.5 * (1 - np.cos(beta))
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
    if m > 0:
        yc = np.where(x < p, m / p**2 * (2 * p * x - x**2), m / (1 - p)**2 * (1 - 2 * p + 2 * p * x - x**2))
        dy = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p)**2 * (p - x))
    else:
        yc, dy = 0 * x, 0 * x
    th = np.arctan(dy)
    xu, zu = x - yt * np.sin(th), yc + yt * np.cos(th)
    xl, zl = x + yt * np.sin(th), yc - yt * np.cos(th)
    upper = np.stack([xu[::-1], zu[::-1]], 1)      # 뒷전 → 앞전
    lower = np.stack([xl, zl], 1)                  # 앞전 → 뒷전
    return upper, lower


def section_wire(code, chord, x_le, y, z_le, twist_deg=0.0):
    """y 위치의 단면 와이어. 윗면/아랫면 두 스플라인 → 뒷전은 날카롭게."""
    occ = gmsh.model.occ
    up, lo = naca4(code)
    tw = np.radians(twist_deg)

    def place(pts):
        x, z = pts[:, 0] * chord, pts[:, 1] * chord
        xr = x_le + (x - 0.25 * chord) * np.cos(tw) + z * np.sin(tw) + 0.25 * chord
        zr = z_le - (x - 0.25 * chord) * np.sin(tw) + z * np.cos(tw)
        return np.stack([xr, np.full_like(xr, y), zr], 1)

    U, L = place(up), place(lo)
    te = occ.addPoint(*U[0])
    le = occ.addPoint(*U[-1])
    pu = [te] + [occ.addPoint(*p) for p in U[1:-1]] + [le]
    pl = [le] + [occ.addPoint(*p) for p in L[1:-1]] + [te]
    cu = occ.addSpline(pu)
    cl = occ.addSpline(pl)
    return occ.addWire([cu, cl])


def wing(code_root, code_tip, root_chord, tip_chord, semi_span, sweep_le_deg,
         dihedral_deg=0.0, twist_tip_deg=0.0, x_root=0.0, z_root=0.0, both_sides=True):
    occ = gmsh.model.occ
    tan_sw, tan_dh = np.tan(np.radians(sweep_le_deg)), np.tan(np.radians(dihedral_deg))
    vols = []
    for side in ([1, -1] if both_sides else [1]):
        w_root = section_wire(code_root, root_chord, x_root, 0.0, z_root)
        w_tip = section_wire(code_tip, tip_chord, x_root + semi_span * tan_sw,
                             side * semi_span, z_root + semi_span * tan_dh, twist_tip_deg)
        out = occ.addThruSections([w_root, w_tip], makeSolid=True, makeRuled=False)
        vols += [t for d, t in out if d == 3]
    if len(vols) == 2:
        out, _ = occ.fuse([(3, vols[0])], [(3, vols[1])])
        vols = [t for d, t in out if d == 3]
    return vols


def write(path):
    gmsh.model.occ.synchronize()
    gmsh.write(path)
    print("  저장:", path)


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)

    # 1) 날개-동체 (mm)
    gmsh.model.add("wing_body")
    occ = gmsh.model.occ
    fus = occ.addSphere(0, 0, 0, 1.0)
    occ.dilate([(3, fus)], 0, 0, 0, 900.0, 90.0, 90.0)          # 길이 1800 mm 타원체
    occ.translate([(3, fus)], 900.0, 0, 0)                       # 기수 x = 0
    w = wing("2412", "2412", 360.0, 180.0, 900.0, 15.0, dihedral_deg=3.0,
             twist_tip_deg=-2.0, x_root=600.0, z_root=-20.0)
    occ.fuse([(3, fus)], [(3, t) for t in w])
    write(os.path.join(out_dir, "wing_body.step"))
    gmsh.model.remove()

    # 2) 직사각형 NACA0012 날개 AR=6 (m)
    gmsh.model.add("wing")
    wing("0012", "0012", 1.0, 1.0, 3.0, 0.0)
    write(os.path.join(out_dir, "wing.step"))
    gmsh.model.remove()

    # 3) 구 (m)
    gmsh.model.add("sphere")
    gmsh.model.occ.addSphere(0, 0, 0, 0.5)
    write(os.path.join(out_dir, "sphere.step"))
    gmsh.finalize()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
