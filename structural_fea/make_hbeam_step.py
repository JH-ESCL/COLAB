"""H형강 STEP 만들기 (단위 mm). 보 축 = X, 폭 = Y (−B/2~B/2), 높이 = Z (0~H).

예: python make_hbeam_step.py --H 200 --B 100 --tw 5.5 --tf 8 --r 8 --L 1200 -o hbeam.step
하부 플랜지 양 끝에 받침 패치(폭 20 mm), 상부 플랜지 중앙에 하중 패치(폭 60 mm) 면을 미리 나눠 두어 GUI 에서 면으로 고를 수 있습니다.
단면 성질(A, Iy)을 CAD 단면에서 계산해 출력합니다.
"""
import argparse, json, math
import gmsh


def section(occ, H, B, tw, tf, r):
    """xy 평면의 H 단면 (x = 폭, y = 높이). 루트 필렛 r 포함."""
    parts = [occ.addRectangle(-B / 2, 0, 0, B, tf), occ.addRectangle(-B / 2, H - tf, 0, B, tf),
             occ.addRectangle(-tw / 2, tf, 0, tw, H - 2 * tf)]
    holes = []
    if r > 0:
        for sx in (-1, 1):
            for yb, sy in ((tf, 1), (H - tf, -1)):
                x0 = tw / 2 if sx > 0 else -tw / 2 - r
                y0 = yb if sy > 0 else yb - r
                parts.append(occ.addRectangle(x0, y0, 0, r, r))
                holes.append(occ.addDisk(sx * (tw / 2 + r), yb + sy * r, 0, r, r))
    s, _ = occ.fuse([(2, parts[0])], [(2, p) for p in parts[1:]])
    if holes:
        s, _ = occ.cut(s, [(2, h) for h in holes])
    return s


def props(H, B, tw, tf, r):
    gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 0)
    occ = gmsh.model.occ
    s = section(occ, H, B, tw, tf, r); occ.synchronize()
    A = sum(occ.getMass(*d) for d in s)
    M = occ.getMatrixOfInertia(*s[0])          # 단면 중심 기준, M[0] = ∫y²dA (강축)
    gmsh.finalize()
    return A, M[0], M[4]


def build(H, B, tw, tf, r, L, out, patch=60.0, bearing=20.0):
    gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 0)
    occ = gmsh.model.occ
    s = section(occ, H, B, tw, tf, r)
    vol = occ.extrude(s, 0, 0, L)
    v = [d for d in vol if d[0] == 3]
    occ.rotate(v, 0, 0, 0, 1, 1, 1, 2 * math.pi / 3)     # (x,y,z) → (y,z,x): 보 축이 X
    rects = [occ.addRectangle(0, -B / 2, 0, bearing, B), occ.addRectangle(L - bearing, -B / 2, 0, bearing, B),
             occ.addRectangle(L / 2 - patch / 2, -B / 2, H, patch, B)]
    occ.fragment(v, [(2, t) for t in rects])
    occ.synchronize()
    gmsh.write(out)
    nf = len(gmsh.model.getEntities(2)); nv = len(gmsh.model.getEntities(3))
    gmsh.finalize()
    return nv, nf


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k, v in dict(H=200, B=100, tw=5.5, tf=8, r=8, L=1200).items():
        ap.add_argument(f"--{k}", type=float, default=v)
    ap.add_argument("--bearing", type=float, default=20, help="받침 패치 폭 (mm). 좁을수록 이상적인 핀/롤러에 가까움")
    ap.add_argument("-o", "--out", default="hbeam.step")
    a = ap.parse_args()
    A, Iy, Iz = props(a.H, a.B, a.tw, a.tf, a.r)
    nv, nf = build(a.H, a.B, a.tw, a.tf, a.r, a.L, a.out, bearing=a.bearing)
    print(f"저장: {a.out}  (체적 {nv}개, 면 {nf}개)")
    print(f"H-{a.H:g}×{a.B:g}×{a.tw:g}×{a.tf:g} r{a.r:g}, L = {a.L:g} mm")
    print(f"  A = {A/100:.2f} cm²,  Iy(강축) = {Iy/1e4:,.0f} cm⁴,  Iz(약축) = {Iz/1e4:,.0f} cm⁴")
    json.dump(dict(H=a.H, B=a.B, tw=a.tw, tf=a.tf, r=a.r, L=a.L, bearing=a.bearing, A=A, Iy=Iy, Iz=Iz),
              open(a.out.rsplit(".", 1)[0] + "_단면.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
