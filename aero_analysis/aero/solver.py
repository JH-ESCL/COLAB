"""해석 실행: 메시 → 유동 해석(받음각별) → 하중/계수 → 파일·그림 출력."""
import csv
import json
import os
import time

import numpy as np

from . import auto, loads, newtonian, panel, roi as roi_mod, viscous
from .config import flow_state, freestream_dir
from .geometry import load_step


def choose_method(method, M, log):
    if method != "auto":
        return method
    if M < 0.85:
        if M > 0.7:
            log(f"  [주의] M={M:.2f}: 아음속 패널법의 압축성 보정 신뢰도가 낮아지는 영역입니다.")
        return "panel"
    if M < 1.2:
        log(f"  [주의] M={M:.2f} 천음속: 이 도구의 두 방법 모두 정확하지 않습니다. "
            f"{'패널법' if M < 1 else '수정 Newton법'}으로 계산합니다. CFD를 권장합니다.")
        return "panel" if M < 1.0 else "newtonian"
    if M < 3.0:
        log(f"  [주의] M={M:.2f}: 수정 Newton법은 M>3 극초음속에서 정확도가 좋습니다. 경향 파악용으로 쓰세요.")
    return "newtonian"


class Results:
    """해석 결과 묶음 (plots 모듈이 사용)."""

    def __init__(self, cfg, mesh, state, ref, method, masks):
        self.cfg, self.mesh, self.state, self.ref = cfg, mesh, state, ref
        self.method, self.masks = method, masks
        self.cases = []
        self.primary = None


class Cancelled(Exception):
    """GUI 에서 '중지'를 누르면 발생."""


def run_analysis(cfg, log=print, make_plots=True, mesh=None, progress=None, cancel=None):
    """해석 실행.

    mesh     : 이미 만든 SurfaceMesh (GUI 미리보기 메시 재사용). None 이면 STEP 에서 생성
    progress : progress(0~1, 설명) 콜백
    cancel   : cancel() 이 True 를 돌려주면 단계 사이에서 Cancelled 예외로 중단
    """
    t0 = time.time()
    out_dir = cfg["output"]["dir"]
    os.makedirs(out_dir, exist_ok=True)

    def step(frac, msg):
        if cancel is not None and cancel():
            raise Cancelled("사용자가 해석을 중지했습니다.")
        if progress is not None:
            progress(frac, msg)

    step(0.0, "STEP 읽기·메시 생성")
    log(f"[1/4] STEP 읽기·메시 생성: {cfg['geometry']['step_file']}")
    if mesh is None:
        mesh = load_step(cfg["geometry"], log, refine=cfg["roi"])
    else:
        log("  (미리 만든 메시 사용)")
    log("  " + mesh.summary())
    if mesh.open_edges:
        log(f"  [주의] 열린 모서리 {mesh.open_edges}개: 닫힌 솔리드가 아니면 패널법 결과가 부정확합니다."
            " geometry.heal: true 를 시도해 보세요.")

    state = flow_state(cfg["flow"])
    method = choose_method(cfg["analysis"]["method"], state["M"], log)
    cfg = auto.resolve(cfg, mesh, method, log)          # auto 값 → 형상에 맞는 값
    gcfg = cfg["analysis"].get("ground") or {}
    if gcfg.get("enabled") and auto.is_contact(gcfg.get("z")):
        if method != "panel":
            raise ValueError("ground.z = contact(땅에 붙은 물체)는 패널법(아음속)에서만 쓸 수 있습니다.")
        mesh, gcfg["z"] = auto.remove_ground_contact(mesh, log)
    ref = loads.default_reference(mesh, cfg["reference"])
    if mesh.n > 12000:
        log(f"  [주의] 패널 {mesh.n}개: 영향계수 행렬에 약 {2 * 8 * mesh.n ** 2 / 2**30:.1f} GB 메모리가 필요합니다.")
    log(f"  자유류: M={state['M']:.3f}, V={state['V']:.2f} m/s, ρ={state['rho']:.4f} kg/m³, "
        f"q={state['q']:.1f} Pa, Re/m={state['rho'] * state['V'] / state['mu']:.3e}")
    log(f"  기준값: S={ref['area']:.4g} m², c={ref['chord']:.4g} m, b={ref['span']:.4g} m, "
        f"모멘트 기준점={np.round(ref['moment_center'], 4).tolist()}")
    gz = panel.ground_z(cfg, mesh)
    if gz is not None:
        zmin = float(mesh.nodes[:, 2].min())
        h_low = zmin - auto.auto_ground_z(mesh)                 # 바닥 근처 패널 크기
        log(f"  지면 z = {gz:.4g} m, 형상 최저점 z = {zmin:.4g} m (지상고 {zmin - gz:.4g} m)")
        contact = hasattr(mesh, "removed")
        if zmin <= gz - (1e-4 * mesh.length if contact else 0.0) or (zmin <= gz and not contact):
            raise ValueError(f"형상이 지면(z = {gz:g} m)에 닿거나 아래로 내려갑니다 (최저 z = {zmin:.4g} m). "
                             "지면 z 를 auto 로 두거나 형상 최저점보다 낮추세요. "
                             "위·아래 방향이 맞는지(geometry.orientation.up)도 확인하세요.")
        if not contact and zmin - gz < 0.7 * h_low:
            log(f"  [주의] 지상고({zmin - gz:.3g} m)가 바닥 근처 패널 크기({h_low:.3g} m)에 비해 작습니다. "
                "바닥면 ROI 에 mesh_size 를 작게 주세요.")
        if method == "newtonian":
            log("  [주의] 수정 Newton법에서는 지면 효과를 고려하지 않습니다.")
    bp = cfg["analysis"].get("base_pressure") or {}
    masks = {"total": np.ones(mesh.n, bool)}
    masks.update(roi_mod.select_all(mesh, cfg["roi"], log))
    for k, m in masks.items():
        if k != "total":
            log(f"  ROI '{k}': 패널 {m.sum()}개, 면적 {mesh.area[m].sum():.4g} m²")

    res = Results(cfg, mesh, state, ref, method, masks)
    alpha0 = float(cfg["flow"]["alpha"])
    beta = float(cfg["flow"]["beta"])
    alphas = cfg["flow"]["alpha_sweep"] or []
    alphas = sorted(set([float(a) for a in alphas] + [alpha0]))
    if gz is not None and method == "panel" and any(abs(a) > 1e-9 for a in alphas):
        if abs(alpha0) > 1e-9:
            raise ValueError("지면 효과는 받음각 0° 에서만 계산할 수 있습니다 (자유류가 지면과 평행). "
                             "차체 자세(피치)는 geometry.orientation.rotate_deg 의 y 값으로 형상을 돌려 주세요.")
        log("  [주의] 지면 효과: 받음각 0° 이외의 스윕 값은 건너뜁니다.")
        alphas = [0.0]

    log(f"[2/4] 유동 해석: {'소스-더블릿 패널법' if method == 'panel' else '수정 Newton법'}, "
        f"받음각 {alphas} deg, 옆미끄럼각 {beta} deg")
    step(0.15, "영향계수 행렬 계산")
    solver = panel.PanelSolver(mesh, cfg, log) if method == "panel" else None
    a_cfg = cfg["analysis"]
    for ia, a in enumerate(alphas):
        step(0.3 + 0.55 * ia / len(alphas), f"유동 해석 α = {a:g}°")
        vhat = freestream_dir(a, beta)
        if method == "panel":
            V, cp0, _ = solver.solve(vhat)
            cp = panel.compressibility(cp0, state["M"], state["gamma"], a_cfg["compressibility"])
        else:
            V, cp, _ = newtonian.solve(mesh, vhat, state["M"], state["gamma"], a_cfg["newtonian_shadow"])
        base_mask = None
        if bp.get("enabled"):
            # 뒤를 향한 면 (법선과 자유류 사이 각 < max_angle) = 박리 후류 → 경험적 Cp
            base_mask = mesh.normal @ vhat > np.cos(np.radians(bp.get("max_angle_deg", 30.0)))
            cp = cp.copy()
            cp[base_mask] = float(bp.get("cp", -0.2))
            if ia == 0:
                log(f"  경험적 후면 압력: 뒤를 향한 패널 {base_mask.sum()}개 "
                    f"(면적 {mesh.area[base_mask].sum():.4g} m²) 에 Cp = {bp.get('cp', -0.2)}")
        if a_cfg["viscous"]:
            tau, cf, rex = viscous.skin_friction(mesh, vhat, V, state, a_cfg["transition_re"])
            if base_mask is not None:          # 박리 영역에는 벽 마찰이 거의 없음
                tau[base_mask] = 0.0
                cf = np.where(base_mask, 0.0, cf)
        else:
            tau, cf, rex = None, np.zeros(mesh.n), np.zeros(mesh.n)
        Fp, Ff = loads.panel_forces(mesh, cp, tau, state["q"])
        coef = {k: loads.coefficients(mesh, m, Fp, Ff, ref, state["q"], a, vhat)
                for k, m in masks.items() if m.any()}
        for k, m in masks.items():
            if m.any():
                coef[k].update(cp_min=float(cp[m].min()), cp_max=float(cp[m].max()),
                               cp_mean=float((cp[m] * mesh.area[m]).sum() / mesh.area[m].sum()))
        if method == "panel" and len(solver.te_nodes) and gz is None:
            beta_pg = np.sqrt(max(1 - state["M"] ** 2, 1e-6))
            Di, Lt = panel.trefftz(mesh, solver.wA, solver.wB, solver.wT, solver.last_mu, vhat,
                                   solver.last_wdir)
            # 압축성: 순환(양력) ∝ 1/β 로 근사 보정, 유도항력 ∝ CL² 이므로 1/β²
            ct = coef["total"]
            ct["CL_trefftz"] = Lt / ref["area"] / beta_pg
            ct["CDi_trefftz"] = Di / ref["area"] / beta_pg ** 2
            ct["CD_trefftz_total"] = ct["CDi_trefftz"] + ct["CD_f"]
        case = {"alpha": a, "beta": beta, "vhat": vhat, "V": V, "cp": cp, "cf": cf, "re_x": rex,
                "Fp": Fp, "Ff": Ff, "coef": coef}
        res.cases.append(case)
        if a == alpha0:
            res.primary = case
        c = coef["total"]
        msg = (f"  α={a:6.2f}°  CL={c['CL']:+.4f}  CD={c['CD']:+.5f} (압력 {c['CD_p']:+.5f}, "
               f"마찰 {c['CD_f']:+.5f})  Cm={c['Cm']:+.4f}")
        if "CDi_trefftz" in c:
            msg += f"  | Trefftz: CL={c['CL_trefftz']:+.4f} CDi={c['CDi_trefftz']:.5f}"
        log(msg)
    if method == "panel":
        cpc = panel.cp_critical(state["M"])
        if np.isfinite(cpc) and res.primary["cp"].min() < cpc:
            log(f"  [주의] 최소 Cp {res.primary['cp'].min():.2f} < 임계 Cp* {cpc:.2f}: "
                "국부 초음속 영역이 있어 아음속 패널법 가정이 깨집니다.")

    step(0.88, "결과 저장")
    log("[3/4] 결과 파일 저장")
    _write_outputs(res, out_dir, log)
    if make_plots:
        step(0.92, "그림 출력")
        log("[4/4] matplotlib 그림 출력")
        from . import plots
        plots.make_all(res, log)
    if progress is not None:
        progress(1.0, "완료")
    log(f"완료 ({time.time() - t0:.1f} s) → {out_dir}")
    return res


def _write_outputs(res, out_dir, log):
    st = {k: float(v) for k, v in res.state.items()}
    a = res.cfg["analysis"]
    summary = {"method": res.method, "freestream": st, "reference": res.ref,
               "settings": {"body_type": a.get("body_type"), "lifting": a.get("lifting"),
                            "ground": a.get("ground"), "base_pressure": a.get("base_pressure")},
               "mesh": {"panels": res.mesh.n, "nodes": len(res.mesh.nodes)},
               "cases": [{"alpha": c["alpha"], "beta": c["beta"], "coefficients": c["coef"]}
                         for c in res.cases]}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2,
                  default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))
    keys = ["CL", "CD", "CD_p", "CD_f", "CY", "Cl", "Cm", "Cn", "L/D", "L", "D", "Y",
            "cp_min", "cp_max", "area", "panels", "CL_trefftz", "CDi_trefftz", "CD_trefftz_total"]
    with open(os.path.join(out_dir, "coefficients.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["region", "alpha_deg", "beta_deg"] + keys)
        for c in res.cases:
            for reg, co in c["coef"].items():
                w.writerow([reg, c["alpha"], c["beta"]] + [co.get(k, "") for k in keys])
    if res.cfg["output"]["save_panels_csv"]:
        m, c = res.mesh, res.primary
        cols = [m.centroid, m.normal, m.area[:, None], m.face[:, None], c["cp"][:, None],
                c["cf"][:, None], c["Fp"] + c["Ff"]]
        cols += [res.masks[k][:, None].astype(int) for k in res.masks if k != "total"]
        head = ["x", "y", "z", "nx", "ny", "nz", "area", "face", "cp", "cf", "Fx", "Fy", "Fz"]
        head += [f"roi_{k}" for k in res.masks if k != "total"]
        np.savetxt(os.path.join(out_dir, "panels.csv"), np.hstack(cols), delimiter=",",
                   header=",".join(head), comments="", fmt="%.6g")
    log(f"  summary.json, coefficients.csv{', panels.csv' if res.cfg['output']['save_panels_csv'] else ''}")
