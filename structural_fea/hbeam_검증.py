"""H형강 예제 결과를 보 이론과 비교합니다.

먼저 두 해석을 돌린 뒤 실행:
  python step_fea.py hbeam.step -c hbeam_캔틸레버.json -o hbeam_캔틸레버_결과
  python step_fea.py hbeam.step -c hbeam_단순보.json   -o hbeam_단순보_결과
  python hbeam_검증.py
처짐 곡선(웨브 중심선)과 단면 굽힘응력을 비교 표·그림(hbeam_이론비교.png)으로 출력합니다.
"""
import json
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from step_fea import setup_mpl

sec = json.load(open("hbeam_단면.json", encoding="utf-8"))
H, B, tw, tf, L, I = sec["H"], sec["B"], sec["tw"], sec["tf"], sec["L"], sec["Iy"]
E, nu = 205000.0, 0.3
G = E / (2 * (1 + nu)); Aw = tw * (H - tf)          # 전단 유효면적 ≈ 웨브


def load(d):
    a = np.genfromtxt(f"{d}/절점결과.csv", delimiter=",", names=True)
    return a


def web_line(a, step=20.0):
    """웨브 중심선(y≈0, z≈H/2) 절점의 uz 를 x 구간별 평균."""
    m = (np.abs(a["y"]) < tw) & (np.abs(a["z"] - H / 2) < 20)
    xs = np.arange(0, L + step / 2, step); uz = []
    for x in xs:
        k = m & (np.abs(a["x"] - x) < step / 2)
        uz.append(a["uz"][k].mean() if k.any() else np.nan)
    return xs, np.array(uz)


def flange_sx(a, x0, top=True):
    """x0 단면에서 상·하부 플랜지 바깥면 σx 평균 (웨브 근처 제외)."""
    z = H if top else 0.0
    k = (np.abs(a["x"] - x0) < 6) & (np.abs(a["z"] - z) < 0.5) & (np.abs(a["y"]) > 15)
    return a["sx"][k].mean()


rows = []
# ── A 캔틸레버: 끝단 P ──
P = 20000.0
a = load("hbeam_캔틸레버_결과"); xA, uA = web_line(a)
thA = -(P * xA**2 * (3 * L - xA) / (6 * E * I) + P * xA / (G * Aw))
xs = 300.0; sA = P * (L - xs) * (H / 2) / I
rows += [("캔틸레버", "끝단 처짐 (mm)", -thA[-1], -uA[-1]),
         ("캔틸레버", f"x={xs:g} 상부 플랜지 σx (MPa)", sA, flange_sx(a, xs, True)),
         ("캔틸레버", f"x={xs:g} 하부 플랜지 σx (MPa)", -sA, flange_sx(a, xs, False))]
# ── B 단순보: 지점 = 받침 패치 중심 / 중앙 P ──
P = 50000.0; s0 = sec.get("bearing", 60) / 2; Ls = L - 2 * s0
b = load("hbeam_단순보_결과"); xB, uB = web_line(b)
xi = np.clip(xB - s0, 0, Ls); xm = np.minimum(xi, Ls - xi)
thB = -(P * xm * (3 * Ls**2 - 4 * xm**2) / (48 * E * I) + P * xm / (2 * G * Aw))
thB[(xB < s0) | (xB > L - s0)] = np.nan
mid = np.argmin(np.abs(xB - L / 2)); xs = 300.0; sB = P / 2 * (xs - s0) * (H / 2) / I
rows += [("단순보", "중앙 처짐 (mm)", -thB[mid], -uB[mid]),
         ("단순보", f"x={xs:g} 상부 플랜지 σx (MPa)", -sB, flange_sx(b, xs, True)),
         ("단순보", f"x={xs:g} 하부 플랜지 σx (MPa)", sB, flange_sx(b, xs, False))]

print(f"H-{H:g}×{B:g}×{tw:g}×{tf:g}, L={L:g} mm, Iy={I/1e4:,.0f} cm⁴ (CAD 단면, 필렛 포함)")
print(f"{'경우':<6}{'항목':<26}{'보 이론':>10}{'FE':>10}{'차이':>8}")
for c, n, t, f in rows:
    print(f"{c:<6}{n:<26}{t:>10.3f}{f:>10.3f}{100*(f-t)/abs(t):>7.1f}%")

# ── 그림: 처짐 곡선 ──
setup_mpl(False)
C_FE, C_TH, INK, GRID = "#257de0", "#f47230", "#333333", "#e6e6e6"
fig, axs = plt.subplots(1, 2, figsize=(12, 4.2))
for ax, x, u, th, title in [(axs[0], xA, uA, thA, "A. 캔틸레버 (끝단 20 kN)"),
                            (axs[1], xB, uB, thB, "B. 단순보 (중앙 50 kN)")]:
    ax.plot(x, th, color=C_TH, lw=2, label="보 이론 (굽힘 + 전단)")
    ax.plot(x, u, "o", color=C_FE, ms=4, mfc=C_FE, mec="white", mew=0.8, label="FE (웨브 중심선)")
    ax.set_title(title, loc="left", color=INK, fontsize=12)
    ax.set_xlabel("x (mm)", color=INK); ax.set_ylabel("처짐 uz (mm)", color=INK)
    ax.grid(color=GRID, lw=0.8); ax.set_axisbelow(True)
    for s in ("top", "right"): ax.spines[s].set_visible(False)
    for s in ("left", "bottom"): ax.spines[s].set_color("#999999")
    ax.tick_params(colors="#555555")
    ax.legend(frameon=False, loc="upper right" if ax is axs[0] else "upper center")
k = -1; axs[0].annotate(f"FE {uA[k]:.2f} / 이론 {thA[k]:.2f} mm", (xA[k], uA[k]), xytext=(-200, -4), ha="right", va="center",
                        textcoords="offset points", color=INK, arrowprops=dict(arrowstyle="-", color="#999999"))
axs[1].annotate(f"FE {uB[mid]:.3f} / 이론 {thB[mid]:.3f} mm", (xB[mid], uB[mid]), xytext=(0, 95), ha="center",
                textcoords="offset points", color=INK, arrowprops=dict(arrowstyle="-", color="#999999"))
fig.suptitle(f"H-{H:g}×{B:g}×{tw:g}×{tf:g}  L={L:g} mm  처짐 곡선: FE vs 보 이론", x=0.01, ha="left", fontsize=13, color=INK)
fig.tight_layout(); fig.savefig("hbeam_이론비교.png", dpi=150)
print("그림: hbeam_이론비교.png")
