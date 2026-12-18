"""연동 해석 실행: 공력 → 다물체 동역학 → 구조 FEM → 그림·summary.json·report.md."""
from __future__ import annotations

import json
import os
import time

import numpy as np

from .config import load_coupled_config
from .stages import make_structure_backend, run_aero_stage, run_mbd_stage, run_structure_stage


class _Log:
    def __init__(self, path, quiet=False):
        self.path, self.quiet, self.lines = path, quiet, []

    def __call__(self, msg):
        msg = str(msg)
        self.lines.append(msg)
        if not self.quiet:
            print(msg, flush=True)

    def save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("\n".join(self.lines) + "\n")


def run_coupled(config, quiet=False, make_plots=None):
    """연동 해석 실행. config: YAML/JSON 경로 또는 dict. 반환: 결과 요약 dict."""
    cfg = load_coupled_config(config)
    od = cfg["output"]["dir"]
    os.makedirs(od, exist_ok=True)
    plots = cfg["output"]["plots"] if make_plots is None else make_plots
    log = _Log(os.path.join(od, "log.txt"), quiet)
    t0 = time.time()
    log(f"연동 해석 '{cfg['name']}' → {od}")

    log("[1/3] 공력 해석 (aero_analysis)")
    aero = run_aero_stage(cfg, od, log, make_plots=plots)
    if cfg["coupling"]["mode"] == "two_way":
        from .two_way import run_mbd_stage_two_way

        log("[2/3] 양방향: 구조 축약(step_fea) + 공력 표 + 다물체 동역학 (dynfem mbd) 동시 적분")
        backend = make_structure_backend(cfg, log)
        mbd = run_mbd_stage_two_way(cfg, aero, backend, od, log, quiet=True)
    else:
        log("[2/3] 다물체 동역학 (dynfem mbd)")
        backend = None
        mbd = run_mbd_stage(cfg, aero, od, log, quiet=True)
    log(f"[3/3] 구조 FEM 정적 해석 ({cfg['structure']['solver']}, 임계 시각 응력 복원)")
    struct = run_structure_stage(cfg, mbd, od, log, quiet=True, backend=backend)

    files = []
    if plots:
        from . import plots as P

        files = P.make_all(od, aero, mbd, struct, cfg["output"]["dpi"])
    S = _summary(cfg, aero, mbd, struct)
    S["elapsed_s"] = time.time() - t0
    with open(os.path.join(od, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(_jsonable(S), f, indent=2, ensure_ascii=False)
    _report(od, S, files)
    worst = max(struct["cases"], key=lambda c: c["max_von_mises_MPa"])
    log(f"완료 ({S['elapsed_s']:.1f} s). 최대 von Mises {worst['max_von_mises_MPa']:.5g} MPa "
        f"@ {worst['label']} (t={worst['time']:.4g} s)")
    log.save()
    S["_stages"] = {"aero": aero, "mbd": mbd, "structure": struct}
    return S


def _summary(cfg, aero, mbd, struct):
    lu, su = mbd["length_unit"], struct["length_unit"]
    F = mbd["F_on_structure_N"]
    return {
        "name": cfg["name"],
        "mode": cfg["coupling"]["mode"],
        "aero": {k: aero[k] for k in ("roi", "alpha_deg", "V0_mps", "q0_Pa", "mach", "CL", "CD", "Cm", "panels",
                                      "reference")}
                | {"application_point_m": aero["point_aero_m"], "F_N": aero["F_N"], "M_Nm": aero["M_Nm"]},
        "mbd": {"history": mbd["history"], "joint": mbd["joint"], "length_unit": lu,
                "end_time_s": float(mbd["t"][-1]), "steps": len(mbd["t"]),
                "max_load_factor": float(mbd["factor"].max()),
                "max_joint_force_N": float(np.linalg.norm(F, axis=1).max()),
                "max_joint_torque_Nm": float(np.linalg.norm(mbd["T_on_structure_Nm"], axis=1).max()),
                "quasi_static_joint_force_N": F[0],
                **(_daf(cfg, aero, mbd, struct) if mbd.get("mode") != "two_way" else _two_way_info(mbd, struct)),
                "verify": mbd["summary"].get("verify"),
                "max_constraint_error": mbd["summary"].get("dynamic", {}).get("max_constraint_error")},
        "structure": {"solver": struct["solver"], "length_unit": su, "interface_surfaces": struct["interface_surfaces"],
                      "interface_center": struct["interface_center_m"] / _L(su),
                      "cases": [{k: v for k, v in c.items() if k not in ("index",)} for c in struct["cases"]]},
    }


def _two_way_info(mbd, struct):
    c = mbd["condensation"]
    return {"max_interface_moment_Nm": float(np.linalg.norm(struct["M_face_Nm"], axis=1).max()),
            "alpha_eff_deg": [float(mbd["alpha_eff_deg"].min()), float(mbd["alpha_eff_deg"].max())],
            "alpha_eff_t0_deg": float(mbd["alpha_eff_deg"][0]),
            "pitch_max_deg": float(np.abs(mbd["joint_angle"][1]).max()) if "joint_angle" in mbd else None,
            "alpha_stall_deg": mbd["alpha_stall_deg"],
            "support_disp_max_mm": float(np.abs(mbd["support_disp_mm"]).max()),
            "support_rot_max_deg": float(np.abs(mbd["support_rot_deg"]).max()),
            "condensation": {"structure_mass_kg": c["structure_mass_kg"], "lumped_mass_kg": c["mass_kg"],
                             "f1_Hz": c["f1_Hz"], "damping_beta_s": c["beta_s"], "flexibility_asymmetry": c["asymmetry"],
                             "K_SI": c["K"]}}


def _daf(cfg, aero, mbd, struct):
    """동적 증폭 = 최대 하중 / 준정적 하중의 최대. 준정적 = t=0 하중 + 공력 하중 × (s(t) − s(0))."""
    from .config import LENGTH

    ds = mbd["factor"] - mbd["factor"][0]
    F, Mf = mbd["F_on_structure_N"], struct["M_face_Nm"]
    m2s = cfg["coupling"]["mbd_to_structure"]
    Pa = (np.asarray(cfg["coupling"]["aero_to_mbd"]["point"], float) * LENGTH[mbd["length_unit"]]
          + m2s["translate"] * LENGTH[struct["length_unit"]])
    Fa = aero["F_N"]
    Ma = aero["M_Nm"] + np.cross(Pa - struct["interface_center_m"], Fa)
    Fq = F[0] + np.outer(ds, Fa)
    Mq = Mf[0] + np.outer(ds, Ma)
    n = lambda a: np.linalg.norm(a, axis=1).max()  # noqa: E731
    return {"max_interface_moment_Nm": float(n(Mf)),
            "dynamic_amplification_force": float(n(F) / max(n(Fq), 1e-30)),
            "dynamic_amplification_moment": float(n(Mf) / max(n(Mq), 1e-30))}


def _L(u):
    from .config import LENGTH

    return LENGTH[u]


def _report(od, S, files):
    a, m, s = S["aero"], S["mbd"], S["structure"]
    su = s["length_unit"]
    L = [f"# 연동 해석 보고서 — {S['name']}", "",
         (f"단방향 연동: **공력(패널법) → 다물체 동역학(dynfem mbd) → 구조 FEM({s['solver']} 정적)**"
          if S.get("mode") != "two_way" else
          f"양방향 연동: **공력(받음각 표) ⇄ 다물체 동역학(dynfem mbd) ⇄ 구조({s['solver']} 6×6 축약)** 를 매 시간 단계 함께 적분, "
          f"임계 시각 응력은 전체 {s['solver']} 모델로 복원"), "",
         "## 1. 공력", "",
         "| 항목 | 값 |", "|---|---|",
         f"| 받음각 / 자유류 속도 / 동압 | {a['alpha_deg']:g}° / {a['V0_mps']:.4g} m/s / {a['q0_Pa']:.4g} Pa |",
         f"| 영역 (ROI) / 패널 수 | {a['roi']} / {a['panels']} |",
         f"| CL / CD / Cm (작용점 기준) | {a['CL']:+.4f} / {a['CD']:+.5f} / {a['Cm']:+.4f} |",
         f"| 작용점 하중 F [N] | {_fv(a['F_N'])} |",
         f"| 작용점 모멘트 M [N·m] | {_fv(a['M_Nm'])} |", "",
         "![공력 Cp](aero/01_surface_cp.png)", "",
         "## 2. 다물체 동역학", "",
         "| 항목 | 값 |", "|---|---|",
         f"| 하중 배율 이력 / 최대 동압 배율 | {m['history']} / {m['max_load_factor']:.4g} |",
         f"| 해석 시간 / 출력 스텝 | {m['end_time_s']:g} s / {m['steps']} |",
         f"| 구조로 전달되는 최대 힘 / 최대 모멘트(힌지 기준) | {m['max_joint_force_N']:.5g} N / {m['max_joint_torque_Nm']:.5g} N·m |",
         f"| 연결 면 중심 기준 최대 모멘트 | {m['max_interface_moment_Nm']:.5g} N·m |"] + _mode_rows(m) + [
         f"| 최대 구속 오차 | {m['max_constraint_error']:.3g} m |", ""]
    for f in files:
        if os.path.basename(f).startswith(("01", "02", "03")):
            L += [f"![{os.path.basename(f)}]({os.path.basename(f)})", ""]
    L += ["## 3. 구조 FEM (임계 시각별 정적 해석)", "",
          f"연결 면 {s['interface_surfaces']}, 면 중심 {_fv(s['interface_center'])} {su}", "",
          f"| 임계 시각 | t [s] | F [N] | M(면 중심) [N·m] | 최대 von Mises [MPa] | 최대 변위 [{su}] | 안전계수 |",
          "|---|---|---|---|---|---|---|"]
    for c in s["cases"]:
        sf = ", ".join(f"{v['safety_factor']:.3g}" for v in (c.get("safety_factor") or {}).values()) or "-"
        L.append(f"| {c['label']} | {c['time']:.4g} | {_fv(c['F_N'])} | {_fv(c['M_face_Nm'])} | "
                 f"{c['max_von_mises_MPa']:.5g} | {c['max_displacement']:.4g} | {sf} |")
    bc = [c for c in s["cases"] if "beam_check" in c]
    if bc:
        L += ["", "보 이론 비교 (외팔보, Euler–Bernoulli):", "",
              f"| 임계 시각 | 끝단 변위 이론 [{su}] | 끝단 변위 FE [{su}] | 차이 | 뿌리 공칭 응력 [MPa] |", "|---|---|---|---|---|"]
        for c in bc:
            b = c["beam_check"]
            fe = c["interface_displacement"][b["_k"]]
            L.append(f"| {c['label']} | {b['tip_disp']:.5g} | {fe:.5g} | {100 * (fe / b['tip_disp'] - 1):+.2f} % | "
                     f"{b['sigma_root_MPa']:.5g} |")
    L += [""]
    for f in files:
        if os.path.basename(f).startswith("04"):
            L += [f"![{os.path.basename(f)}]({os.path.basename(f)})", ""]
    for c in s["cases"]:
        rel = os.path.relpath(os.path.join(c["dir"], c["vm_image"]), od)
        if os.path.exists(os.path.join(od, rel)):
            L += [f"**{c['label']}** von Mises 분포", "", f"![vm]({rel.replace(os.sep, '/')})", ""]
    L += ["## 가정과 한계", ""]
    if S.get("mode") == "two_way":
        L += ["- 양방향 연동: 날개 피치·피치 속도·지지점 운동이 유효 받음각으로 공력에 되먹임되고, 구조 유연성은 step_fea 의 6×6 정적 축약 강성 + 집중 질량으로 들어갑니다.",
              "- 준정상 공력 (C(k) = 1): 받음각 표(패널법) + 비순환 피치 감쇠. 비정상 후류 지연(Wagner)과 실속은 포함하지 않습니다. 유효 받음각이 실속 경고 각을 넘으면 하중을 과대평가합니다.",
              "- 구조 동역학은 1점 축약(정적 모드 + 집중 질량)으로 표현합니다. 구조 고차 모드는 포함하지 않습니다."]
    else:
        L += ["- 단방향 연동: 구조 변형·부품 자세가 공력에 되먹임되지 않습니다 (공탄성 미고려). `coupling.mode: two_way` 로 양방향 해석.",
              "- 준정상 공력: 하중은 동압 배율 (V(t)/V0)² 로만 변하고, Cp 분포는 기준 해석의 것을 씁니다."]
    L += [
          "- 구조는 임계 시각의 반력을 정적 하중으로 적용 (구조 고유진동수가 하중 변화보다 충분히 높을 때 타당).",
          "- 연결 면 힘은 면 전체에 균일 분포, 모멘트는 강체 회전 형태의 분포 하중으로 적용합니다.", ""]
    with open(os.path.join(od, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def _mode_rows(m):
    if "dynamic_amplification_force" in m:
        return [f"| 동적 증폭 (최대 / 준정적 최대): 힘, 모멘트 | {m['dynamic_amplification_force']:.4g}, "
                f"{m['dynamic_amplification_moment']:.4g} |"]
    c = m["condensation"]
    return [f"| 유효 받음각 (t=0 / 범위) | {m['alpha_eff_t0_deg']:.3g}° / {m['alpha_eff_deg'][0]:.3g}° ~ {m['alpha_eff_deg'][1]:.3g}° "
            f"(실속 경고 {m['alpha_stall_deg']:g}°) |",
            f"| 날개 최대 피치 (힌지 상대) | {m['pitch_max_deg']:.3g}° |",
            f"| 구조 연결 면 최대 변위 / 회전 | {m['support_disp_max_mm']:.4g} mm / {m['support_rot_max_deg']:.3g}° |",
            f"| 구조 축약 (step_fea → 6×6) | 구조 {c['structure_mass_kg']:.4g} kg, 지지점 질량 {c['lumped_mass_kg']:.4g} kg, "
            f"1차 {c['f1_Hz']:.4g} Hz |"]


def _fv(v):
    return "(" + ", ".join(f"{x:.4g}" for x in np.asarray(v, float)) + ")"


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items() if not str(k).startswith("_") or k == "_k"}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    return o
