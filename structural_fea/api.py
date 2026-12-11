"""연동 해석용 파이썬 진입점.

명령줄·GUI 와 같은 해석 코드(step_fea.analyze)를 쓰며, 그림은 그리지 않습니다.
같은 형상을 여러 번 풀 때(연동 해석 반복)는 StructuralModel 로 메시를 한 번만 만들어 재사용하세요.

단위: mm, N, N·mm, MPa.

예)
    from structural_fea.api import solve_step
    r = solve_step("bracket.step",
                   supports=[{"select": {"plane": ["x", 0]}}],
                   loads=[{"name": "연결부", "select": {"faces": [7]},
                           "force": [0, 0, -2000], "moment": [0, 5e4, 0]}],
                   material={"E": 205000, "nu": 0.3, "yield": 275})
    r["max_von_mises"], r["max_displacement"], r["load_displacements"]["연결부"]

선택자(select): {"faces": [면 번호]}, {"plane": ["x", 값]}, {"box": [x0, y0, z0, x1, y1, z1]}.
하중: "force" (N, 면에 고르게 분포), "moment" (N·mm, 면 도심 기준 선형 분포; "about": [x, y, z] 로 기준점 지정 가능),
      "pressure" (MPa, + 가 면을 누름).
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import step_fea as S  # noqa: E402

DEFAULT_MATERIAL = {"name": "구조용강 SS275", "E": 205000.0, "nu": 0.3, "density": 7.85e-9, "yield": 275.0}


class StructuralModel:
    """STEP 을 한 번 읽어 메시를 만들고, 하중 조건만 바꿔 여러 번 풉니다."""

    def __init__(self, step_path, mesh_size=None, verbose=False):
        self.step_path = step_path
        self.X, self.T, face_of, self.mesh_size = S.load_step(step_path, mesh_size, verbose=verbose)
        self.bd = S.boundary(self.X, self.T, face_of)

    def faces(self):
        """면 번호별 면적(mm²), 도심(mm), 평균 법선."""
        out = {}
        for f in np.unique(self.bd["fid"]):
            m = self.bd["fid"] == f; A = self.bd["area"][m]
            out[int(f)] = dict(area=float(A.sum()),
                               centroid=((self.bd["cen"][m] * A[:, None]).sum(0) / A.sum()).tolist(),
                               normal=((self.bd["n"][m] * A[:, None]).sum(0) / A.sum()).tolist())
        return out

    def solve(self, supports, loads, material=None, gravity=None, log=None):
        cfg = {"material": dict(DEFAULT_MATERIAL, **(material or {})), "supports": supports, "loads": loads}
        if gravity is not None:
            cfg["gravity"] = gravity
        res = S.analyze(self.X, self.T, self.bd, cfg, self.mesh_size, os.path.basename(self.step_path),
                        log=log or (lambda *a, **k: None))
        U3 = res["U"].reshape(-1, 3)
        load_disp = {}
        for L in res["loads"]:
            if L["mask"] is None:
                continue
            nodes = np.unique(self.bd["tri"][L["mask"]])
            load_disp[L["name"]] = U3[nodes].mean(0).tolist()
        summ = res["summary"]
        return dict(
            max_von_mises=float(res["vm"].max()),
            max_von_mises_at=self.X[res["vm"].argmax()].tolist(),
            max_displacement=float(res["um"].max()),
            max_displacement_at=self.X[res["um"].argmax()].tolist(),
            safety_factor=summ.get("안전율 (항복/최대 von Mises)"),
            equilibrium_error=summ["평형 오차 (N)"],
            load_displacements=load_disp,          # 하중 이름 → 그 면의 평균 변위 [ux, uy, uz] (mm)
            summary=summ,
            nodes=self.X, displacement=U3, von_mises=res["vm"], stress=res["S"],
        )


def solve_step(step_path, supports, loads, material=None, mesh_size=None, gravity=None, log=None):
    """STEP 하나를 읽어 한 번 풉니다. 반환값은 StructuralModel.solve 와 같습니다."""
    return StructuralModel(step_path, mesh_size).solve(supports, loads, material, gravity, log)
