"""matplotlib 출력.

01_surface_cp.png          전체 형상 Cp 분포 (ROI 경계 표시)
02_roi_<name>.png          ROI 확대: Cp, 표면마찰 Cf, ROI 계수 표
03_sections_<name>.png     ROI 단면 Cp (x/c 또는 둘레 각)
04_loads.png               영역별 CL / CD(압력+마찰) / Cm 비교
05_distribution_<name>.png ROI 축 방향 하중 분포 (dL/ds, c·cl)
06_sweep.png               받음각 스윕: CL-α, CD-α, Cm-α, 극곡선
07_surface_cf.png          전체 형상 표면마찰 계수
그림 안의 글자는 영문입니다(한글 글꼴이 없는 환경에서도 깨지지 않도록).
"""
import os
import sys

import matplotlib

# 화면이 없는 Linux(서버, CI)에서는 파일 저장용 Agg 백엔드 사용
if (sys.platform.startswith("linux") and not os.environ.get("DISPLAY")
        and not os.environ.get("WAYLAND_DISPLAY")
        and "inline" not in matplotlib.get_backend().lower()
        and matplotlib.get_backend().lower() not in ("nbagg", "widget", "ipympl")):
    matplotlib.use("Agg")
import matplotlib.pyplot as plt                       # noqa: E402
import numpy as np                                    # noqa: E402
from matplotlib import font_manager                   # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm, Normalize   # noqa: E402
from matplotlib.collections import PolyCollection, LineCollection                # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection, Line3DCollection     # noqa: E402

from . import loads                                   # noqa: E402

# 범주형 색 (고정 순서), 발산형/순차형 색표
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
CMAP_CP = LinearSegmentedColormap.from_list("cp", ["#0e3d7e", "#257de0", "#9dc8f7", "#efefef",
                                                   "#f5a3a3", "#ec4647", "#8f1d1e"])
CMAP_CF = LinearSegmentedColormap.from_list("cf", ["#cce3fd", "#6aabf1", "#257de0", "#0f4a96", "#0e3d7e"])


def _style():
    plt.rcParams.update({
        "figure.facecolor": "white", "axes.facecolor": "white", "axes.edgecolor": AXIS,
        "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False,
        "axes.spines.right": False, "axes.titlesize": 11, "axes.titleweight": "bold",
        "axes.labelsize": 9, "xtick.labelsize": 8, "ytick.labelsize": 8, "legend.fontsize": 8,
        "legend.frameon": False, "lines.linewidth": 2.0, "font.size": 9,
    })


def _cjk_font(names, log):
    """ROI 이름에 한글이 있으면 시스템 한글 글꼴을 찾아 씁니다."""
    if all(n.isascii() for n in names):
        return
    for fam in ("NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "Malgun Gothic",
                "AppleGothic", "UnDotum", "Baekmuk Gulim"):
        try:
            font_manager.findfont(fam, fallback_to_default=False)
            plt.rcParams["font.family"] = [fam, "DejaVu Sans"]
            plt.rcParams["axes.unicode_minus"] = False
            return
        except Exception:
            continue
    log("  [주의] 한글 글꼴이 없어 그림의 한글 ROI 이름이 깨질 수 있습니다 "
        "(예: apt-get install fonts-nanum). ROI 이름을 영문으로 쓰면 안전합니다.")


# ------------------------------------------------------------ 3D 도우미
def _shade(rgba, normals, light=(-0.4, -0.5, 0.75)):
    L = np.asarray(light) / np.linalg.norm(light)
    s = 0.72 + 0.28 * np.abs(normals @ L)
    out = rgba.copy()
    out[:, :3] *= s[:, None]
    return out


def _surface(ax, mesh, values, mask, cmap, norm, view=(25, -125), outline=None, grey_rest=False):
    sel = mask if not grey_rest else np.ones(mesh.n, bool)
    rgba = cmap(norm(values[sel]))
    if grey_rest:
        rgba[~mask[sel]] = (0.86, 0.86, 0.86, 1.0)
    pc = Poly3DCollection(mesh.verts[sel], facecolors=_shade(rgba, mesh.normal[sel]),
                          edgecolors="none", linewidths=0)
    ax.add_collection3d(pc)
    if outline is not None:
        for k, (m, col) in enumerate(outline):
            t1, t2 = mesh.edge_tris[:, 0], mesh.edge_tris[:, 1]
            b = m[t1] != m[t2]
            if b.any():
                seg = mesh.nodes[mesh.edge_nodes[b]]
                ax.add_collection3d(Line3DCollection(seg, colors=col, linewidths=1.6))
    pts = mesh.verts[sel].reshape(-1, 3)
    lo, hi = pts.min(0), pts.max(0)
    pad = np.maximum(0.02 * (hi - lo).max() - (hi - lo), 0) / 2      # 납작한 ROI(평면) 축 범위 확보
    lo, hi = lo - pad, hi + pad
    ctr, rng = (lo + hi) / 2, np.maximum(hi - lo, 1e-9)
    ax.set_xlim(lo[0], hi[0]), ax.set_ylim(lo[1], hi[1]), ax.set_zlim(lo[2], hi[2])
    ax.set_box_aspect(np.maximum(rng, 0.12 * rng.max()))
    from matplotlib.ticker import MaxNLocator
    for a in (ax.xaxis, ax.yaxis, ax.zaxis):
        a.set_major_locator(MaxNLocator(4))
    ax.view_init(*view)
    ax.set_xlabel("x [m]"), ax.set_ylabel("y [m]"), ax.set_zlabel("z [m]")
    for a in (ax.xaxis, ax.yaxis, ax.zaxis):
        a.pane.fill = False
        a.pane.set_edgecolor(GRID)
        a._axinfo["grid"]["color"] = GRID
    ax.tick_params(labelsize=7)
    return ctr, rng


def _cp_norm(cp):
    lo, hi = float(np.percentile(cp, 0.5)), float(np.percentile(cp, 99.5))
    lo, hi = min(lo, -1e-3), max(hi, 1e-3)
    return TwoSlopeNorm(vcenter=0.0, vmin=lo, vmax=hi)


def _flow_arrow(ax, vhat, ctr, rng):
    L = 0.25 * rng.max()
    p = ctr - np.array([0.75 * rng[0], 0, 0]) - vhat * L * 0.2
    ax.quiver(*p, *(vhat * L), color=INK, linewidth=1.5, arrow_length_ratio=0.3)
    ax.text(*(p - vhat * 0.05 * L), "V∞", color=INK, fontsize=9)


def _title(res, case):
    s = res.state
    return (f"M={s['M']:.3f}  V={s['V']:.1f} m/s  α={case['alpha']:.1f}°  β={case['beta']:.1f}°  "
            f"q={s['q']:.0f} Pa  [{'panel method' if res.method == 'panel' else 'modified Newtonian'}]")


def _save(fig, res, name, log):
    """그림을 파일로 저장하고 res.figures 에 모아 둡니다 (GUI 에서 다시 띄움)."""
    if res.cfg["output"].get("save_figures", True):
        os.makedirs(res.cfg["output"]["dir"], exist_ok=True)
        p = os.path.join(res.cfg["output"]["dir"], name)
        fig.savefig(p, dpi=res.cfg["output"]["dpi"], bbox_inches="tight")
        log(f"  {name}")
    if not hasattr(res, "figures"):
        res.figures = {}
    res.figures[name] = fig
    if not res.cfg["output"]["show"]:
        plt.close(fig)


def _roi_colors(res):
    names = [k for k in res.masks if k != "total"]
    return {k: SERIES[i % len(SERIES)] for i, k in enumerate(names)}


# ------------------------------------------------------------ 그림들
def _proj2d(ax, mesh, values, mask, cmap, norm, k, sign, outline=None, rest=True):
    """축 k 방향(sign=+1: +k 쪽에서 내려다봄)으로 투영한 2D 그림 (가까운 패널이 위에 그려짐)."""
    i, j = [a for a in (0, 1, 2) if a != k]
    if k == 1:
        i, j = 0, 2                                    # 옆모습: x-z
    face = mesh.normal[:, k] * sign > 0
    sel = face & (mask | rest)
    order = np.argsort(mesh.centroid[sel, k] * sign)  # 먼 것부터
    ids = np.where(sel)[0][order]
    if len(ids) == 0:
        ax.text(0.5, 0.5, "no panels facing this view", ha="center", va="center",
                transform=ax.transAxes, color=INK2)
        ax.set_xticks([]), ax.set_yticks([])
        return
    rgba = cmap(norm(values[ids]))
    if rest:
        rgba[~mask[ids]] = (0.88, 0.88, 0.88, 1.0)
    rgba = _shade(rgba, mesh.normal[ids])
    pc = PolyCollection(mesh.verts[ids][:, :, [i, j]], facecolors=rgba, edgecolors=rgba,
                        linewidths=0.15)
    ax.add_collection(pc)
    if outline is not None:
        t1, t2 = mesh.edge_tris[:, 0], mesh.edge_tris[:, 1]
        vis = face[t1] | face[t2]
        for m, col in outline:
            b = (m[t1] != m[t2]) & vis
            if b.any():
                seg = mesh.nodes[mesh.edge_nodes[b]][:, :, [i, j]]
                ax.add_collection(LineCollection(seg, colors=col, linewidths=1.4))
    pts = mesh.verts[ids].reshape(-1, 3)[:, [i, j]]
    lo, hi = pts.min(0), pts.max(0)
    pad = 0.03 * (hi - lo).max()
    ax.set_xlim(lo[0] - pad, hi[0] + pad)
    ax.set_ylim(lo[1] - pad, hi[1] + pad)
    ax.set_aspect("equal")
    ax.set_xlabel("xyz"[i] + " [m]"), ax.set_ylabel("xyz"[j] + " [m]")
    ax.grid(False)
    if sign < 0 and k == 2:
        ax.invert_yaxis()                             # 아래에서 본 모습(좌우 뒤집힘)


def _view_name(k, sign):
    return {(2, 1): "top view (from +z)", (2, -1): "bottom view (from -z, mirrored)",
            (1, 1): "side view (from +y)", (1, -1): "side view (from -y)",
            (0, 1): "rear view (from +x)", (0, -1): "front view (from -x)"}[(k, sign)]


def plot_surface(res, log, field="cp"):
    m, c = res.mesh, res.primary
    v = c[field]
    if field == "cp":
        cmap, norm, lab, fname = CMAP_CP, _cp_norm(v), "Cp", "01_surface_cp.png"
    else:
        cmap, norm, lab, fname = CMAP_CF, Normalize(0, np.percentile(v, 99)), "Cf (local)", "07_surface_cf.png"
    cols = _roi_colors(res)
    outline = [(res.masks[k], col) for k, col in cols.items()]
    allm = np.ones(m.n, bool)
    fig = plt.figure(figsize=(15, 9.5))
    gs = fig.add_gridspec(2, 2, height_ratios=[1, 1], hspace=0.12, wspace=0.08)
    ax = fig.add_subplot(gs[0, 0], projection="3d")
    ctr, rng = _surface(ax, m, v, allm, cmap, norm, view=(22, -128), outline=outline)
    _flow_arrow(ax, c["vhat"], ctr, rng)
    ax.set_title("isometric", fontsize=9, color=INK2, fontweight="normal")
    for (r, cc, k, sg) in ((0, 1, 1, -1), (1, 0, 2, 1), (1, 1, 2, -1)):
        a2 = fig.add_subplot(gs[r, cc])
        _proj2d(a2, m, v, allm, cmap, norm, k, sg, outline=outline)
        a2.set_title(_view_name(k, sg), fontsize=9, color=INK2, fontweight="normal")
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
    cb = fig.colorbar(sm, ax=fig.axes, shrink=0.5, pad=0.02, location="right")
    cb.set_label(lab)
    if cols:
        hs = [plt.Line2D([], [], color=col, lw=2) for col in cols.values()]
        fig.legend(hs, [f"ROI: {k}" for k in cols], loc="lower center", ncol=min(len(cols), 6),
                   bbox_to_anchor=(0.45, 0.0))
    fig.suptitle(f"Surface {lab}  —  " + _title(res, c), fontsize=11, fontweight="bold", y=0.95)
    _save(fig, res, fname, log)


def _roi_view_axis(mesh, mask):
    """ROI 를 가장 넓게 보이는 방향 = 범위가 가장 작은 축."""
    pts = mesh.centroid[mask]
    return int(np.argmin(np.ptp(pts, axis=0))) if len(pts) > 1 else 2


def plot_roi(res, name, log):
    m, c = res.mesh, res.primary
    mask = res.masks[name]
    co = c["coef"][name]
    has_cf = res.cfg["analysis"]["viscous"]
    k = _roi_view_axis(m, mask)
    fig = plt.figure(figsize=(16, 10 if has_cf else 5.6))
    nr = 2 if has_cf else 1
    gs = fig.add_gridspec(nr, 4, width_ratios=[1.15, 1, 1, 0.95], wspace=0.25, hspace=0.25)
    fields = [("cp", CMAP_CP, _cp_norm(c["cp"][mask]), "Cp")]
    if has_cf:
        fields.append(("cf", CMAP_CF, Normalize(0, np.percentile(c["cf"][mask], 99)), "Cf (local)"))
    for r, (f, cmap, norm, lab) in enumerate(fields):
        ax = fig.add_subplot(gs[r, 0], projection="3d")
        _surface(ax, m, c[f], mask, cmap, norm, view=(25, -125))
        ax.set_title(f"{lab} — isometric", fontsize=9)
        for col, sg in ((1, 1), (2, -1)):
            a2 = fig.add_subplot(gs[r, col])
            _proj2d(a2, m, c[f], mask, cmap, norm, k, sg, rest=False)
            a2.set_title(f"{lab} — {_view_name(k, sg)}", fontsize=9)
        cb = fig.colorbar(plt.cm.ScalarMappable(cmap=cmap, norm=norm), ax=a2, shrink=0.8, pad=0.03)
        cb.set_label(lab)
    axt = fig.add_subplot(gs[:, 3])
    axt.axis("off")
    tot = c["coef"]["total"]
    rows = [("Panels", f"{co['panels']}", ""),
            ("Area", f"{co['area']:.4g} m²", ""),
            ("CL", f"{co['CL']:+.4f}", _pct(co["CL"], tot["CL"])),
            ("CD total", f"{co['CD']:+.5f}", _pct(co["CD"], tot["CD"])),
            ("  CD pressure", f"{co['CD_p']:+.5f}", ""),
            ("  CD friction", f"{co['CD_f']:+.5f}", ""),
            ("CY", f"{co['CY']:+.4f}", ""),
            ("Cl (roll)", f"{co['Cl']:+.4f}", ""),
            ("Cm (pitch)", f"{co['Cm']:+.4f}", _pct(co["Cm"], tot["Cm"])),
            ("Cn (yaw)", f"{co['Cn']:+.4f}", ""),
            ("Lift [N]", f"{co['L']:.4g}", ""),
            ("Drag [N]", f"{co['D']:.4g}", ""),
            ("Side [N]", f"{co['Y']:.4g}", ""),
            ("Cp min", f"{co['cp_min']:.3f}", ""),
            ("Cp max", f"{co['cp_max']:.3f}", "")]
    tb = axt.table(cellText=[list(r) for r in rows], colLabels=["ROI: " + name, "value", "% total"],
                   loc="center", cellLoc="left", colLoc="left", colWidths=[0.45, 0.35, 0.22])
    tb.auto_set_font_size(False)
    tb.set_fontsize(8.5)
    tb.scale(1, 1.5)
    for (r, _), cell in tb.get_celld().items():
        cell.set_edgecolor(GRID)
        if r == 0:
            cell.set_text_props(fontweight="bold")
    fig.suptitle(f"ROI '{name}'  —  " + _title(res, c), fontsize=11, fontweight="bold")
    _save(fig, res, f"02_roi_{_safe(name)}.png", log)


def _pct(a, b):
    return f"{100 * a / b:.1f} %" if abs(b) > 1e-9 else ""


def _safe(s):
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in s)


def plot_sections(res, spec, log):
    name = spec["roi"]
    m, c = res.mesh, res.primary
    mask = res.masks.get(name)
    if mask is None:
        log(f"  [경고] sections: ROI '{name}' 없음")
        return
    axis, pos = spec.get("axis", "y"), list(spec["positions"])
    curves = [(p, loads.section_curve(m, mask, c["cp"], axis, p)) for p in pos]
    curves = [(p, s) for p, s in curves if s is not None]
    if not curves:
        log(f"  [경고] sections: ROI '{name}' 에서 {axis} 단면이 형상과 만나지 않습니다.")
        return
    fig = plt.figure(figsize=(13, 5.2))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.6, 1])
    ax = fig.add_subplot(gs[0, 0])
    for i, (p, s) in enumerate(curves):
        col = SERIES[i % len(SERIES)]
        lab = f"{axis} = {p:g} m"
        if s["kind"] == "chord":
            u = s["upper"]
            ax.plot(s["xc"][u], s["cp"][u], "-", color=col, lw=2, label=lab + f" (c={s['chord']:.3g} m)")
            ax.plot(s["xc"][~u], s["cp"][~u], "--", color=col, lw=2)
        else:
            ax.plot(s["angle"], s["cp"], "-", color=col, lw=2, label=lab)
    ax.invert_yaxis()
    ax.axhline(0, color=AXIS, lw=0.8)
    if res.method == "panel":
        from .panel import cp_critical
        cpc = cp_critical(res.state["M"])
        if np.isfinite(cpc) and cpc > ax.get_ylim()[1]:
            ax.axhline(cpc, color=INK2, lw=1, ls=":")
            ax.text(ax.get_xlim()[1], cpc, " Cp*", va="center", color=INK2, fontsize=8)
    if curves[0][1]["kind"] == "chord":
        ax.set_xlabel("x / c")
        ax.plot([], [], "-", color=INK2, label="upper (solid)")
        ax.plot([], [], "--", color=INK2, label="lower (dashed)")
    else:
        ax.set_xlabel("angle around section (atan2(z, y)) [deg]")
    ax.set_ylabel("Cp  (axis reversed: suction up)")
    ax.legend(loc="best")
    ax.set_title(f"Section Cp — ROI '{name}'")
    # 단면 위치 그림
    ax3 = fig.add_subplot(gs[0, 1])
    pa, pb = (0, 2) if axis == "z" else (0, 1)     # 단면이 선으로 보이는 투영면
    ax3.scatter(m.centroid[~mask, pa], m.centroid[~mask, pb], s=1, color=GRID)
    ax3.scatter(m.centroid[mask, pa], m.centroid[mask, pb], s=2, color=AXIS)
    for i, (p, s) in enumerate(curves):
        P = s["points"]
        ax3.plot(P[:, pa], P[:, pb], ".", ms=3, color=SERIES[i % len(SERIES)])
    ax3.set_aspect("equal", adjustable="datalim")
    ax3.set_xlabel("xyz"[pa] + " [m]"), ax3.set_ylabel("xyz"[pb] + " [m]")
    ax3.set_title("section locations (ROI dark grey)", fontsize=9, fontweight="normal", color=INK2)
    fig.suptitle(_title(res, c), fontsize=10)
    _save(fig, res, f"03_sections_{_safe(name)}_{axis}.png", log)


def plot_loads(res, log):
    c = res.primary
    regs = list(c["coef"].keys())
    cols = {"total": INK2, **_roi_colors(res)}
    fig, axs = plt.subplots(1, 3, figsize=(14, 0.55 * len(regs) + 2.2), sharey=True)
    y = np.arange(len(regs))[::-1]
    for ax, key, lab in ((axs[0], "CL", "CL"), (axs[2], "Cm", "Cm (pitch, nose-up +)")):
        vals = [c["coef"][r][key] for r in regs]
        ax.barh(y, vals, height=0.6, color=[cols[r] for r in regs], edgecolor="white", linewidth=2)
        for yi, v in zip(y, vals):
            ax.text(v, yi, f" {v:+.4f} ", va="center", ha="left" if v >= 0 else "right", fontsize=8, color=INK)
        ax.axvline(0, color=AXIS, lw=0.8)
        ax.set_title(lab)
        ax.grid(axis="y", visible=False)
        _pad(ax, vals)
    ax = axs[1]
    cdp = np.array([c["coef"][r]["CD_p"] for r in regs])
    cdf = np.array([c["coef"][r]["CD_f"] for r in regs])
    ax.barh(y, cdp, height=0.6, color="#257de0", edgecolor="white", linewidth=2, label="pressure")
    ax.barh(y, cdf, height=0.6, left=np.where(cdp > 0, cdp, 0), color="#f47230",
            edgecolor="white", linewidth=2, label="friction")
    for yi, a, b in zip(y, cdp, cdf):
        ax.text(max(a, 0) + b, yi, f" {a + b:+.5f}", va="center", fontsize=8, color=INK)
    ax.axvline(0, color=AXIS, lw=0.8)
    ax.set_title("CD = pressure + friction")
    ax.legend(loc="lower right")
    ax.grid(axis="y", visible=False)
    _pad(ax, list(cdp + cdf) + list(cdp))
    axs[0].set_yticks(y, regs)
    fig.suptitle("Force / moment coefficients by region  —  " + _title(res, c), fontsize=10, fontweight="bold")
    fig.tight_layout()
    _save(fig, res, "04_loads.png", log)


def _pad(ax, vals):
    lo, hi = min(min(vals), 0), max(max(vals), 0)
    d = (hi - lo) or 1.0
    ax.set_xlim(lo - 0.25 * d, hi + 0.3 * d)


def plot_distribution(res, spec, log):
    name = spec["roi"]
    mask = res.masks.get(name)
    if mask is None:
        log(f"  [경고] distribution: ROI '{name}' 없음")
        return
    c = res.primary
    d = loads.distribution(res.mesh, mask, c["Fp"], c["Ff"], spec.get("axis", "y"),
                           int(spec.get("bins", 30)), c["alpha"], c["vhat"], res.state["q"])
    if d is None:
        return
    fig, axs = plt.subplots(1, 2, figsize=(12, 4.2))
    axs[0].step(d["s"], d["lift"], where="mid", color=SERIES[0], label="lift")
    axs[0].step(d["s"], d["drag"], where="mid", color=SERIES[1], label="drag")
    if np.abs(d["side"]).max() > 1e-3 * max(np.abs(d["lift"]).max(), 1e-12):
        axs[0].step(d["s"], d["side"], where="mid", color=SERIES[2], label="side")
    axs[0].set_xlabel(f"{d['axis']} [m]"), axs[0].set_ylabel("force per unit length [N/m]")
    axs[0].axhline(0, color=AXIS, lw=0.8)
    axs[0].legend()
    axs[0].set_title(f"Load distribution along {d['axis']}")
    axs[1].step(d["s"], d["ccl"] / res.ref["chord"], where="mid", color=SERIES[0])
    axs[1].set_xlabel(f"{d['axis']} [m]"), axs[1].set_ylabel("c·cl / c_ref")
    axs[1].axhline(0, color=AXIS, lw=0.8)
    axs[1].set_title("Span loading  c·cl / c_ref")
    fig.suptitle(f"ROI '{name}'  —  " + _title(res, c), fontsize=10, fontweight="bold")
    fig.tight_layout()
    _save(fig, res, f"05_distribution_{_safe(name)}_{d['axis']}.png", log)


def plot_sweep(res, log):
    if len(res.cases) < 2:
        return
    regs = list(res.primary["coef"].keys())
    cols = {"total": INK, **_roi_colors(res)}
    a = np.array([c["alpha"] for c in res.cases])
    fig, axs = plt.subplots(1, 4, figsize=(17, 4.2))
    for r in regs:
        get = lambda k: np.array([c["coef"][r][k] for c in res.cases])   # noqa: E731
        kw = dict(color=cols[r], marker="o", ms=4, label=r, lw=2.4 if r == "total" else 1.8)
        axs[0].plot(a, get("CL"), **kw)
        axs[1].plot(a, get("CD"), **kw)
        axs[2].plot(a, get("Cm"), **kw)
        axs[3].plot(get("CD"), get("CL"), **kw)
        if r == "total" and "CD_trefftz_total" in res.primary["coef"]["total"]:
            cdt = get("CD_trefftz_total")
            kt = dict(color=INK2, ls="--", marker="s", ms=3, lw=1.4, label="total (Trefftz CDi + friction)")
            axs[1].plot(a, cdt, **kt)
            axs[3].plot(cdt, get("CL"), **kt)
    for ax, (xl, yl) in zip(axs, (("α [deg]", "CL"), ("α [deg]", "CD"), ("α [deg]", "Cm"), ("CD", "CL"))):
        ax.set_xlabel(xl), ax.set_ylabel(yl)
        ax.axhline(0, color=AXIS, lw=0.8)
    axs[0].set_title("Lift curve"), axs[1].set_title("Drag"), axs[2].set_title("Pitching moment")
    axs[3].set_title("Drag polar")
    axs[0].legend(loc="upper left")
    axs[1].legend(loc="upper left")
    # 양력 기울기 (전체)
    cl = np.array([c["coef"]["total"]["CL"] for c in res.cases])
    if len(a) >= 2:
        k = np.polyfit(a, cl, 1)[0]
        axs[0].text(0.98, 0.04, f"total CLα = {k:.4f} /deg ({np.degrees(k):.3f} /rad)",
                    transform=axs[0].transAxes, va="bottom", ha="right", fontsize=8, color=INK2)
    s = res.state
    fig.suptitle(f"α sweep  —  M={s['M']:.3f}, V={s['V']:.1f} m/s, β={res.primary['beta']:.1f}°",
                 fontsize=10, fontweight="bold")
    fig.tight_layout()
    _save(fig, res, "06_sweep.png", log)


def make_all(res, log=print):
    """설정된 그림을 모두 만들고 {파일 이름: Figure} 를 돌려줍니다."""
    res.figures = {}
    _style()
    _cjk_font(list(res.masks.keys()), log)
    p = res.cfg["output"]["plots"]
    if "surface" in p:
        plot_surface(res, log, "cp")
    if "roi" in p:
        for k in res.masks:
            if k != "total" and res.masks[k].any():
                plot_roi(res, k, log)
    if "sections" in p:
        for spec in res.cfg["output"]["sections"]:
            plot_sections(res, spec, log)
    if "loads" in p:
        plot_loads(res, log)
    if "distribution" in p:
        for spec in res.cfg["output"]["distribution"]:
            plot_distribution(res, spec, log)
    if "sweep" in p:
        plot_sweep(res, log)
    if "cf" in p and res.cfg["analysis"]["viscous"]:
        plot_surface(res, log, "cf")
    if res.cfg["output"]["show"]:
        plt.show()
    return res.figures
