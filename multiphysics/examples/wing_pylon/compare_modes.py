"""단방향 vs 양방향 연동 비교: 같은 입력(wing_pylon.yaml)을 두 방식으로 풀어 비교 그림·표를 만듭니다.

    python compare_modes.py            → results/ (단방향), results_two_way/ (양방향), results_compare/ (비교)
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))

from coupled import load_coupled_config, run_coupled  # noqa: E402

C = {"one_way": "#257de0", "two_way": "#f47230"}
LABEL = {"one_way": "단방향", "two_way": "양방향"}


def main():
    runs = {}
    for mode, out in (("one_way", "results"), ("two_way", "results_two_way")):
        cfg = load_coupled_config(os.path.join(HERE, "wing_pylon.yaml"), mode=mode)
        cfg["output"]["dir"] = os.path.join(HERE, out)
        print(f"===== {LABEL[mode]} =====", flush=True)
        runs[mode] = run_coupled(cfg, quiet=True)
    od = os.path.join(HERE, "results_compare")
    os.makedirs(od, exist_ok=True)
    plot(runs, od)
    table(runs, od)
    print("비교:", os.path.join(od, "comparison.md"))


def plot(runs, od):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from coupled.plots import _korean_font, _style

    _korean_font(plt)
    fig, axs = plt.subplots(3, 1, figsize=(8, 9), sharex=True, constrained_layout=True)
    for mode, S in runs.items():
        mb, st = S["_stages"]["mbd"], S["_stages"]["structure"]
        t = mb["t"]
        axs[0].plot(t, mb["joint_angle"][1], color=C[mode], lw=2, label=LABEL[mode])
        axs[1].plot(t, mb["F_on_structure_N"][:, 2], color=C[mode], lw=2, label=LABEL[mode])
        axs[2].plot(t, st["M_face_Nm"][:, 1], color=C[mode], lw=2, label=LABEL[mode])
    _style(axs[0], "날개 피치 (힌지 상대 회전)", None, "각도 [deg]")
    _style(axs[1], "기둥이 받는 수직력 Fz", None, "힘 [N]")
    _style(axs[2], "기둥 꼭대기 면 중심 기준 모멘트 My", "시간 [s]", "모멘트 [N·m]")
    for ax in axs:
        ax.legend(frameon=False, fontsize=9)
    fig.savefig(os.path.join(od, "compare_time_history.png"), dpi=130, facecolor="white")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 2.6), constrained_layout=True)
    modes = list(runs)
    vm = [max(c["max_von_mises_MPa"] for c in runs[m]["structure"]["cases"]) for m in modes]
    y = np.arange(len(modes))
    ax.barh(y, vm, height=0.5, color=[C[m] for m in modes])
    for yi, v in zip(y, vm):
        ax.annotate(f"{v:.3g} MPa", (v, yi), xytext=(4, 0), textcoords="offset points", va="center", fontsize=9)
    ax.set_yticks(y, [LABEL[m] for m in modes])
    ax.set_xlim(0, max(vm) * 1.25)
    ax.invert_yaxis()
    _style(ax, "기둥 최대 von Mises 응력 (step_fea)", "응력 [MPa]")
    ax.grid(axis="y", visible=False)
    fig.savefig(os.path.join(od, "compare_peak_stress.png"), dpi=130, facecolor="white")
    plt.close(fig)


def table(runs, od):
    def peak(S):
        return max(S["structure"]["cases"], key=lambda c: c["max_von_mises_MPa"])

    o, w = runs["one_way"], runs["two_way"]
    po, pw = peak(o), peak(w)
    rows = [
        ("날개 최대 피치 [deg]", np.abs(o["_stages"]["mbd"]["joint_angle"][1]).max(),
         np.abs(w["_stages"]["mbd"]["joint_angle"][1]).max()),
        ("유효 받음각 최대 [deg]", o["aero"]["alpha_deg"], w["mbd"]["alpha_eff_deg"][1]),
        ("기둥 최대 힘 [N]", o["mbd"]["max_joint_force_N"], w["mbd"]["max_joint_force_N"]),
        ("기둥 꼭대기 최대 모멘트 [N·m]", o["mbd"]["max_interface_moment_Nm"], w["mbd"]["max_interface_moment_Nm"]),
        ("최대 von Mises [MPa]", po["max_von_mises_MPa"], pw["max_von_mises_MPa"]),
        ("안전율", _sf(po), _sf(pw)),
        ("최대 변위 [mm]", po["max_displacement"], pw["max_displacement"]),
    ]
    L = ["# 단방향 vs 양방향 연동 비교 — wing_pylon_gust", "",
         "같은 날개·기둥·돌풍(30 → 40 m/s) 입력. 양방향은 날개 피치·피치 속도·기둥 끝 운동이 받음각으로 공력에 되먹임되고, "
         "기둥 유연성(step_fea 6×6 축약)이 동역학에 들어갑니다.", "",
         "| 항목 | 단방향 | 양방향 | 비 (양/단) |", "|---|---|---|---|"]
    for k, a, b in rows:
        L.append(f"| {k} | {a:.4g} | {b:.4g} | {b / a:.3g} |")
    L += ["", f"단방향 임계 시각: {po['label']} (t = {po['time']:.3g} s), 양방향: {pw['label']} (t = {pw['time']:.3g} s)", "",
          "![시간 이력](compare_time_history.png)", "", "![최대 응력](compare_peak_stress.png)", ""]
    a = w["mbd"]
    if a["alpha_eff_deg"][1] > a["alpha_stall_deg"]:
        L += [f"> 양방향 유효 받음각이 최대 {a['alpha_eff_deg'][1]:.3g}° 로 실속 경고 각 {a['alpha_stall_deg']:g}° 를 넘습니다. "
              "패널법은 실속을 모르므로 그 구간의 양력·응력은 상한값(보수적)으로 보세요.", ""]
    with open(os.path.join(od, "comparison.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def _sf(c):
    v = list((c.get("safety_factor") or {}).values())
    return v[0]["safety_factor"] if v else float("nan")


if __name__ == "__main__":
    main()
