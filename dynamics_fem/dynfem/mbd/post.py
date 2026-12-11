"""MBD post-processing: CSV, plots, 3D animation (GIF), ParaView series and report."""
from __future__ import annotations

import os

import numpy as np

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Line3DCollection, Poly3DCollection  # noqa: E402

from ..output import plot_stack, set_axes_box  # noqa: E402
from .rigid import State  # noqa: E402

COLORS = plt.get_cmap("tab10")


def _safe(s):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in s)


def write_all(sysm, rec, od, O, S, log):
    t = rec.t
    keys = list(rec.data)
    np.savetxt(os.path.join(od, "results.csv"), np.column_stack([t] + [rec.data[k] for k in keys]),
               delimiter=",", header=",".join(["time_s"] + keys), comments="", fmt="%.9g")
    imgs = S.setdefault("images", [])
    if O.get("plots", True):
        d, lu, au = rec.data, rec.lu, rec.au

        def ser(prefix, names):
            return [(n.split("_")[0], d[f"{prefix}.{n}"]) for n in names if f"{prefix}.{n}" in d]

        for p in sysm.parts:
            n = p.name
            fn = f"part_{_safe(n)}.png"
            plot_stack(os.path.join(od, fn), t, [
                (f"CM position [{lu}]", ser(n, [f"{a}_{lu}" for a in "xyz"])),
                (f"CM velocity [{lu}/s]", ser(n, [f"v{a}_{lu}/s" for a in "xyz"])),
                (f"CM accel. [{lu}/s²]", ser(n, [f"a{a}_{lu}/s2" for a in "xyz"])),
                (f"angles [{au}]", ser(n, [f"{a}_{au}" for a in ("yaw", "pitch", "roll")])),
                (f"ang. velocity [{au}/s]", ser(n, [f"w{a}_{au}/s" for a in "xyz"]))],
                "time [s]", f"Part '{n}'")
            imgs.append((f"부품 '{n}' 운동", fn))
        for it in sysm.joints + sysm.motions:
            n = it.name
            panels = [("force [N]", ser(n, [f"F{a}_N" for a in "xyz"] + ["F_mag_N"])),
                      (f"torque [N{lu}]", ser(n, [f"T{a}_N{lu}" for a in "xyz"] + [f"T_mag_N{lu}"]))]
            extra = [k.split(".", 1)[1] for k in d if k.startswith(n + ".") and
                     any(s in k for s in ("drive_", "power_", "angle_", "ang_vel_", "disp_", "vel_"))]
            for k in extra:
                panels.append((k.replace("_", " "), [(k.split("_")[0], d[f"{n}.{k}"])]))
            fn = f"{'motion' if hasattr(it, 'joint') else 'joint'}_{_safe(n)}.png"
            plot_stack(os.path.join(od, fn), t, panels, "time [s]",
                       f"{'Motion' if hasattr(it, 'joint') else 'Joint'} '{n}' ({getattr(it, 'kind', getattr(it, 'dof', ''))}) "
                       "reaction on I part, global axes")
            imgs.append((f"{'모션' if hasattr(it, 'joint') else '조인트'} '{n}' 반력", fn))
        for e in sysm.elements:
            ks = [k for k in d if k.startswith(e.name + ".")]
            if not ks:
                continue
            fn = f"force_{_safe(e.name)}.png"
            plot_stack(os.path.join(od, fn), t, [(k.split(".", 1)[1], [("", d[k])]) for k in ks[:6]],
                       "time [s]", f"{e.kind} '{e.name}'")
            imgs.append((f"힘 요소 '{e.name}' ({e.kind})", fn))
        for m in sysm.markers:
            fn = f"marker_{_safe(m.name)}.png"
            plot_stack(os.path.join(od, fn), t, [
                (f"position [{lu}]", ser(m.name, [f"{a}_{lu}" for a in "xyz"])),
                (f"velocity [{lu}/s]", ser(m.name, [f"v{a}_{lu}/s" for a in "xyz"])),
                (f"accel. [{lu}/s²]", ser(m.name, [f"a{a}_{lu}/s2" for a in "xyz"]))],
                "time [s]", f"Marker '{m.name}' on '{m.part.name}'")
            imgs.append((f"마커 '{m.name}'", fn))
        plot_stack(os.path.join(od, "energy.png"), t, [
            ("energy [J]", [("kinetic", d["energy.kinetic_J"]), ("gravity", d["energy.gravity_J"]),
                            ("elastic", d["energy.elastic_J"]), ("total", d["energy.total_J"])]),
            ("constraint error [m]", [("max |Phi|", d["system.constraint_error"])])],
            "time [s]", "Energy and constraint error")
        imgs.append(("에너지 / 구속 오차", "energy.png"))
        view = Viewer(sysm, rec)
        view.snapshot(os.path.join(od, "model.png"), 0, labels=True)
        imgs.insert(0, ("모델 (t = 0, 부품·조인트)", "model.png"))
        if sysm.markers:
            view.trajectories(os.path.join(od, "trajectories.png"))
            imgs.append(("마커 궤적", "trajectories.png"))
        if O.get("animation", True):
            try:
                view.animate(os.path.join(od, "animation.gif"))
                imgs.append(("애니메이션", "animation.gif"))
            except Exception as ex:
                log(f"애니메이션 생성 실패(무시): {ex}")
    if O.get("vtk", True):
        write_vtk(sysm, rec, os.path.join(od, "vtk"))


class Viewer:
    def __init__(self, sysm, rec, max_frames=80):
        self.s, self.rec = sysm, rec
        self.L = sysm.units.L
        n = len(rec.t)
        self.frames = np.unique(np.linspace(0, n - 1, min(max_frames, n)).astype(int))
        # bounds over all frames
        pts = []
        for k in self.frames[:: max(1, len(self.frames) // 10)].tolist() + [self.frames[-1]]:
            pts.append(self._points(k))
        P = np.vstack([p for p in pts if len(p)])
        self.lo, self.hi = P.min(axis=0), P.max(axis=0)
        pad = 0.08 * np.max(self.hi - self.lo + 1e-12)
        self.lo, self.hi = self.lo - pad, self.hi + pad

    def _state(self, k):
        return State(self.s.all_parts, self.rec.Y[k])

    def _points(self, k):
        st = self._state(k)
        out = [st.r / self.L] if self.s.nb else []
        for p in self.s.all_parts:
            if p.tris is not None:
                r, A, _, _ = st.pose(p)
                out.append(((p.tris.reshape(-1, 3)[::7]) @ A.T + r) / self.L)
        for j in self.s.joints:
            out.append(st.marker(j.mi)[0][None, :] / self.L)
        return np.vstack(out)

    def draw(self, ax, k, labels=False):
        st = self._state(k)
        light = np.array([0.3, -0.5, 0.8]) / np.linalg.norm([0.3, -0.5, 0.8])
        polys, fcs = [], []
        for p in self.s.all_parts:
            if p.tris is None:
                continue
            r, A, _, _ = st.pose(p)
            T = (p.tris @ A.T + r) / self.L
            base = np.array((0.75, 0.75, 0.75) if p.is_ground else COLORS(p.index % 10)[:3])
            n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
            n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-30
            polys.append(T)
            fcs.append(np.clip(base * (0.55 + 0.45 * np.abs(n @ light))[:, None], 0, 1))
        ax.computed_zorder = False
        if polys:
            ax.add_collection3d(Poly3DCollection(np.vstack(polys), facecolors=np.vstack(fcs),
                                                 edgecolors=(0, 0, 0, 0.04), linewidths=0.1, zorder=1))
        for p in self.s.parts:
            if p.tris is None:
                c = st.r[p.index] / self.L
                ax.scatter(*c, s=60, color=COLORS(p.index % 10), depthshade=False, zorder=5)
        segs = []
        for e in self.s.elements:
            if hasattr(e, "mi") and hasattr(e, "mj") and e.kind in ("spring", "sforce", "bushing"):
                segs.append([st.marker(e.mi)[0] / self.L, st.marker(e.mj)[0] / self.L])
        if segs:
            ax.add_collection3d(Line3DCollection(segs, colors="crimson", linewidths=2, zorder=6))
        jp = np.array([st.marker(j.mi)[0] / self.L for j in self.s.joints]) if self.s.joints else np.zeros((0, 3))
        if len(jp):
            ax.scatter(jp[:, 0], jp[:, 1], jp[:, 2], s=18, color="k", depthshade=False, zorder=7)
        if labels:
            for p in self.s.parts:
                c = st.r[p.index] / self.L
                ax.text(*c, p.name, fontsize=8, color=COLORS(p.index % 10), fontweight="bold", zorder=10)
            for j, P in zip(self.s.joints, jp):
                ax.text(*P, f" {j.name}", fontsize=7, color="k", zorder=10)
        set_axes_box(ax, self.lo, self.hi)
        lu = self.s.units.length
        ax.set_xlabel(f"x [{lu}]")
        ax.set_ylabel(f"y [{lu}]")
        ax.set_zlabel(f"z [{lu}]")
        ax.view_init(elev=22, azim=-58)

    def snapshot(self, path, k, labels=False):
        fig = plt.figure(figsize=(8, 7))
        ax = fig.add_subplot(111, projection="3d")
        self.draw(ax, k, labels)
        ax.set_title(f"t = {self.rec.t[k]:.4g} s  (black dots: joints, red: springs/forces)", fontsize=9)
        fig.tight_layout()
        fig.savefig(path, dpi=120)
        plt.close(fig)

    def trajectories(self, path):
        fig = plt.figure(figsize=(8, 7))
        ax = fig.add_subplot(111, projection="3d")
        self.draw(ax, 0)
        lu = self.s.units.length
        for k, m in enumerate(self.s.markers):
            x, y, z = (self.rec.data[f"{m.name}.{a}_{lu}"] for a in "xyz")
            ax.plot(x, y, z, lw=1.8, label=m.name, zorder=8)
        ax.legend(fontsize=8)
        ax.set_title("Marker trajectories", fontsize=10)
        fig.tight_layout()
        fig.savefig(path, dpi=120)
        plt.close(fig)

    def animate(self, path, fps=15):
        from matplotlib.animation import FuncAnimation, PillowWriter

        fig = plt.figure(figsize=(7, 6))
        ax = fig.add_subplot(111, projection="3d")

        def update(i):
            ax.cla()
            k = self.frames[i]
            self.draw(ax, k)
            ax.set_title(f"t = {self.rec.t[k]:.4f} s", fontsize=10)
            return []

        FuncAnimation(fig, update, frames=len(self.frames), blit=False).save(path, writer=PillowWriter(fps=fps), dpi=80)
        plt.close(fig)


def write_vtk(sysm, rec, vdir):
    import meshio

    from ..output import write_pvd

    parts = [p for p in sysm.all_parts if p.tris is not None]
    if not parts:
        return
    os.makedirs(vdir, exist_ok=True)
    L = sysm.units.L
    pid = np.concatenate([np.full(3 * len(p.tris), p.index, np.int32) for p in parts])
    ntri = sum(len(p.tris) for p in parts)
    cells = [("triangle", np.arange(3 * ntri).reshape(-1, 3))]
    n = len(rec.t)
    frames = np.unique(np.linspace(0, n - 1, min(n, 200)).astype(int))
    entries = []
    for k in frames:
        st = State(sysm.all_parts, rec.Y[k])
        X = []
        V = []
        for p in parts:
            r, A, v, w = st.pose(p)
            s = p.tris.reshape(-1, 3) @ A.T
            X.append((s + r) / L)
            V.append((v + np.cross(w, s)) / L)
        fn = f"mbd_{k:05d}.vtu"
        meshio.Mesh(np.vstack(X), cells, point_data={"part_id": pid, "velocity": np.vstack(V).astype(np.float32)}
                    ).write(os.path.join(vdir, fn))
        entries.append((rec.t[k], fn))
    write_pvd(os.path.join(vdir, "mbd.pvd"), entries)


def report(sysm, S, rec, od):
    U = S["units"]
    lu, au = U["length"], U["angle"]
    L = ["# 다물체 동역학(MBD) 해석 결과", "",
         f"- 모델: **{S['model']}**, 단위: {lu}, kg, N, s, {au}", f"- 중력: {S['gravity']} {lu}/s²", "",
         "## 1. 부품 (STEP 형상에서 질량 특성 계산)", "",
         f"| 부품 | 질량 [kg] | 무게중심 [{lu}] | 주관성모멘트 [kg·{lu}²] | 출처 |", "|---|---|---|---|---|"]
    for p in S["parts"]:
        L.append(f"| {p['name']} | {p['mass_kg']:.6g} | {_f(p['cm'])} | {_f(p['principal_inertia_kg_len2'])} | "
                 f"{p.get('source', '직접 입력')} |")
    v = S["verify"]
    L += ["", "## 2. 모델 점검", "",
          f"- 구속식 {v['equations']}개 중 독립 {v['rank']}개 → **자유도 {v['dof']}** (Gruebler 계산 {v['gruebler']})"]
    for r in v["redundant"]:
        L.append(f"- ⚠ 중복 구속: '{r['name']}' 식 {r['equations']} 제외")
    L += ["", "| 조인트 | 종류 | I 부품 | J 부품 |", "|---|---|---|---|"]
    for j in sysm.joints:
        L.append(f"| {j.name} | {j.kind} | {j.mi.part.name} | {j.mj.part.name} |")
    for m in sysm.motions:
        L.append(f"| {m.name} (모션) | {m.dof}: `{m.expr.text}` | {m.joint.mi.part.name} | {m.joint.mj.part.name} |")
    if sysm.elements:
        L += ["", "| 힘 요소 | 종류 |", "|---|---|"] + [f"| {e.name} | {e.kind} |" for e in sysm.elements]
    sec = 3
    if "static" in S:
        st = S["static"]
        L += ["", f"## {sec}. 정적평형", "", f"- {'수렴' if st['converged'] else '⚠ 미수렴'} ({st['iterations']}회)"]
        for k, val in st["parts"].items():
            L.append(f"- '{k}' 무게중심: {_f(val)} {lu}")
        for k, val in st["reactions"].items():
            L.append(f"- 반력 '{k}': F = {_f(val['F_N'])} N")
        sec += 1
    if "dynamic" in S:
        D = S["dynamic"]
        ch = D["channels"]
        L += ["", f"## {sec}. 동역학 해석", "",
              f"- 0 ~ {D['end_time']:g} s, 출력 {D['steps']} 스텝, 적분기 {D['integrator']}, 함수 평가 {D['rhs_evaluations']}회",
              f"- 최대 구속 오차: {D['max_constraint_error']:.3g} m, 전체 에너지 변화: {D['energy_change_J']:.4g} J", "",
              "### 주요 결과 (최대/최소)", "", "| 채널 | 최대 | 시각 [s] | 최소 | 시각 [s] |", "|---|---|---|---|---|"]
        for it in sysm.joints + sysm.motions:
            for q in ("F_mag_N", f"T_mag_N{lu}", f"drive_torque_N{lu}", "drive_force_N", "power_W"):
                k = f"{it.name}.{q}"
                if k in ch:
                    L.append(_row(k, ch[k]))
        for e in sysm.elements:
            for k in ch:
                if k.startswith(e.name + ".") and ("force" in k or "torque" in k):
                    L.append(_row(k, ch[k]))
        for p in sysm.parts:
            for q in (f"a{a}_{lu}/s2" for a in "xyz"):
                L.append(_row(f"{p.name}.{q}", ch[f"{p.name}.{q}"]))
        for m in sysm.markers:
            for q in (f"a{a}_{lu}/s2" for a in "xyz"):
                L.append(_row(f"{m.name}.{q}", ch[f"{m.name}.{q}"]))
        sec += 1
    if S.get("images"):
        L += ["", f"## {sec}. 그림", ""]
        for cap, fn in S["images"]:
            L += [f"### {cap}", "", f"![{cap}]({fn})", ""]
    L += ["## 출력 파일", "", "- `results.csv`: 모든 채널 시간이력 (부품·조인트 반력·모션 구동력·힘 요소·마커·에너지)",
          "- `summary.json`: 모델 정보, 점검 결과, 채널별 최대/최소", "- `vtk/mbd.pvd`: ParaView 애니메이션", "- `log.txt`"]
    with open(os.path.join(od, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def _f(v):
    return "(" + ", ".join(f"{x:.4g}" for x in np.asarray(v, float)) + ")"


def _row(k, c):
    return f"| {k} | {c['max']:.5g} | {c['t_max']:.4g} | {c['min']:.5g} | {c['t_min']:.4g} |"
