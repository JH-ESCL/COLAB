"""세 단계: 공력 → 다물체 동역학 → 구조 FEM. 각 단계는 해당 솔버를 그대로 호출하고
단계 사이 하중을 단위·좌표·작용점에 맞게 옮깁니다."""
from __future__ import annotations

import copy
import os
from types import SimpleNamespace

import numpy as np

from .config import LENGTH, LoadHistory, mbd_length_unit, struct_length_unit


# ================================================================== 1. 공력
def run_aero_stage(cfg, out_dir, log, make_plots=True):
    """STEP 형상 공력 해석. 반환: 작용점(= 모멘트 기준점) 기준 힘·모멘트 [N, N·m] (MBD 좌표축)."""
    from aero import load_config, run_analysis

    a2m = cfg["coupling"]["aero_to_mbd"]
    lu = mbd_length_unit(cfg["mbd"]["input"])
    R = a2m["rotation"]                                    # MBD 축 → 공력 해석 축
    p_aero = R @ (np.asarray(a2m["point"], float) * LENGTH[lu]) + np.asarray(a2m.get("aero_offset", [0, 0, 0]), float)
    raw = copy.deepcopy(cfg["aero"]["input"])
    ref = raw.setdefault("reference", {}) or {}
    raw["reference"] = ref
    ref["moment_center"] = p_aero.tolist()                 # 모멘트 = 하중 작용점 기준
    o = raw.setdefault("output", {}) or {}
    raw["output"] = o
    o["dir"] = os.path.join(out_dir, "aero")
    o.setdefault("show", False)
    acfg = load_config(raw)
    res = run_analysis(acfg, log=lambda m: log("  [aero] " + str(m)), make_plots=make_plots)
    roi = cfg["aero"]["roi"]
    if roi not in res.primary["coef"]:
        raise ValueError(f"aero.roi '{roi}' 가 공력 결과에 없습니다: {list(res.primary['coef'])}")
    c = res.primary["coef"][roi]
    F, M = np.asarray(c["F"], float), np.asarray(c["M"], float)
    out = {"roi": roi, "alpha_deg": float(res.primary["alpha"]), "V0_mps": float(res.state["V"]),
           "q0_Pa": float(res.state["q"]), "mach": float(res.state["M"]), "point_aero_m": p_aero,
           "F_aero_N": F, "M_aero_Nm": M, "F_N": R.T @ F, "M_Nm": R.T @ M,
           "CL": c["CL"], "CD": c["CD"], "Cm": c["Cm"], "panels": int(res.mesh.n),
           "reference": {k: (np.asarray(v).tolist() if k == "moment_center" else v) for k, v in res.ref.items()},
           "_res": res}
    log(f"  공력: α={out['alpha_deg']:g}°, V0={out['V0_mps']:.4g} m/s, q0={out['q0_Pa']:.4g} Pa, "
        f"CL={c['CL']:+.4f}, CD={c['CD']:+.5f}, Cm={c['Cm']:+.4f}")
    log(f"        작용점 하중 F={_v(out['F_N'])} N, M={_v(out['M_Nm'])} N·m")
    return out


# ================================================================== 2. 다물체 동역학
def run_mbd_stage(cfg, aero, out_dir, log, quiet=True):
    """공력 하중(동압 배율 시간이력 포함)을 외력으로 넣고 dynfem mbd 실행. 조인트 반력 시간이력 반환."""
    from dynfem.mbd.run import run_mbd

    a2m, m2s = cfg["coupling"]["aero_to_mbd"], cfg["coupling"]["mbd_to_structure"]
    m = copy.deepcopy(cfg["mbd"]["input"])
    lu = mbd_length_unit(m)
    L = LENGTH[lu]
    A = m.get("analysis") or {}
    dyn = A.get("dynamic")
    if not dyn:
        raise ValueError("mbd.input.analysis.dynamic 이 필요합니다 (반력 시간이력).")
    T_end = float((dyn if isinstance(dyn, dict) else {}).get("end_time", 1.0))
    hist = LoadHistory(a2m["history"], aero["V0_mps"])
    s = hist.expression(T_end)
    F, Mt = aero["F_N"], aero["M_Nm"] / L                  # N·m → N·(모델 길이)
    forces = list(m.get("forces") or [])
    common = {"part": a2m["part"], "point": list(map(float, a2m["point"])), "frame": a2m["frame"]}
    forces.append({"name": "aero_force", "type": "force", **common,
                   "function": [f"{F[k]:.9g}*{s}" for k in range(3)]})
    forces.append({"name": "aero_moment", "type": "torque", **common,
                   "function": [f"{Mt[k]:.9g}*{s}" for k in range(3)]})
    m["forces"] = forces
    o = dict(m.get("output") or {})
    o["dir"] = os.path.join(out_dir, "mbd")
    m["output"] = o
    log(f"  동역학: 공력 하중을 부품 '{a2m['part']}' 의 점 {a2m['point']} {lu} 에 "
        f"({'부품과 함께 회전' if a2m['frame'] == 'part' else '고정 방향'}), 배율 이력 '{hist.kind}'")
    S, rec = run_mbd(m, quiet=quiet)
    if rec is None:
        raise RuntimeError("동역학 결과가 없습니다.")

    j = m2s["joint"]
    if f"{j}.Fx_N" not in rec.data:
        names = sorted({k.split(".")[0] for k in rec.data if k.endswith(".Fx_N")})
        raise ValueError(f"coupling.mbd_to_structure.joint '{j}' 가 MBD 결과에 없습니다: {names}")
    t = np.asarray(rec.t)
    Fr = np.stack([rec.data[f"{j}.F{a}_N"] for a in "xyz"], 1)
    Tr = np.stack([rec.data[f"{j}.T{a}_N{lu}"] for a in "xyz"], 1) * L       # N·m
    loc = None
    for item in (m.get("joints") or []):
        if item.get("name") == j:
            loc = np.asarray(item["location"], float)
    if loc is None:
        raise ValueError(f"joint '{j}' 의 location 을 MBD 입력에서 찾지 못했습니다.")
    sign = -1.0 if m2s["structure_side"] == "j" else 1.0   # 반력은 I 부품이 받는 값 → J 쪽은 부호 반대
    Fs, Ts = sign * Fr, sign * Tr
    # 같은 두 부품을 잇는 힘 요소(스프링·비틀림 스프링·부싱 등)도 연결부를 통해 구조로 전달
    jspec = next(x for x in (m.get("joints") or []) if x.get("name") == j)
    pair = {str(jspec.get("i")), str(jspec.get("j", "ground"))}
    side = str(jspec.get("j", "ground")) if m2s["structure_side"] == "j" else str(jspec.get("i"))
    names = m2s.get("include_forces", "auto")
    if names == "auto":
        names = [f["name"] for f in (cfg["mbd"]["input"].get("forces") or [])
                 if f.get("type") in ("spring", "torsion_spring", "bushing", "sforce")
                 and {str(f.get("i")), str(f.get("j", "ground"))} == pair]
    if names:
        Fe, Te = _element_loads(m, rec, names, side, loc * L, log)
        Fs, Ts = Fs + Fe, Ts + Te
        log(f"  동역학: 연결부 힘 요소 {names} 의 하중도 구조로 전달")
    out = {"t": t, "factor": hist.factor(t), "velocity": hist.velocity(t), "history": hist.kind,
           "F_on_structure_N": Fs, "T_on_structure_Nm": Ts, "forces_included": list(names),
           "joint": j, "joint_location": loc, "length_unit": lu, "summary": S, "rec": rec}
    ang = [k for k in rec.data if k.startswith(f"{j}.angle_")]
    if ang:
        out["joint_angle"] = (ang[0].split("angle_")[1], np.asarray(rec.data[ang[0]]))
    log(f"  동역학: 최대 반력 |F| {np.linalg.norm(Fr, axis=1).max():.5g} N, "
        f"|T| {np.linalg.norm(Tr, axis=1).max():.5g} N·m (조인트 '{j}')")
    return out


def _element_loads(m_cfg, rec, names, side, P, log):
    """힘 요소들이 구조 쪽 부품(side)에 주는 힘 [N] 과 점 P [m] 기준 모멘트 [N·m] 시간이력.

    작용-반작용 요소이므로 '반대쪽' 부품이 받는 일반화 힘의 부호를 바꿔 구합니다."""
    from dynfem.mbd.model import build_model

    sysm = build_model(m_cfg, log=lambda *_: None)
    els = {e.name: e for e in sysm.elements}
    bad = [n for n in names if n not in els]
    if bad:
        raise ValueError(f"include_forces {bad} 가 MBD 모델에 없습니다: {list(els)}")
    F = np.zeros((len(rec.t), 3))
    T = np.zeros((len(rec.t), 3))
    for k, (tk, y) in enumerate(zip(rec.t, rec.Y)):
        st = sysm.state(y)
        for n in names:
            e = els[n]
            pi, pj = e.mi.part, e.mj.part
            if side not in (pi.name, pj.name) or pi.name == pj.name:
                raise ValueError(f"힘 요소 '{n}' 는 구조 쪽 부품 '{side}' 에 연결되어 있지 않습니다.")
            other = pj if pi.name == side else pi
            Q = np.zeros(6 * sysm.nb)
            e.apply(st, tk, Q)
            i = other.index
            f, tau = Q[6 * i:6 * i + 3], Q[6 * i + 3:6 * i + 6]
            F[k] -= f
            T[k] -= tau + np.cross(st.r[i] - P, f)
    return F, T


# ================================================================== 3. 구조 FEM
def interface_center(st_input, where):
    """구조 STEP 에서 `where` 로 고른 면들의 면적 가중 중심 [m] 과 면 번호."""
    from dynfem.config import LENGTH_UNITS
    from dynfem.geometry import geometry_info, gmsh_session, load_step
    from dynfem.loads import select_surfaces

    base = st_input.get("_base_dir", ".")
    g = st_input["geometry"]
    path = g["step_file"] if os.path.isabs(g["step_file"]) else os.path.join(base, g["step_file"])
    scale = LENGTH_UNITS[str(g.get("unit", "mm")).lower()]
    with gmsh_session() as gm:
        load_step(gm, path)
        surfs, _ = geometry_info(gm)
    tags = select_surfaces(SimpleNamespace(surfaces=surfs), where, scale, "연동 하중 면")
    by = {s.tag: s for s in surfs}
    a = np.array([by[t].area for t in tags])
    c = np.array([by[t].centroid for t in tags])
    return (a[:, None] * c).sum(0) / a.sum(), tags


def pick_instants(t, F, Mface, spec):
    """임계 시각 선택: max_force(|F| 최대), max_moment(면 중심 기준 |M| 최대), 숫자(그 시각)."""
    out = []
    for s in spec:
        if s == "max_force":
            k = int(np.argmax(np.linalg.norm(F, axis=1)))
        elif s == "max_moment":
            k = int(np.argmax(np.linalg.norm(Mface, axis=1)))
        elif isinstance(s, (int, float)):
            k = int(np.argmin(np.abs(t - float(s))))
        else:
            raise ValueError(f"instants 항목 '{s}' 미지원 (max_force / max_moment / 시각 숫자)")
        label = s if isinstance(s, str) else f"t={float(s):g}s"
        if k not in [o["index"] for o in out]:
            out.append({"label": label, "index": k, "time": float(t[k])})
        else:
            next(o for o in out if o["index"] == k)["label"] += "+" + label
    return out


def run_structure_stage(cfg, mbd, out_dir, log, quiet=True):
    """임계 시각마다 조인트 반력을 구조 모델의 연결 면에 정적 하중(힘 + 모멘트)으로 넣어 응력 계산."""
    from dynfem.run import run as run_fem

    m2s = cfg["coupling"]["mbd_to_structure"]
    base_in = cfg["structure"]["input"]
    su = struct_length_unit(base_in)
    Ls, Lm = LENGTH[su], LENGTH[mbd["length_unit"]]
    c_m, tags = interface_center(base_in, m2s["where"])
    P_m = mbd["joint_location"] * Lm + m2s["translate"] * Ls          # 조인트 위치 (구조 좌표, m)
    F, T = mbd["F_on_structure_N"], mbd["T_on_structure_Nm"]
    Mface = T + np.cross(P_m - c_m, F)                                # 면 중심 기준 모멘트 [N·m]
    log(f"  구조: 연결 면 {tags}, 면 중심 {_v(c_m / Ls)} {su}, 조인트 위치 {_v(P_m / Ls)} {su}")
    inst = pick_instants(mbd["t"], F, Mface, m2s["instants"])
    cases = []
    for ins in inst:
        k = ins["index"]
        st = copy.deepcopy(base_in)
        loads = list(st.get("loads") or [])
        loads.append({"name": "joint_force", "type": "force", "where": m2s["where"],
                      "vector": F[k].tolist(), "time": {"type": "constant"}})
        loads.append({"name": "joint_moment", "type": "moment", "where": m2s["where"],
                      "vector": Mface[k].tolist(), "time": {"type": "constant"}})
        st["loads"] = loads
        st["analysis"] = {"static": {"multiplier": "peak"}}
        probes = list(st.get("probes") or [])
        probes.append({"name": "interface", "point": (c_m / Ls).tolist()})
        st["probes"] = probes
        od = os.path.join(out_dir, "structure", _safe(ins["label"]))
        o = dict(st.get("output") or {})
        o["dir"] = od
        st["output"] = o
        log(f"  구조 [{ins['label']}] t={ins['time']:.4g} s: F={_v(F[k])} N, M(면 중심)={_v(Mface[k])} N·m")
        S = run_fem(st, quiet=quiet)
        s = S["static"]
        sf = s.get("safety_factor") or {}
        case = {**ins, "F_N": F[k].tolist(), "M_face_Nm": Mface[k].tolist(),
                "max_von_mises_MPa": s["max_von_mises_MPa"], "max_vm_location": s["max_vm_location"],
                "max_displacement": s["max_displacement"], "interface_displacement": s["probes"]["interface"],
                "reactions_N": s["reactions_N"], "safety_factor": sf, "dir": od, "mesh": S.get("mesh")}
        log(f"        최대 von Mises {s['max_von_mises_MPa']:.5g} MPa, 최대 변위 {s['max_displacement']:.5g} {su}"
            + "".join(f", 안전계수({n}) {v['safety_factor']:.3g}" for n, v in sf.items()))
        if cfg["structure"].get("beam_check"):
            case["beam_check"] = beam_check(cfg["structure"]["beam_check"], F[k], Mface[k], su, base_in)
            b = case["beam_check"]
            log(f"        보 이론: 끝단 변위 {b['tip_disp']:.5g} {su} (FE {case['interface_displacement'][b['_k']]:.5g}), "
                f"뿌리 공칭 굽힘+축응력 {b['sigma_root_MPa']:.5g} MPa")
        cases.append(case)
    return {"cases": cases, "interface_center_m": c_m, "interface_surfaces": tags, "M_face_Nm": Mface,
            "length_unit": su}


def beam_check(spec, F, Mtip, su, st_input):
    """외팔보(뿌리 고정, 끝단 = 연결 면) 이론값: 굽힘축 방향 끝단 변위, 뿌리 공칭 응력.

    spec: {A, I, c, length (구조 단위), axis: 기둥 축 x|y|z, bending: 굽힘 모멘트 축 x|y|z, E [Pa] (기본 재료)}
    """
    ax = "xyz".index(spec.get("axis", "z"))
    bx = "xyz".index(spec.get("bending", "y"))
    dx = 3 - ax - bx                                    # 처짐 방향
    Ls = LENGTH[su]
    A, I, c, Lb = (float(spec[k]) for k in ("A", "I", "c", "length"))
    A, I, c, Lb = A * Ls ** 2, I * Ls ** 4, c * Ls, Lb * Ls
    E = float(spec.get("E") or (st_input.get("materials") or [{}])[0].get("E", 210e9))
    e = np.zeros(3)
    e[ax] = Lb
    sgn = np.cross(np.eye(3)[ax], np.eye(3)[dx])[bx]   # 끝단 모멘트(bx 축)가 dx 방향 처짐을 만드는 부호
    d_tip = F[dx] * Lb ** 3 / (3 * E * I) + sgn * Mtip[bx] * Lb ** 2 / (2 * E * I)
    M_root = Mtip + np.cross(e, F)                       # 뿌리 = 끝단 − e
    sig = abs(F[ax]) / A + abs(M_root[bx]) * c / I
    return {"tip_disp": d_tip / Ls, "sigma_root_MPa": sig / 1e6, "M_root_Nm": M_root.tolist(),
            "direction": "xyz"[dx], "_k": dx}


def _v(a):
    return "(" + ", ".join(f"{x:.5g}" for x in np.asarray(a, float)) + ")"


def _safe(s):
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(s))
