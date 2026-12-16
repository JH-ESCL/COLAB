"""양방향(two-way) 연동: 공력 ↔ 다물체 동역학 ↔ 구조.

매 적분 단계에서 서로의 상태를 주고받는 강결합(monolithic) 방식입니다.

  공력 ↔ MBD : 공력 하중이 날개의 현재 자세·운동으로 정해집니다.
               α_eff(t) = α0 + θ(t) − v_z(¾c, t)/V(t)   (θ: 날개 피치, v_z: ¾ 시위점 수직 속도 — 피치 속도·상하 운동)
               F, M = 표(α_eff) × (V(t)/V0)²,  방향은 날개와 함께 회전.
               + 비순환(겉보기 질량) 피치 감쇠 M_nc = −πρb³V(½ − a)·α̇ × 스팬  (Theodorsen, C(k) = 1 준정상)
                 — 이 항이 없으면 힌지가 ¼ 시위 뒤에 있을 때 가짜 1자유도 피치 플러터가 생깁니다.
               표는 공력 해석(패널법)의 받음각 스윕 결과 (준정상 공력).
  구조 ↔ MBD : step_fea 구조 모델을 연결 면 1점의 6×6 강성으로 축약(정적 축약, 단위 하중 6회 풀이)해
               MBD 에 '유연 지지점' 부품으로 넣습니다. 구조 변형(기둥 끝 처짐·회전)이 날개 위치·자세를 바꾸고
               그것이 다시 공력에 반영됩니다. 연결 면 하중 이력은 이 강성 요소의 힘으로 얻고,
               임계 시각마다 전체 step_fea 모델로 응력을 복원합니다.
"""
from __future__ import annotations

import numpy as np

from .config import LENGTH

ALPHA_DEFAULT = (-6.0, 20.0, 2.0)


# ================================================================== 공력 표
def aero_tables(res, roi):
    """공력 결과(받음각 스윕) → α [rad], F(α) [N], M(α) [N·m] (q0 기준, 해석 축 = 날개 몸체 축)."""
    al, F, M = [], [], []
    for c in sorted(res.cases, key=lambda c: c["alpha"]):
        co = c["coef"][roi]
        al.append(np.radians(c["alpha"]))
        F.append(co["F"])
        M.append(co["M"])
    if len(al) < 2:
        raise ValueError("양방향 연동에는 공력 받음각 스윕(2개 이상)이 필요합니다.")
    return np.array(al), np.array(F, float), np.array(M, float)


def pitch_angle(A):
    """몸체 회전행렬의 피치각 [rad] (y축 회전, 기수 들기 +; x = 하류)."""
    return float(np.arctan2(-A[2, 0], A[0, 0]))


class AeroTableLoad:
    """준정상 공력 하중 요소 (dynfem mbd 힘 요소 인터페이스: apply / measure / energy)."""

    kind = "aero"

    def __init__(self, name, marker, rate_arm_body_m, alphas, Ftab, Mtab, alpha0_rad, history, R_mbd_to_aero,
                 pitch_damping=0.0):
        self.name, self.m = name, marker
        self.cnc = float(pitch_damping)                      # 비순환(noncirculatory) 피치 감쇠 계수 / V  [N·m·s/rad per m/s]
        self.arm = None if rate_arm_body_m is None else np.asarray(rate_arm_body_m, float)
        self.al, self.F, self.M = alphas, Ftab, Mtab
        self.a0, self.h = float(alpha0_rad), history
        self.R = np.asarray(R_mbd_to_aero, float)            # MBD 축 → 공력 축
        self.clamped = 0

    def _eval(self, st, t):
        P, s, A, v, w = st.marker(self.m)
        Ar = self.R @ A @ self.R.T                           # 공력 축에서 본 몸체 회전
        th = pitch_angle(Ar)
        V = float(self.h.velocity(t))
        if self.arm is not None:
            vq = v + np.cross(w, A @ self.arm)               # ¾ 시위점 속도 (MBD 전역축, m/s)
            dz = float((self.R @ vq)[2])
        else:
            dz = float((self.R @ v)[2])
        a = self.a0 + th - dz / max(V, 1e-9)
        if a < self.al[0] or a > self.al[-1]:
            self.clamped += 1
        sfac = (V / self.h.V0) ** 2
        Fb = np.array([np.interp(a, self.al, self.F[:, k]) for k in range(3)]) * sfac
        Mb = np.array([np.interp(a, self.al, self.M[:, k]) for k in range(3)]) * sfac
        if self.cnc:                                         # M_nc = −πρb³V(½ − a)·α̇ (Theodorsen 비순환 항)
            q_rate = float((self.R @ w) @ (Ar @ np.array([0.0, 1.0, 0.0])))
            Mb[1] -= self.cnc * V * q_rate
        Fg = self.R.T @ (Ar @ Fb)                            # 공력 몸체 축 → 공력 전역 → MBD 전역
        Mg = self.R.T @ (Ar @ Mb)
        return Fg, Mg, s, a, th, V

    def apply(self, st, t, Q):
        from dynfem.mbd.forces import add_force, add_torque

        Fg, Mg, s, *_ = self._eval(st, t)
        add_force(Q, self.m.part, Fg, s)
        add_torque(Q, self.m.part, Mg)

    def measure(self, st, t):
        Fg, Mg, _, a, th, V = self._eval(st, t)
        out = {"alpha_eff_deg": np.degrees(a), "pitch_deg": np.degrees(th), "V_mps": V}
        for k, ax in enumerate("xyz"):
            out[f"F{ax}_N"] = Fg[k]
        for k, ax in enumerate("xyz"):
            out[f"M{ax}_Nm"] = Mg[k]
        return out

    def energy(self, st, t):
        return 0.0


# ================================================================== 구조 축약 강성
class LinearInterface:
    """유연 지지점 부품 ↔ 지면(구조 바닥) 사이 6×6 선형 강성·감쇠 (작은 변위).

    u = 점 변위, θ = 회전 벡터 (초기 자세 기준). 부품이 받는 힘 = −K·[u; θ] − C·[v; ω].
    구조가 연결 면에서 받는 하중 = 그 반대 (면 중심 기준 힘·모멘트)."""

    kind = "structure"

    def __init__(self, name, marker, P0, K, C):
        self.name, self.m = name, marker
        self.P0, self.K, self.C = np.asarray(P0, float), np.asarray(K, float), np.asarray(C, float)

    def _f(self, st):
        from dynfem.mbd.rigid import rotvec_from_mat

        P, s, A, v, w = st.marker(self.m)
        x = np.r_[P - self.P0, rotvec_from_mat(A @ self.m.axes)]
        xd = np.r_[v, w]
        return -(self.K @ x) - (self.C @ xd), s, x

    def apply(self, st, t, Q):
        from dynfem.mbd.forces import add_force, add_torque

        f, s, _ = self._f(st)
        add_force(Q, self.m.part, f[:3], s)
        add_torque(Q, self.m.part, f[3:])

    def measure(self, st, t):
        f, _, x = self._f(st)
        out = {}
        for k, ax in enumerate("xyz"):
            out[f"F{ax}_N"] = -f[k]                      # 구조가 받는 힘
        for k, ax in enumerate("xyz"):
            out[f"M{ax}_Nm"] = -f[3 + k]                 # 구조가 받는 모멘트 (면 중심)
        for k, ax in enumerate("xyz"):
            out[f"u{ax}_mm"] = x[k] * 1e3
        for k, ax in enumerate("xyz"):
            out[f"r{ax}_deg"] = np.degrees(x[3 + k])
        return out

    def energy(self, st, t):
        _, _, x = self._f(st)
        return 0.5 * x @ self.K @ x


def condense_stiffness(backend, log, unit_force=1000.0, unit_moment=1.0e6):
    """step_fea 모델을 연결 면 중심 1점으로 정적 축약 → 6×6 강성 (SI: N/m, N·m/rad, N/rad).

    단위 하중 6개(힘 x,y,z / 모멘트 x,y,z)를 연결 면에 걸고 (강성 행렬은 한 번 분해), 면 절점 변위에 강체 운동(평행이동 + 회전)을
    최소제곱으로 맞춰 유연도 행렬 C 를 만든 뒤 K = C⁻¹ (대칭화)."""
    SF, md = backend.SF, backend.model
    X, T, bd = md.X, md.T, md.bd
    D = SF.Dmat(float(backend.mat["E"]), float(backend.mat["nu"]))
    K, vol = SF.assemble(X, T, D)
    nodes = np.unique(bd["tri"][backend.mask])
    c = backend.center_m * 1e3                                      # mm
    r = X[nodes] - c
    G = np.zeros((3 * len(nodes), 6))                               # u_i = u0 + θ × r_i
    for i, ri in enumerate(r):
        G[3 * i:3 * i + 3, :3] = np.eye(3)
        G[3 * i:3 * i + 3, 3:] = -np.array([[0, -ri[2], ri[1]], [ri[2], 0, -ri[0]], [-ri[1], ri[0], 0]])
    F6 = []
    for j in range(6):
        load = {"name": "unit", "select": backend.where}
        if j < 3:
            load["force"] = [unit_force if k == j else 0.0 for k in range(3)]
        else:
            load["force"] = [0.0, 0.0, 0.0]
            load["moment"] = [unit_moment if k == j - 3 else 0.0 for k in range(3)]
        cfg = {"material": backend.mat, "supports": backend.inp["supports"], "loads": [load]}
        F, fixed, _, _ = SF.build_loads(cfg, X, T, bd, vol, backend.tol)
        F6.append(F)
    # 하중 6개를 한 번의 분해로 (희소 직접해법; 비틀림처럼 반복해법이 느린 경우에도 안정)
    import scipy.sparse.linalg as spla

    free = ~fixed
    Kf = K[free][:, free].tocsc()
    solve = spla.factorized(Kf)
    Cm = np.zeros((6, 6))
    for j, F in enumerate(F6):
        U = np.zeros_like(F)
        U[free] = solve(F[free])
        U3 = U.reshape(-1, 3)[nodes]
        x = np.linalg.lstsq(G, U3.ravel(), rcond=None)[0]           # [u0 (mm), θ (rad)]
        mag = unit_force if j < 3 else unit_moment * 1e-3            # N 또는 N·m
        Cm[:, j] = np.r_[x[:3] * 1e-3, x[3:]] / mag                  # m/N, rad/N, m/(N·m), rad/(N·m)
    del solve, Kf, K
    import gc

    gc.collect()                                                    # 분해 행렬 메모리 즉시 반환
    Cs = 0.5 * (Cm + Cm.T)
    asym = float(np.abs(Cm - Cm.T).max() / np.abs(Cm).max())
    Ks = np.linalg.inv(Cs)
    mass = float(vol.sum() * float(backend.mat.get("density", 7.85e-9)))   # t/mm³·mm³ → t
    log(f"  구조 축약: 연결 면 절점 {len(nodes)}개, 유연도 비대칭 {asym:.2e}, 구조 질량 {mass * 1e3:.4g} kg")
    return {"K": Ks, "C": Cs, "asymmetry": asym, "mass_kg": mass * 1e3}


def flexible_support(cfg, backend, cond, lu, log):
    """유연 지지점 부품 사양 (질량·관성), 감쇠 행렬."""
    fs = dict(cfg["structure"].get("flexible") or {})
    frac = float(fs.get("mass_fraction", 0.25))
    zeta = float(fs.get("damping_ratio", 0.02))
    L = LENGTH[lu]
    m = frac * cond["mass_kg"]
    bd, X = backend.model.bd, backend.model.X
    P = X[np.unique(bd["tri"][backend.mask])]
    ext = (P.max(0) - P.min(0)) * 1e-3                               # m
    J = m * np.array([ext[1] ** 2 + ext[2] ** 2, ext[0] ** 2 + ext[2] ** 2, ext[0] ** 2 + ext[1] ** 2]) / 12
    J = np.maximum(J, 1e-6 * m * max(ext.max(), 1e-3) ** 2)
    Mm = np.diag(np.r_[m, m, m, J])
    w2 = np.linalg.eigvals(np.linalg.solve(Mm, cond["K"])).real
    w1 = float(np.sqrt(np.max([w2.min(), 1e-12])))
    beta = 2 * zeta / w1
    log(f"  유연 지지점: 질량 {m:.4g} kg (구조의 {frac:g}), 1차 진동수 {w1 / 2 / np.pi:.4g} Hz, "
        f"강성 비례 감쇠 β = {beta:.3g} s (감쇠비 {zeta:g} @ 1차)")
    part = {"name": str(fs.get("part_name", "structure_top")), "mass": m,
            "cm": (backend.center_m / L).tolist(), "inertia": (J / L ** 2).tolist()}
    return part, beta * cond["K"], {"mass_kg": m, "f1_Hz": w1 / 2 / np.pi, "beta_s": beta, "zeta": zeta}


# ================================================================== MBD 단계 (양방향)
def run_mbd_stage_two_way(cfg, aero, backend, out_dir, log, quiet=True):
    """공력 표 요소 + 축약 구조 강성(유연 지지점)을 넣고 dynfem mbd 실행 → 구조가 받는 하중 시간이력."""
    import copy
    import os

    from dynfem.mbd.rigid import make_marker
    from dynfem.mbd.run import run_mbd

    from .config import LoadHistory, mbd_length_unit

    a2m, m2s = cfg["coupling"]["aero_to_mbd"], cfg["coupling"]["mbd_to_structure"]
    m = copy.deepcopy(cfg["mbd"]["input"])
    lu = mbd_length_unit(m)
    L = LENGTH[lu]
    dyn = (m.get("analysis") or {}).get("dynamic")
    if not dyn:
        raise ValueError("mbd.input.analysis.dynamic 이 필요합니다.")
    hist = LoadHistory(a2m["history"], aero["V0_mps"])
    al, Ft, Mt = aero_tables(aero["_res"], aero["roi"])
    log(f"  공력 표: α {np.degrees(al[0]):g}° ~ {np.degrees(al[-1]):g}° ({len(al)}개), "
        f"dCL/dα 기준 양력 기울기 {np.polyfit(al, Ft[:, 2], 1)[0]:.4g} N/rad")

    cond = condense_stiffness(backend, log)
    c_mbd = backend.center_m - m2s["translate"] * 1e-3                  # step_fea 는 mm
    part, Cd, info = flexible_support(cfg, backend, cond, lu, log)
    part["cm"] = (c_mbd / L).tolist()
    top = part["name"]

    # 구조 쪽 부품(보통 ground)에 붙어 있던 연결 조인트·힘 요소를 유연 지지점으로 옮김
    jspec = next((x for x in (m.get("joints") or []) if x.get("name") == m2s["joint"]), None)
    if jspec is None:
        raise ValueError(f"joint '{m2s['joint']}' 가 MBD 입력에 없습니다.")
    key = "j" if m2s["structure_side"] == "j" else "i"
    side = str(jspec.get(key, "ground"))
    pair = {str(jspec.get("i")), str(jspec.get("j", "ground"))}
    jspec[key] = top
    moved = [m2s["joint"]]
    names = m2s.get("include_forces", "auto")
    for f in (m.get("forces") or []):
        if f.get("type") not in ("spring", "torsion_spring", "bushing", "sforce"):
            continue
        if (names == "auto" and {str(f.get("i")), str(f.get("j", "ground"))} == pair) or \
                (names != "auto" and f.get("name") in names):
            for k in ("i", "j"):
                if str(f.get(k, "ground" if k == "j" else None)) == side:
                    f[k] = top
            moved.append(f["name"])
    m["parts"] = list(m.get("parts") or []) + [part]
    m["output"] = dict(m.get("output") or {}, dir=os.path.join(out_dir, "mbd"))
    log(f"  양방향: {moved} 를 '{side}' 대신 유연 지지점 '{top}' 에 연결")

    # 비순환 피치 감쇠: b = c/2, a = 힌지 위치(반시위 단위, 중앙 기준), 스팬 방향 적분 = 기준 스팬
    ref = aero["reference"]
    lo = np.asarray(aero["_res"].mesh.bbox[0], float)
    c_ref, span = float(ref["chord"]), float(ref["span"])
    b = c_ref / 2
    a_h = ((aero["point_aero_m"][0] - lo[0]) - b) / b
    cnc = np.pi * aero["rho"] * b ** 3 * (0.5 - a_h) * span if a2m.get("noncirculatory", True) else 0.0
    log(f"  비순환 피치 감쇠: 힌지 a = {a_h:+.3g} (반시위 단위), 계수 {cnc:.4g} N·m·s/rad per m/s"
        + ("" if cnc else " (끔)"))

    point = np.asarray(a2m["point"], float) * L
    arm = None
    if a2m.get("rate_point") is not None:
        arm = np.asarray(a2m["rate_point"], float) * L - point
    holder = {}

    def extra(sysm):
        parts = {p.name: p for p in sysm.parts}
        mk = make_marker(parts[a2m["part"]], point, name="aero_point")
        mt = make_marker(parts[top], c_mbd, name="structure_point")
        holder["aero"] = AeroTableLoad("aero", mk, arm, al, Ft, Mt, np.radians(aero["alpha_deg"]), hist,
                                       a2m["rotation"], pitch_damping=cnc)
        holder["iface"] = LinearInterface("structure_interface", mt, c_mbd, cond["K"], Cd)
        return [holder["aero"], holder["iface"]]

    log(f"  동역학 (양방향): 공력 = 표(α_eff) × (V/V0)², α_eff = α0 + 피치 − v_z(¾c)/V"
        + ("" if arm is not None else " (작용점 속도 사용)"))
    S, rec = run_mbd(m, quiet=quiet, extra_elements=extra)
    if holder["aero"].clamped:
        log(f"  [주의] 유효 받음각이 공력 표 범위를 벗어난 평가 {holder['aero'].clamped}회 (끝값 사용). "
            "coupling.aero_to_mbd.alpha_table 범위를 넓히세요.")
    d = rec.data
    t = np.asarray(rec.t)
    F = np.stack([d[f"structure_interface.F{a}_N"] for a in "xyz"], 1)
    Mc = np.stack([d[f"structure_interface.M{a}_Nm"] for a in "xyz"], 1)
    out = {"t": t, "factor": hist.factor(t), "velocity": hist.velocity(t), "history": hist.kind,
           "F_on_structure_N": F, "T_on_structure_Nm": Mc, "forces_included": moved[1:],
           "joint": m2s["joint"], "joint_location": c_mbd / L, "length_unit": lu, "summary": S, "rec": rec,
           "alpha_eff_deg": np.asarray(d["aero.alpha_eff_deg"]), "pitch_deg": np.asarray(d["aero.pitch_deg"]),
           "aero_F_N": np.stack([d[f"aero.F{a}_N"] for a in "xyz"], 1),
           "aero_M_Nm": np.stack([d[f"aero.M{a}_Nm"] for a in "xyz"], 1),
           "support_disp_mm": np.stack([d[f"structure_interface.u{a}_mm"] for a in "xyz"], 1),
           "support_rot_deg": np.stack([d[f"structure_interface.r{a}_deg"] for a in "xyz"], 1),
           "condensation": {"K": cond["K"], "asymmetry": cond["asymmetry"], "structure_mass_kg": cond["mass_kg"],
                            **info}, "mode": "two_way"}
    out["alpha_stall_deg"] = float(a2m.get("alpha_stall", 12.0))
    if out["alpha_eff_deg"].max() > out["alpha_stall_deg"] or out["alpha_eff_deg"].min() < -out["alpha_stall_deg"]:
        log(f"  [주의] 유효 받음각이 실속 경고 각 ±{out['alpha_stall_deg']:g}° 를 넘습니다 "
            f"(최대 {out['alpha_eff_deg'].max():.3g}°). 패널법은 실속을 모르므로 그 구간 하중은 과대평가될 수 있습니다.")
    ang = [k for k in d if k.startswith(f"{m2s['joint']}.angle_")]
    if ang:
        out["joint_angle"] = (ang[0].split("angle_")[1], np.asarray(d[ang[0]]))
    log(f"  동역학: 유효 받음각 {out['alpha_eff_deg'].min():.3g}° ~ {out['alpha_eff_deg'].max():.3g}°, "
        f"구조 최대 힘 {np.linalg.norm(F, axis=1).max():.5g} N, 최대 모멘트(면 중심) {np.linalg.norm(Mc, axis=1).max():.5g} N·m, "
        f"지지점 최대 변위 {np.abs(out['support_disp_mm']).max():.4g} mm, 최대 회전 {np.abs(out['support_rot_deg']).max():.3g}°")
    return out
