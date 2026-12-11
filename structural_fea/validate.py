"""검증: 20×20×200 mm 외팔보 STEP 을 만들어 보 이론과 비교."""
import numpy as np, gmsh, step_fea as S
gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 0)
gmsh.model.occ.addBox(0, 0, 0, 200, 20, 20); gmsh.model.occ.synchronize(); gmsh.write("cantilever.step"); gmsh.finalize()
cfg = {"material": {"E": 205000, "nu": 0.3}, "mesh": {"size": 5},
       "supports": [{"name": "고정", "select": {"plane": ["x", 0]}}],
       "loads": [{"name": "끝단", "select": {"plane": ["x", 200]}, "force": [0, 0, -1000]}]}
s = S.run("cantilever.step", cfg, "cantilever_결과", False)
E, I, A, G = 205000, 20**4 / 12, 400, 205000 / 2.6
d = 1000 * 200**3 / (3 * E * I) + 1000 * 200 / (5 / 6 * A * G)
print(f"\n[검증] 끝 처짐 FE {s['최대 변위 (mm)']:.4f} mm  vs  티모셴코 보 이론 {d:.4f} mm  (차이 {s['최대 변위 (mm)']/d-1:+.1%})")
print(f"[검증] 고정단 굽힘응력 보 이론 M·c/I = {1000*200*10/I:.1f} MPa (FE 최대 von Mises {s['최대 von Mises (MPa)']:.1f} MPa 는 고정단 모서리 응력집중 포함)")
