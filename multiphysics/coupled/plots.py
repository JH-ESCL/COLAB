"""연동 해석 그림 (matplotlib)."""
from __future__ import annotations

import os

import numpy as np

# 범주형 색 순서 고정 (x, y, z / 단계)
C = ["#257de0", "#f47230", "#00b894", "#f2a600"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def _style(ax, title=None, xlabel=None, ylabel=None):
    ax.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9)
    if title:
        ax.set_title(title, loc="left", fontsize=11, color=INK)
    if xlabel:
        ax.set_xlabel(xlabel, color=INK2, fontsize=9)
    if ylabel:
        ax.set_ylabel(ylabel, color=INK2, fontsize=9)


def _marks(ax, cases):
    for k, c in enumerate(cases):
        ax.axvline(c["time"], color=INK2, lw=1, ls="--")
        ax.annotate(c["label"], (c["time"], 1.0), xycoords=("data", "axes fraction"), xytext=(3, -12 - 11 * k),
                    textcoords="offset points", fontsize=8, color=INK2)


def _korean_font(plt):
    """한글 제목용 글꼴 (없으면 기본 글꼴 — 한글이 네모로 보일 수 있음: apt-get install fonts-nanum)."""
    from matplotlib import font_manager

    for fam in ("NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "Malgun Gothic", "AppleGothic",
                "Apple SD Gothic Neo", "UnDotum"):
        try:
            font_manager.findfont(fam, fallback_to_default=False)
        except Exception:
            continue
        plt.rcParams["font.family"] = [fam, "DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False
        return fam
    return None


def make_all(out_dir, aero, mbd, struct, dpi=130):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _korean_font(plt)

    files = []
    t = mbd["t"]
    cases = struct["cases"]

    # 1) 공력 하중 시간이력: 속도, 작용 하중
    fig, axs = plt.subplots(3, 1, figsize=(8, 8.2), sharex=True, constrained_layout=True)
    axs[0].plot(t, mbd["velocity"], color=C[0], lw=2)
    _style(axs[0], f"자유류 속도 (동압 배율 이력: {mbd['history']})", None, "V [m/s]")
    s = mbd["factor"]
    Fa = mbd["aero_F_N"] if "aero_F_N" in mbd else np.outer(s, aero["F_N"])
    Ma = mbd["aero_M_Nm"] if "aero_M_Nm" in mbd else np.outer(s, aero["M_Nm"])
    for k, a in enumerate("xyz"):
        axs[1].plot(t, Fa[:, k], color=C[k], lw=2, label=f"F{a}")
    _style(axs[1], "공력 하중 (작용점, MBD 좌표)" + (" — 날개 자세 되먹임" if "aero_F_N" in mbd else ""),
           None, "힘 [N]")
    axs[1].legend(frameon=False, fontsize=9, ncol=3)
    for k, a in enumerate("xyz"):
        axs[2].plot(t, Ma[:, k], color=C[k], lw=2, label=f"M{a}")
    _style(axs[2], "공력 모멘트 (작용점 기준)", "시간 [s]", "모멘트 [N·m]")
    axs[2].legend(frameon=False, fontsize=9, ncol=3)
    files.append(_save(fig, out_dir, "01_aero_load_history.png", dpi))

    # 2) 동역학 응답 (조인트 각도, 양방향이면 유효 받음각과 지지점 변위)
    if "alpha_eff_deg" in mbd:
        unit, ang = mbd.get("joint_angle", ("deg", None))
        fig, axs = plt.subplots(3, 1, figsize=(8, 8.2), sharex=True, constrained_layout=True)
        if ang is not None:
            axs[0].plot(t, ang, color=C[0], lw=2)
        _marks(axs[0], cases)
        _style(axs[0], f"조인트 '{mbd['joint']}' 상대 회전각", None, f"각도 [{unit}]")
        axs[1].plot(t, mbd["alpha_eff_deg"], color=C[1], lw=2)
        if mbd.get("alpha_stall_deg") is not None:
            axs[1].axhline(mbd["alpha_stall_deg"], color=INK2, lw=1, ls=":")
            axs[1].annotate("실속 경고 각", (t[0], mbd["alpha_stall_deg"]), xytext=(2, 3), textcoords="offset points",
                            fontsize=8, color=INK2)
        _marks(axs[1], cases)
        _style(axs[1], "유효 받음각 α_eff = α0 + 피치 − v_z(¾c)/V", None, "α_eff [deg]")
        for k, a in enumerate("xyz"):
            axs[2].plot(t, mbd["support_disp_mm"][:, k], color=C[k], lw=2, label=f"u{a}")
        _marks(axs[2], cases)
        _style(axs[2], "구조 연결 면(기둥 끝) 변위 — 축약 강성", "시간 [s]", "변위 [mm]")
        axs[2].legend(frameon=False, fontsize=9, ncol=3)
        files.append(_save(fig, out_dir, "02_joint_angle.png", dpi))
    elif "joint_angle" in mbd:
        unit, ang = mbd["joint_angle"]
        fig, ax = plt.subplots(figsize=(8, 3.4), constrained_layout=True)
        ax.plot(t, ang, color=C[0], lw=2)
        _marks(ax, cases)
        _style(ax, f"조인트 '{mbd['joint']}' 상대 회전각", "시간 [s]", f"각도 [{unit}]")
        files.append(_save(fig, out_dir, "02_joint_angle.png", dpi))

    # 3) 구조로 넘기는 연결부 하중 + 임계 시각
    F, Mf = mbd["F_on_structure_N"], struct["M_face_Nm"]
    fig, axs = plt.subplots(2, 1, figsize=(8, 6.2), sharex=True, constrained_layout=True)
    for k, a in enumerate("xyz"):
        axs[0].plot(t, F[:, k], color=C[k], lw=2, label=f"F{a}")
    _marks(axs[0], cases)
    _style(axs[0], f"구조가 받는 조인트 '{mbd['joint']}' 하중", None, "힘 [N]")
    axs[0].legend(frameon=False, fontsize=9, ncol=3)
    for k, a in enumerate("xyz"):
        axs[1].plot(t, Mf[:, k], color=C[k], lw=2, label=f"M{a}")
    _marks(axs[1], cases)
    _style(axs[1], "연결 면 중심 기준 모멘트", "시간 [s]", "모멘트 [N·m]")
    axs[1].legend(frameon=False, fontsize=9, ncol=3)
    files.append(_save(fig, out_dir, "03_interface_loads.png", dpi))

    # 4) 단계별 핵심 값 요약 (임계 시각별 최대 응력)
    fig, ax = plt.subplots(figsize=(8, 0.9 + 0.55 * len(cases)), constrained_layout=True)
    lab = [f"{c['label']} (t={c['time']:.3g}s)" for c in cases]
    vm = [c["max_von_mises_MPa"] for c in cases]
    y = np.arange(len(cases))
    ax.barh(y, vm, height=0.5, color=C[0])
    for yi, v in zip(y, vm):
        ax.annotate(f"{v:.4g} MPa", (v, yi), xytext=(4, 0), textcoords="offset points", va="center",
                    fontsize=9, color=INK)
    ax.set_yticks(y, lab)
    ax.set_xlim(0, max(vm) * 1.25)
    ax.invert_yaxis()
    _style(ax, "임계 시각별 구조 최대 von Mises 응력", "응력 [MPa]")
    ax.grid(axis="y", visible=False)
    files.append(_save(fig, out_dir, "04_structure_peak_stress.png", dpi))
    return files


def _save(fig, out_dir, name, dpi):
    import matplotlib.pyplot as plt

    p = os.path.join(out_dir, name)
    fig.savefig(p, dpi=dpi, facecolor="white")
    plt.close(fig)
    return p
