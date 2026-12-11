"""예제 STEP 파일 만들기: L형 브래킷 (단위 mm).

플랜지 20×40×100 (x=0 면을 벽에 볼트 고정) + 팔 140×40×20, 안쪽 모서리 R8 필렛,
플랜지 볼트 구멍 Ø10 ×2, 팔 경량화 구멍 Ø16.
"""
import sys
import gmsh

out = sys.argv[1] if len(sys.argv) > 1 else "bracket.step"
gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 0)
gmsh.model.add("bracket")
occ = gmsh.model.occ
flange = occ.addBox(0, 0, 0, 20, 40, 100)
arm = occ.addBox(0, 0, 80, 140, 40, 20)
body, _ = occ.fuse([(3, flange)], [(3, arm)])
occ.synchronize()
edge = gmsh.model.getEntitiesInBoundingBox(19.9, -0.1, 79.9, 20.1, 40.1, 80.1, 1)   # 안쪽 모서리
body = occ.fillet([body[0][1]], [edge[0][1]], [8.0])
holes = [occ.addCylinder(-1, 20, 25, 22, 0, 0, 5), occ.addCylinder(-1, 20, 55, 22, 0, 0, 5),
         occ.addCylinder(85, 20, 79, 0, 0, 22, 8)]
occ.cut(body, [(3, t) for t in holes])
occ.synchronize()
gmsh.write(out)
gmsh.finalize()
print("저장:", out)
