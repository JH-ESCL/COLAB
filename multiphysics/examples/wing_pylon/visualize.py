"""wing_pylon 연동 해석 시각화: 해석별 데이터 흐름도 + 단계별 결과 종합.

먼저 compare_modes.py (또는 run_coupled.py 두 모드) 로 results/, results_two_way/ 를 만든 뒤 실행:
    python multiphysics/examples/wing_pylon/visualize.py
출력: results_visual/01_data_flow.png, 02_results_overview.png
단방향 시간 이력(기둥이 받는 하중)은 공력 + 동역학 단계만 다시 돌려 얻습니다 (약 20 s).
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

from coupled.plots import _korean_font, _style  # noqa: E402

# 단계 색 (흐름도와 결과 그림에서 같은 뜻)
AERO, MBD, STRUCT = "#257de0", "#f47230", "#00b894"
INK, INK2, LINE = "#191919", "#666666", "#bdbdbd"
MODE_C = {"one_way": "#9e9e9e", "two_way": "#7b4fd6"}
MODE_L = {"one_way": "단방향", "two_way": "양방향"}
TINT = {AERO: "#e8f1fc", MBD: "#fdeee5", STRUCT: "#e3f7f2", INK2: "#f3f3f3"}


# ───────────────────────── 흐름도 ─────────────────────────
def _box(ax, x, y, w, h, title, body, color, fs=10.5):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=0.12",
                                fc=TINT.get(color, "white"), ec=color, lw=1.8))
    ax.text(x + w / 2, y + h - 0.22, title, ha="center", va="top", fontsize=fs + 1.5, weight="bold", color=INK)
    ax.text(x + w / 2, y + h - 0.68, body, ha="center", va="top", fontsize=fs - 1, color=INK2, linespacing=1.45)


def _arrow(ax, p, q, label=None, color=INK2, rad=0.0, lpos=0.5, loff=(0, 0.18), fs=8.5, ha="center", ls="-"):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=16, lw=1.8, color=color,
                                 connectionstyle=f"arc3,rad={rad}", ls=ls, shrinkA=2, shrinkB=2))
    if label:
        mx, my = p[0] + (q[0] - p[0]) * lpos + loff[0], p[1] + (q[1] - p[1]) * lpos + loff[1]
        ax.text(mx, my, label, ha=ha, va="bottom", fontsize=fs, color=INK, linespacing=1.35,
                bbox=dict(fc="white", ec="none", pad=1.5))


def data_flow(path):
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(16, 12.2), gridspec_kw={"height_ratios": [1, 2.15]})
    for ax in (a1, a2):
        ax.set_xlim(0, 16)
        ax.axis("off")

    # ── 단방향 ──
    a1.set_ylim(0, 4.0)
    a1.text(0.1, 3.85, "단방향 (one_way): 앞 단계 결과를 다음 단계 입력으로 한 번 넘김, 되돌아오는 값 없음",
            fontsize=13.5, weight="bold", color=INK, va="top")
    y, h, w = 1.15, 1.75, 2.9
    xs = [0.1, 4.4, 8.7, 13.0]
    _box(a1, xs[0], y, w, h, "입력 (YAML)", "날개 STEP · 비행 조건\n돌풍 V(t) 30→40 m/s\n기둥 STEP · 재료 · 지지", INK2)
    _box(a1, xs[1], y, w, h, "① 공력", "aero_analysis 패널법\n기준 속도 V0, 받음각 6°\n한 번만 계산", AERO)
    _box(a1, xs[2], y, w, h, "② 다물체 동역학", "dynfem mbd\n날개(강체) + 힌지 + 피치 스프링\n기둥 대신 지면(강체)에 고정", MBD)
    _box(a1, xs[3], y, w, h, "③ 구조 FEM", "step_fea Tet10 정적 해석\nH형강 기둥, 바닥 고정\n임계 시각마다 1회", STRUCT)
    labels = ["형상 · V0 · α", "공력 F, M (V0 기준)\n× (V(t)/V0)² 시간 이력", "임계 시각 조인트 반력\nF, M (면 중심 기준)"]
    for k, lab in enumerate(labels):
        _arrow(a1, (xs[k] + w, 2.05), (xs[k + 1], 2.05))
        a1.text((xs[k] + w + xs[k + 1]) / 2, 1.9, lab, ha="center", va="top", fontsize=9.5, color=INK, linespacing=1.4)
    a1.text(0.1, 0.45, "고정된 것: 날개가 피치로 돌아도 공력은 처음 받음각 그대로이고, 기둥은 동역학에서 움직이지 않는 지면입니다.",
            fontsize=10.5, color=INK2)

    # ── 양방향 ──
    a2.set_ylim(0, 8.6)
    a2.text(0.1, 8.5, "양방향 (two_way): 매 시간 스텝마다 공력 ⇄ 동역학 ⇄ 구조가 서로 값을 주고받음",
            fontsize=13.5, weight="bold", color=INK, va="top")
    a2.text(0.1, 7.75, "전처리 (1회)", fontsize=11, weight="bold", color=INK2)
    _box(a2, 0.1, 5.3, 3.3, 2.15, "① 공력 표", "aero_analysis 패널법\nα = −6 ~ 20° (2° 간격)\nCL, CD, Cm 표 작성", AERO)
    _box(a2, 0.1, 1.55, 3.3, 2.45, "③ 구조 축약", "step_fea 전체 모델\n→ 6×6 강성 K (단위 하중 6개)\n강성 비례 감쇠 C\n집중 질량 (기둥 질량의 25%)",
         STRUCT)
    a2.add_patch(FancyBboxPatch((4.3, 0.95), 7.9, 6.85, boxstyle="round,pad=0,rounding_size=0.2",
                                fc="white", ec=MBD, lw=1.4, ls=(0, (5, 3))))
    a2.text(4.5, 7.65, "② 다물체 동역학 시간 적분 (dynfem mbd, 0.002 s 스텝 401회, 매 스텝 동시 계산)",
            fontsize=11, weight="bold", color=MBD, va="top")
    bw, bh = 2.9, 1.95
    L, R, T, B = 4.85, 8.75, 5.1, 1.35
    _box(a2, L, T, bw, bh, "공력 하중", "표에서 보간 F, M(α_eff, V(t))\n+ 피치 감쇠 (Theodorsen)\n날개와 함께 회전", AERO, fs=10)
    _box(a2, R, T, bw, bh, "날개 운동", "강체 6자유도\n힌지 + 피치 스프링\n피치 θ, 피치 속도 θ̇", MBD, fs=10)
    _box(a2, R, B, bw, bh, "기둥 꼭대기", "유연 지지 (K, C, 질량)\n변위 u, 회전 r\n지지력 = −K u − C u̇", STRUCT, fs=10)
    _box(a2, L, B, bw, bh, "유효 받음각", "α_eff = α0 + θ − v(¾c)/V\nθ̇ 와 기둥 끝 속도로\n생기는 흐름 변화 포함", INK2, fs=10)
    cx_L, cx_R = L + bw / 2, R + bw / 2
    # 공력 → 날개
    _arrow(a2, (L + bw, T + 1.0), (R, T + 1.0))
    a2.text((L + bw + R) / 2, T + 1.08, "F, M", ha="center", va="bottom", fontsize=10, color=INK)
    # 날개 ⇄ 기둥 (두 줄)
    _arrow(a2, (cx_R - 0.45, T), (cx_R - 0.45, B + bh))
    a2.text(cx_R - 0.55, (T + B + bh) / 2, "힌지 반력\n(기둥이 받는 하중)", ha="right", va="center", fontsize=9.5, color=INK)
    _arrow(a2, (cx_R + 0.45, B + bh), (cx_R + 0.45, T))
    a2.text(cx_R + 0.55, (T + B + bh) / 2, "힌지가 붙은\n기둥 끝이 움직임", ha="left", va="center", fontsize=9.5, color=INK)
    # 날개/기둥 → 유효 받음각
    _arrow(a2, (R, T + 0.35), (L + bw, B + bh - 0.35))
    a2.text((L + bw + R) / 2 - 0.12, (T + B + bh) / 2 - 0.1, "θ, θ̇", ha="right", va="bottom", fontsize=10, color=INK)
    _arrow(a2, (R, B + 0.7), (L + bw, B + 0.7))
    a2.text((L + bw + R) / 2, B + 0.62, "u̇ (기둥 끝 속도)", ha="center", va="top", fontsize=9.5, color=INK)
    # 유효 받음각 → 공력
    _arrow(a2, (cx_L, B + bh), (cx_L, T))
    a2.text(cx_L + 0.1, (T + B + bh) / 2, "α_eff", ha="left", va="center", fontsize=10, color=INK)
    # 전처리 → 루프
    _arrow(a2, (3.4, T + 1.0), (L, T + 1.0), color=AERO)
    a2.text(3.45, T + 1.08, "CL·CD·Cm(α) 표", ha="left", va="bottom", fontsize=9.5, color=AERO, weight="bold")
    yb = 0.6
    a2.plot([1.75, 1.75, cx_R], [1.55, yb, yb], color=STRUCT, lw=1.8)
    _arrow(a2, (cx_R, yb), (cx_R, B), color=STRUCT)
    a2.text(2.0, yb + 0.08, "K, C, 집중 질량 (6×6)", ha="left", va="bottom", fontsize=9.5, color=STRUCT, weight="bold")
    # 후처리
    a2.text(12.75, 7.75, "후처리", fontsize=11, weight="bold", color=INK2)
    _box(a2, 12.75, 3.2, 3.15, 3.0, "③ 구조 응력 복원",
         "step_fea 전체 모델 (Tet10)\n임계 시각 2개\nmax_force  t = 0.190 s\nmax_moment  t = 0.182 s\n→ von Mises · 변위 · 안전율", STRUCT)
    _arrow(a2, (R + bw, B + bh / 2), (14.3, 3.2), rad=0.3)
    a2.text(13.0, 1.95, "시간 이력 중\n최대 F, M", ha="left", va="top", fontsize=9.5, color=INK)
    a2.text(0.1, 0.05, "구조 전체 모델은 매 스텝 풀기엔 비싸서 6×6 축약 강성으로 루프에 넣고, 응력은 끝에 전체 모델로 한 번 복원합니다.",
            fontsize=10.5, color=INK2)
    fig.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01, hspace=0.06)
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)


# ───────────────────────── 결과 종합 ─────────────────────────
def _one_way_series():
    """단방향은 summary 에 시간 이력이 없으므로 공력 + 동역학만 다시 계산 (구조 FEM 없이)."""
    from coupled import load_coupled_config
    from coupled.stages import run_aero_stage, run_mbd_stage

    cfg = load_coupled_config(os.path.join(HERE, "wing_pylon.yaml"), mode="one_way")
    tmp = os.path.join(HERE, "results_visual", "_one_way_tmp")
    os.makedirs(tmp, exist_ok=True)
    quiet = lambda m: None  # noqa: E731
    aero = run_aero_stage(cfg, tmp, quiet, make_plots=False)
    mb = run_mbd_stage(cfg, aero, tmp, quiet)
    c = np.array([0.0, 0.0, -0.05])                      # 기둥 꼭대기 면 중심 [m]
    P = mb["joint_location"] * 1e-3
    F, T = mb["F_on_structure_N"], mb["T_on_structure_Nm"]
    M = T + np.cross(P - c, F)
    return {"t": mb["t"], "V": mb["velocity"], "pitch": mb["joint_angle"][1], "Fz": F[:, 2], "My": M[:, 1],
            "aeroFz": np.asarray(aero["F_N"])[2] * mb["factor"], "alpha": np.full_like(mb["t"], 6.0)}


def _two_way_series():
    import pandas as pd

    d = pd.read_csv(os.path.join(HERE, "results_two_way", "mbd", "results.csv"))
    return {"t": d["time_s"].values, "V": d["aero.V_mps"].values, "pitch": d["hinge.angle_deg"].values,
            "Fz": d["structure_interface.Fz_N"].values, "My": d["structure_interface.My_Nm"].values,
            "aeroFz": d["aero.Fz_N"].values, "alpha": d["aero.alpha_eff_deg"].values,
            "u": d["structure_interface.ux_mm"].values}


def _head(ax, text, color):
    ax.annotate(text, (0, 1.2), xycoords="axes fraction", fontsize=12.5, weight="bold", color=color)


def results_overview(path, ow, tw):
    S = {m: json.load(open(os.path.join(HERE, d, "summary.json"), encoding="utf-8"))
         for m, d in (("one_way", "results"), ("two_way", "results_two_way"))}
    fig = plt.figure(figsize=(17, 12.5))
    gs = fig.add_gridspec(3, 3, height_ratios=[1, 1, 1.25], hspace=0.62, wspace=0.26,
                          left=0.05, right=0.985, top=0.855, bottom=0.04)
    fig.suptitle("wing_pylon 돌풍 해석 결과: 단방향 vs 양방향 (같은 날개 · 기둥 · 돌풍 30→40 m/s)",
                 x=0.05, ha="left", fontsize=15, weight="bold", color=INK)
    fig.text(0.05, 0.94, "열 순서 = 데이터가 흐르는 순서 (공력 → 동역학 → 구조). 회색 = 단방향, 보라 = 양방향. "
             "세로 점선 = 양방향 임계 시각 t = 0.182 s", fontsize=10.5, color=INK2)
    xl = (0, 0.5)
    tc = 0.182

    def series(ax, key, title, ylabel, modes=("one_way", "two_way")):
        for m in modes:
            s = ow if m == "one_way" else tw
            ax.plot(s["t"], s[key], color=MODE_C[m], lw=2 if m == "two_way" else 1.8, label=MODE_L[m])
        ax.axvline(tc, color=INK2, lw=0.9, ls=":")
        ax.set_xlim(*xl)
        _style(ax, title, "시간 [s]", ylabel)
        ax.legend(frameon=False, fontsize=9, loc="best")

    # 공력
    ax = fig.add_subplot(gs[0, 0])
    ax.plot(tw["t"], tw["V"], color=AERO, lw=2)
    ax.set_xlim(*xl)
    _style(ax, "입력 돌풍: 비행 속도 V(t)", "시간 [s]", "속도 [m/s]")
    _head(ax, "① 공력", AERO)
    ax = fig.add_subplot(gs[1, 0])
    series(ax, "alpha", "날개가 실제로 받는 받음각 α_eff", "각도 [deg]")
    ax.axhline(12, color="#d63031", lw=1, ls="--")
    ax.annotate("실속 경고 12°", (0.01, 12), xytext=(0, 3), textcoords="offset points", fontsize=8.5,
                color="#d63031")
    # 동역학
    ax = fig.add_subplot(gs[0, 1])
    series(ax, "pitch", "날개 피치 (힌지 회전각)", "각도 [deg]")
    _head(ax, "② 다물체 동역학", MBD)
    ax = fig.add_subplot(gs[1, 1])
    series(ax, "aeroFz", "날개 양력 (공력 Fz)", "힘 [N]")
    # 구조
    ax = fig.add_subplot(gs[0, 2])
    series(ax, "Fz", "기둥이 받는 수직력 Fz", "힘 [N]")
    _head(ax, "③ 구조", STRUCT)
    ax = fig.add_subplot(gs[1, 2])
    series(ax, "My", "기둥 꼭대기 모멘트 My (면 중심)", "모멘트 [N·m]")

    # 아래 줄: 최대값 비교 + 응력 그림
    sub = gs[2, :].subgridspec(1, 3, width_ratios=[0.2, 1.2, 1], wspace=0.08)
    ax = fig.add_subplot(sub[1])
    rows = [("날개 최대 피치 [deg]", float(np.max(ow["pitch"])),
             S["two_way"]["mbd"]["pitch_max_deg"]),
            ("최대 유효 받음각 [deg]", 6.0, S["two_way"]["mbd"]["alpha_eff_deg"][1]),
            ("기둥 최대 힘 [N]", S["one_way"]["mbd"]["max_joint_force_N"], S["two_way"]["mbd"]["max_joint_force_N"]),
            ("기둥 최대 모멘트 [N·m]", S["one_way"]["mbd"]["max_interface_moment_Nm"],
             S["two_way"]["mbd"]["max_interface_moment_Nm"])]
    for m in S:
        rows_vm = max(c["max_von_mises_MPa"] for c in S[m]["structure"]["cases"])
        S[m]["_vm"] = rows_vm
        S[m]["_d"] = max(c["max_displacement"] for c in S[m]["structure"]["cases"])
    rows += [("최대 von Mises [MPa]", S["one_way"]["_vm"], S["two_way"]["_vm"]),
             ("최대 변위 [mm]", S["one_way"]["_d"], S["two_way"]["_d"])]
    y = np.arange(len(rows))
    ratio = [b / a for _, a, b in rows]
    ax.barh(y, [1] * len(rows), height=0.36, color=MODE_C["one_way"], label="단방향 (=1)")
    ax.barh(y + 0.38, ratio, height=0.36, color=MODE_C["two_way"], label="양방향")
    for yi, (lab, a, b), r in zip(y, rows, ratio):
        ax.annotate(f"{a:.4g}", (1, yi), xytext=(4, 0), textcoords="offset points", va="center", fontsize=9,
                    color=INK2)
        ax.annotate(f"{b:.4g}  (×{r:.2f})", (r, yi + 0.38), xytext=(4, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK, weight="bold")
    ax.set_yticks(y + 0.19, [r[0] for r in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, max(ratio) * 1.55)
    _style(ax, None, "단방향 대비 배율")
    ax.set_yticks(y + 0.19, [r[0] for r in rows], fontsize=10, color=INK)
    ax.grid(axis="y", visible=False)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    _head(ax, "최대값 비교 (단방향 = 1, 막대 끝 숫자 = 실제 값)", INK)

    ax = fig.add_subplot(sub[2])
    img = plt.imread(os.path.join(HERE, "results_two_way", "structure", "max_moment", "02_von_Mises_응력.png"))
    H, W = img.shape[:2]
    view = img[int(0.17 * H):int(0.8 * H), int(0.2 * W):int(0.4 * W)]
    cbar = img[int(0.2 * H):int(0.8 * H), int(0.865 * W):int(0.94 * W)]
    pad = np.ones((cbar.shape[0], 20, img.shape[2]), dtype=img.dtype)
    top = np.ones((view.shape[0] - cbar.shape[0], cbar.shape[1] + 20, img.shape[2]), dtype=img.dtype)
    side = np.vstack([top[: top.shape[0] // 2], np.hstack([pad, cbar]), top[top.shape[0] // 2:]])
    ax.imshow(np.hstack([view, side]))
    ax.axis("off")
    c = max(S["two_way"]["structure"]["cases"], key=lambda c: c["max_von_mises_MPa"])
    sf = c["safety_factor"]["SS275"]["safety_factor"]
    ax.set_title(f"양방향 기둥 von Mises (t = {c['time']:.3f} s)\n최대 {c['max_von_mises_MPa']:.1f} MPa (기둥 뿌리), "
                 f"안전율 {sf:.1f}  ·  변형 과장 표시", loc="left", fontsize=10.5, color=INK)
    _head(ax, "③ 구조 응력", STRUCT)
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)


def main():
    _korean_font(plt)
    od = os.path.join(HERE, "results_visual")
    os.makedirs(od, exist_ok=True)
    data_flow(os.path.join(od, "01_data_flow.png"))
    ow, tw = _one_way_series(), _two_way_series()
    results_overview(os.path.join(od, "02_results_overview.png"), ow, tw)
    import shutil

    shutil.rmtree(os.path.join(od, "_one_way_tmp"), ignore_errors=True)
    print("그림:", od)


if __name__ == "__main__":
    main()
