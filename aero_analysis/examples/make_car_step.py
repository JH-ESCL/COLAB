"""자동차 예제 STEP 생성 (gmsh OCC, 단위 mm, 지면 z = 0).

  ahmed_25.step : Ahmed body (자동차 공력 표준 단순 형상), 뒤 경사 25°, 지상고 50 mm, 받침 다리 생략
                  Ahmed, Ramm & Faltin (1984), SAE 840300. 풍동 CD ≈ 0.285 (경사 25°)
  car.step      : 일반 세단형 차체 (길이 4.5 m, 폭 1.8 m, 높이 1.5 m, 최저 지상고 약 120 mm), 바퀴 생략

좌표: x = 앞→뒤(하류), y = 오른쪽, z = 위.
사용:  python examples/make_car_step.py [출력 폴더]
"""
import math
import os
import sys

import gmsh


def ahmed(slant_deg=25.0):
    occ = gmsh.model.occ
    L, W, H, R, C = 1044.0, 389.0, 288.0, 100.0, 50.0       # 길이, 폭, 높이, 앞 모서리 반경, 지상고
    box = occ.addBox(0, -W / 2, C, L, W, H)
    occ.synchronize()
    # 앞면의 네 모서리를 R=100 으로 둥글게
    front = [c for d, c in gmsh.model.getBoundary([(3, box)], oriented=False, combined=False)
             if abs(gmsh.model.occ.getCenterOfMass(2, c)[0]) < 1e-6]
    edges = [abs(t) for d, t in gmsh.model.getBoundary([(2, front[0])], oriented=False)]
    out = occ.fillet([box], edges, [R])
    body = out[0][1]
    if slant_deg > 0:
        ls = 222.0                                             # 경사면 길이
        x0 = L - ls * math.cos(math.radians(slant_deg))
        cut = occ.addBox(x0, -W, C + H, 2 * L, 2 * W, H)
        occ.rotate([(3, cut)], x0, 0, C + H, 0, 1, 0, math.radians(slant_deg))
        occ.cut([(3, body)], [(3, cut)])
    occ.synchronize()


def car():
    """단면(x 위치마다 둥근 사다리꼴)을 이어 붙인 세단형 차체."""
    occ = gmsh.model.occ
    # x, 바닥 z, 벨트라인 z, 지붕 z, 아래 반폭, 위 반폭   [m]
    secs = [(0.00, 0.34, 0.56, 0.62, 0.55, 0.45),
            (0.08, 0.24, 0.64, 0.71, 0.80, 0.70),
            (0.45, 0.18, 0.78, 0.83, 0.88, 0.80),
            (1.10, 0.16, 0.88, 0.94, 0.90, 0.84),
            (1.55, 0.16, 0.93, 1.06, 0.90, 0.78),
            (2.10, 0.16, 0.97, 1.40, 0.90, 0.66),
            (3.00, 0.16, 0.97, 1.42, 0.90, 0.66),
            (3.60, 0.17, 0.97, 1.22, 0.89, 0.70),
            (4.10, 0.20, 0.97, 1.05, 0.86, 0.78),
            (4.50, 0.30, 0.95, 1.00, 0.80, 0.74)]
    wires = []
    for x, zb, belt, top, wb, wt in secs:
        half = [(0.0, zb), (0.55 * wb, zb), (0.92 * wb, zb + 0.025), (wb, zb + 0.10),
                (wb, 0.5 * (zb + belt)), (wb, belt - 0.03), (0.5 * (wb + wt) + 0.02, belt + 0.03),
                (wt, belt + 0.45 * (top - belt)), (0.92 * wt, top - 0.035), (0.6 * wt, top - 0.003), (0.0, top)]
        ring = half + [(-y, z) for y, z in reversed(half[1:-1])]
        pts = [occ.addPoint(1000 * x, 1000 * y, 1000 * z) for y, z in ring]
        pts.append(pts[0])                                   # 닫힌(주기) 스플라인
        wires.append(occ.addWire([occ.addSpline(pts)]))
    occ.addThruSections(wires, makeSolid=True, makeRuled=False)
    occ.synchronize()


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    for name, fn in (("ahmed_25", ahmed), ("car", car)):
        gmsh.model.add(name)
        fn()
        p = os.path.join(out_dir, name + ".step")
        gmsh.write(p)
        print("  저장:", p)
        gmsh.model.remove()
    gmsh.finalize()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
