"""Analysis pipeline: STEP + input file -> mesh -> FE matrices -> solvers -> results."""
from __future__ import annotations

import json
import os
import time as _time

import numpy as np

from . import output as out
from .assembly import StressRecovery, assemble, element_volumes, material_arrays, von_mises
from .config import load_config, normalize
from .geometry import build_mesh
from .loads import build_constraints, build_loads, nearest_node
from .solvers import (Damping, harmonic_direct, harmonic_modal, modal, participation, solver_name, static,
                      transient_direct, transient_modal)


class Log:
    def __init__(self, path=None, quiet=False):
        self.lines, self.path, self.quiet, self.t0 = [], path, quiet, _time.time()

    def __call__(self, msg=""):
        line = f"[{_time.time() - self.t0:7.1f}s] {msg}"
        self.lines.append(line)
        if not self.quiet:
            print(line, flush=True)

    def save(self):
        if self.path:
            with open(self.path, "w", encoding="utf-8") as f:
                f.write("\n".join(self.lines) + "\n")


def run(config, quiet=False):
    """Run an analysis from an input file path or an already parsed dict."""
    if isinstance(config, dict):
        cfg = normalize(dict(config))
        config_path = cfg.get("_base_dir", ".")
    else:
        config_path = config
        cfg = load_config(config_path)
    G, O, A = cfg["geometry"], cfg["output"], cfg["analysis"]
    scale, unit = G["scale"], G["unit"]
    od = O["dir"]
    os.makedirs(od, exist_ok=True)
    log = Log(os.path.join(od, "log.txt"), quiet)
    S = {"input": os.path.abspath(config_path), "step_file": G["step_file"], "unit": unit}
    log(f"STEP 파일: {G['step_file']}")

    # ---------------- mesh ----------------
    msize = cfg["mesh"].get("size")
    mesh = build_mesh(G["step_file"], msize * scale if msize else None, cfg["mesh"]["order"],
                      cfg["mesh"].get("min_size", 0) * scale or None,
                      int(cfg["mesh"].get("curvature_points", 12)), verbose=False)
    log(f"메시: 절점 {mesh.n_nodes:,} / 요소 {mesh.elems.shape[0]:,} "
        f"({'Tet10' if mesh.element.order == 2 else 'Tet4'}), 요소크기 {mesh.size / scale:.4g} {unit}, "
        f"자유도 {mesh.n_dof:,}")
    S["mesh"] = {"nodes": mesh.n_nodes, "elements": int(mesh.elems.shape[0]),
                 "element_type": "tet10" if mesh.element.order == 2 else "tet4",
                 "size": mesh.size / scale, "dof": mesh.n_dof,
                 "volumes": [v.tag for v in mesh.volumes], "surfaces": len(mesh.surfaces)}

    # ---------------- matrices ----------------
    E, nu, rho = material_arrays(mesh, cfg["materials"])
    K, M = assemble(mesh, E, nu, rho)
    vol = element_volumes(mesh)
    mass = float(np.sum(rho * vol))
    log(f"강성/질량 행렬 조립 완료. 총 질량 {mass:.6g} kg, 체적 {vol.sum() / scale ** 3:.6g} {unit}^3")
    log(f"선형 솔버: {solver_name()}")
    S["mass_kg"] = mass
    S["materials"] = [{k: m[k] for k in ("name", "E", "nu", "density", "yield_strength") if k in m}
                      for m in cfg["materials"]]
    strength = MaterialStrength(mesh, cfg["materials"])
    SR = StressRecovery(mesh, E, nu)

    # ---------------- BCs and loads ----------------
    fixed, groups = build_constraints(mesh, cfg["constraints"], scale)
    free = np.where(~fixed)[0]
    for g in groups:
        log(f"구속 '{g['name']}' ({g['type']}): 면 {g['surfaces']}, 절점 {len(g['nodes'])}")
    if not groups:
        log("경고: 구속조건이 없습니다 (자유-자유 상태). 강체모드가 포함됩니다.")
    loads = build_loads(mesh, M, cfg["loads"], scale, cfg["_base_dir"])
    for ld in loads:
        res = ld.vector.reshape(-1, 3).sum(axis=0)
        log(f"하중 '{ld.name}' ({ld.kind}): 합력 [{res[0]:.4g}, {res[1]:.4g}, {res[2]:.4g}] N, "
            f"시간함수 {ld.time.describe()}")
    S["constraints"] = [{"name": g["name"], "type": g["type"], "surfaces": g["surfaces"]} for g in groups]
    S["loads"] = [{"name": ld.name, "type": ld.kind, "time": ld.time.spec, "resultant_N":
                   ld.vector.reshape(-1, 3).sum(axis=0).tolist(),
                   **{k: v for k, v in ld.info.items() if k != "surfaces"},
                   "surfaces": ld.info.get("surfaces")} for ld in loads]

    probes = []
    for i, p in enumerate(cfg["probes"]):
        node, dist = nearest_node(mesh, np.asarray(p["point"], float) * scale)
        probes.append({"name": p.get("name", f"probe_{i + 1}"), "node": node,
                       "point": (mesh.nodes[node] / scale).tolist(), "distance": dist / scale})
        log(f"측정점 '{probes[-1]['name']}': 절점 {node} ({dist / scale:.3g} {unit} 떨어짐)")
    S["probes"] = probes

    vtk = out.VtkWriter(mesh, scale, os.path.join(od, "vtk")) if O["vtk"] else None
    rend = out.ShapeRenderer(mesh, scale) if O["plots"] else None
    if vtk:
        vtk.write("mesh.vtu", {"node_id": np.arange(mesh.n_nodes, dtype=np.int32)})
    # load application preview
    if rend:
        out.setup_figure(os.path.join(od, "setup_loads.png"), mesh, scale, groups, loads)

    report = Report(S, unit)

    # ---------------- static ----------------
    if "static" in A:
        if not groups:
            log("정적해석 건너뜀: 구속조건이 없습니다.")
        else:
            T_ref = A.get("transient", {}).get("end_time", 1.0)
            tt = np.linspace(0, T_ref, 20001)
            F = np.zeros(mesh.n_dof)
            mult = []
            for ld in loads:
                ft = ld.time(tt)
                m = float(ft[np.argmax(np.abs(ft))]) if A["static"].get("multiplier", "peak") == "peak" else 1.0
                mult.append(m)
                F += m * ld.vector
            u = static(K, F, free)
            s = SR.nodal_stress(u)
            vm = von_mises(s)
            U = np.linalg.norm(u.reshape(-1, 3), axis=1)
            iu, iv = int(np.argmax(U)), int(np.argmax(vm))
            R = K @ u - F
            reac = {g["name"]: R[g["dofs"]].reshape(-1, 3).sum(axis=0).tolist() for g in groups}
            st = {"load_multipliers": mult, "safety_factor": strength.safety(vm), "max_displacement": U[iu] / scale, "max_disp_node": iu,
                  "max_disp_location": (mesh.nodes[iu] / scale).tolist(),
                  "max_von_mises_MPa": vm[iv] / 1e6, "max_vm_node": iv,
                  "max_vm_location": (mesh.nodes[iv] / scale).tolist(), "reactions_N": reac,
                  "probes": {p["name"]: (u[3 * p["node"]:3 * p["node"] + 3] / scale).tolist() for p in probes}}
            S["static"] = st
            log(f"정적해석: 최대 변위 {U[iu] / scale:.5g} {unit}, 최대 von Mises {vm[iv] / 1e6:.5g} MPa"
                + strength.describe(st["safety_factor"]))
            if vtk:
                vtk.write("static.vtu", {"displacement": u.reshape(-1, 3) / scale, "displacement_mag": U / scale,
                                         **out.stress_fields(s)})
            if rend:
                d = u / scale
                fac = rend.auto_factor(d)
                rend.figure(os.path.join(od, "static_von_mises.png"), d, vm / 1e6, fac, "von Mises [MPa]",
                            f"Static: von Mises (deformation x{fac:.3g})")
                report.images.append(("정적해석 von Mises 응력", "static_von_mises.png"))

    # ---------------- modal ----------------
    need_modal = any(k in A for k in ("modal", "transient", "harmonic"))
    modes = None
    if need_modal:
        uses_modal_basis = (A.get("transient", {}).get("method") == "modal" or
                            A.get("harmonic", {}).get("method", "modal") == "modal" and "harmonic" in A)
        n_modes = int(A.get("modal", {}).get("n_modes", 30 if uses_modal_basis else 10))
        freqs, omega, Phi = modal(K, M, free, n_modes)
        eff, tot = participation(M, Phi, free)
        modes = (freqs, omega, Phi)
        frac = eff / np.where(tot > 0, tot, 1)
        S["modal"] = {"frequencies_Hz": freqs.tolist(),
                      "effective_mass_fraction": frac.tolist(),
                      "cumulative_mass_fraction": np.cumsum(frac, axis=0)[-1].tolist()}
        log("고유진동수 [Hz]: " + ", ".join(f"{f:.4g}" for f in freqs))
        n_rigid = int(np.sum(freqs < 1e-3 * max(freqs.max(), 1e-12) + 1e-6))
        if n_rigid and groups:
            log(f"경고: 0 Hz 근처 모드 {n_rigid}개 — 구속이 부족해 강체운동이 가능합니다.")
        if O["plots"]:
            out.write_csv(os.path.join(od, "modes.csv"),
                          ["mode", "freq_Hz", "eff_mass_x", "eff_mass_y", "eff_mass_z"],
                          [np.arange(1, len(freqs) + 1), freqs, frac[:, 0], frac[:, 1], frac[:, 2]])
            out.mode_grid(rend, os.path.join(od, "mode_shapes.png"), Phi, freqs, scale)
            report.images.append(("고유모드 형상", "mode_shapes.png"))
        if vtk:
            pd = {}
            for i in range(len(freqs)):
                pd[f"mode{i + 1:02d}_{freqs[i]:.2f}Hz"] = Phi[:, i].reshape(-1, 3) / scale
            vtk.write("modes.vtu", pd)

    # ---------------- damping ----------------
    D = cfg["damping"]
    damp = Damping(M, K)
    cmodal = None
    if modes is not None:
        freqs, omega, Phi = modes
        if D["type"] == "modal":
            z = float(D.get("ratio", 0.02))
            cmodal = 2 * z * omega
            # direct methods: exact ratio z on computed modes (low-rank term) and stiffness-proportional
            # damping that reaches z at the highest computed mode and grows above it
            w_last = float(omega[-1])
            beta_k = 2 * z / w_last if w_last > 0 else 0.0
            c_lr = np.clip(2 * z * omega - beta_k * omega ** 2, 0.0, None)
            damp = Damping(M, K, 0.0, beta_k, M @ Phi, c_lr)
            S["damping"] = {"type": "modal", "ratio": z,
                            "direct_methods": f"계산된 {len(omega)}개 모드에 감쇠비 {z} 정확히 적용, "
                                              f"{freqs[-1]:.4g} Hz 이상 모드는 강성비례 감쇠(beta={beta_k:.3g})"}
        elif D["type"] == "rayleigh":
            alpha, beta = float(D.get("alpha", 0)), float(D.get("beta", 0))
            cmodal = alpha + beta * omega ** 2
            damp = Damping(M, K, alpha, beta)
            S["damping"] = {"type": "rayleigh", "alpha": alpha, "beta": beta,
                            "mode_ratios": (cmodal / np.where(omega > 0, 2 * omega, np.inf)).tolist()}
        else:
            cmodal = np.zeros_like(omega)
            S["damping"] = {"type": "none"}
    elif D["type"] == "rayleigh":
        damp = Damping(M, K, float(D.get("alpha", 0)), float(D.get("beta", 0)))

    # ---------------- transient ----------------
    if "transient" in A:
        tr = A["transient"]
        freqs, omega, Phi = modes
        T = tr["end_time"]
        fmax = max(freqs[-1], 1e-9)
        dt = float(tr["time_step"]) if "time_step" in tr else min(1.0 / (20 * fmax), T / 200)
        n_steps = int(np.ceil(T / dt - 1e-9))
        dt = T / n_steps
        t = np.linspace(0, T, n_steps + 1)
        log(f"과도응답해석 ({tr['method']}): dt = {dt:.4g} s, {n_steps} 스텝, "
            f"최고 모드 {fmax:.4g} Hz (주기당 {1 / (fmax * dt):.1f} 스텝)")
        if tr["method"] == "modal":
            log(f"  모드중첩: {len(freqs)}개 모드 사용. 하중 주파수 성분이 {fmax:.4g} Hz 보다 높으면 모드 수를 늘리세요.")
        H = np.array([ld.time(t) for ld in loads]) if loads else np.zeros((0, len(t)))
        if O["plots"] and loads:
            out.plot_lines(os.path.join(od, "load_history.png"), t * 1e3,
                           [(ld.name, H[i]) for i, ld in enumerate(loads)], "time [ms]", "load multiplier f(t)",
                           "Load time functions")
            report.images.append(("하중 시간함수", "load_history.png"))
        rec = TransientRecorder(mesh, scale, t, K, M, damp, loads, H, groups, probes, SR, vtk,
                                int(tr.get("output_frames", 100)), bool(tr.get("stress_every_step", True)),
                                O["animation"] and O["plots"])
        prog = Progress(log)
        gamma, nbeta = float(tr.get("gamma", 0.5)), float(tr.get("beta", 0.25))
        if tr["method"] == "direct":
            transient_direct(K, M, damp, free, loads, t, rec, gamma, nbeta, prog)
        else:
            transient_modal(omega, cmodal, Phi, free, loads, t, rec, gamma, nbeta, prog)
        res = rec.finish(od, rend, report, log)
        res["safety_factor"] = strength.safety(rec.env_vm)
        if res["safety_factor"]:
            log("  시간 전체 최대응력 기준" + strength.describe(res["safety_factor"]).lstrip(","))
        res.update({"method": tr["method"], "dt": dt, "n_steps": n_steps, "end_time": T})
        if "static" in S and S["static"]["max_displacement"] > 0:
            res["dynamic_amplification_disp"] = res["max_displacement"] / S["static"]["max_displacement"]
            res["dynamic_amplification_vm"] = res["max_von_mises_MPa"] / max(S["static"]["max_von_mises_MPa"], 1e-30)
        S["transient"] = res

    # ---------------- harmonic ----------------
    if "harmonic" in A:
        S["harmonic"] = run_harmonic(A["harmonic"], mesh, scale, K, M, damp, free, loads, modes, cmodal,
                                     probes, SR, vtk, rend, od, report, log)

    with open(os.path.join(od, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(_jsonable(S), f, indent=2, ensure_ascii=False)
    report.write(os.path.join(od, "report.md"))
    log(f"완료. 결과 폴더: {od}")
    log.save()
    return S


# --------------------------------------------------------------------------
class MaterialStrength:
    """Safety factor = yield strength / max von Mises, per material with a yield strength."""

    def __init__(self, mesh, materials):
        self.items = []
        for m in materials:
            if "yield_strength" not in m:
                continue
            mask = np.ones(len(mesh.elems), bool) if not m.get("volumes") else np.isin(mesh.elem_volume, m["volumes"])
            self.items.append((m["name"], m["yield_strength"], np.unique(mesh.elems[mask].ravel())))

    def safety(self, vm):
        out = {}
        for name, sy, nodes in self.items:
            mx = float(vm[nodes].max()) if len(nodes) else 0.0
            out[name] = {"yield_MPa": sy / 1e6, "max_von_mises_MPa": mx / 1e6,
                         "safety_factor": (sy / mx) if mx > 0 else float("inf")}
        return out

    @staticmethod
    def describe(sf):
        return "".join(f", 안전계수({k}) {v['safety_factor']:.3g}" for k, v in sf.items())


class Progress:
    def __init__(self, log, every=10):
        self.log, self.every, self.last = log, every, -1

    def __call__(self, i, n):
        pct = int(100 * i / n)
        if pct // self.every != self.last:
            self.last = pct // self.every
            self.log(f"  진행 {pct:3d}% ({i}/{n})")


class TransientRecorder:
    def __init__(self, mesh, scale, t, K, M, damp, loads, H, groups, probes, SR, vtk, n_frames,
                 stress_every_step, animation):
        self.mesh, self.scale, self.t = mesh, scale, t
        nt, nn = len(t), mesh.n_nodes
        self.loads, self.H, self.groups, self.probes, self.SR, self.vtk = loads, H, groups, probes, SR, vtk
        self.stress_every = stress_every_step
        n_steps = nt - 1
        self.frame_steps = set(np.unique(np.round(np.linspace(0, n_steps, min(n_frames, n_steps) + 1)).astype(int)).tolist())
        n_anim = min(40, n_steps)
        self.anim_steps = set(np.unique(np.round(np.linspace(0, n_steps, n_anim + 1)).astype(int)).tolist()) if animation else set()
        self.umax = np.zeros(nt)
        self.umax_node = np.zeros(nt, int)
        self.vmmax = np.full(nt, np.nan)
        self.vmmax_node = np.zeros(nt, int)
        self.env_u = np.zeros(nn)
        self.env_vm = np.zeros(nn)
        self.env_vm_t = np.zeros(nn)
        self.pu = np.zeros((len(probes), nt, 3))
        self.pv = np.zeros((len(probes), nt, 3))
        self.pa = np.zeros((len(probes), nt, 3))
        self.reac = np.zeros((len(groups), nt, 3))
        self.Kg = [K[g["dofs"]] for g in groups]
        self.Cg = [damp.rows(g["dofs"]) for g in groups]
        self.Mg = [M[g["dofs"]] for g in groups]
        self.Fg = [np.array([ld.vector[g["dofs"]] for ld in loads]).T if loads else None for g in groups]
        self.pvd, self.anim = [], []
        self.peak = {"vm": -1.0, "u": None, "step": 0}

    def __call__(self, n, t, u, v, a):
        U = np.linalg.norm(u.reshape(-1, 3), axis=1)
        i = int(np.argmax(U))
        self.umax[n], self.umax_node[n] = U[i], i
        np.maximum(self.env_u, U, out=self.env_u)
        for k, p in enumerate(self.probes):
            j = 3 * p["node"]
            self.pu[k, n], self.pv[k, n], self.pa[k, n] = u[j:j + 3], v[j:j + 3], a[j:j + 3]
        for k, g in enumerate(self.groups):
            R = self.Kg[k] @ u + self.Cg[k](v) + self.Mg[k] @ a
            if self.Fg[k] is not None:
                R = R - self.Fg[k] @ self.H[:, n]
            self.reac[k, n] = R.reshape(-1, 3).sum(axis=0)
        is_frame = n in self.frame_steps
        s = vm = None
        if self.stress_every or is_frame or n in self.anim_steps:
            s = self.SR.nodal_stress(u)
            vm = von_mises(s)
            j = int(np.argmax(vm))
            self.vmmax[n], self.vmmax_node[n] = vm[j], j
            upd = vm > self.env_vm
            self.env_vm[upd] = vm[upd]
            self.env_vm_t[upd] = t
            if vm[j] > self.peak["vm"]:
                self.peak = {"vm": float(vm[j]), "u": u.copy(), "s": s, "step": n}
        if is_frame and self.vtk:
            name = f"transient_{n:06d}.vtu"
            sc = self.scale
            self.vtk.write(name, {"displacement": u.reshape(-1, 3) / sc, "displacement_mag": U / sc,
                                  "velocity": v.reshape(-1, 3) / sc, "acceleration_m_s2": a.reshape(-1, 3),
                                  **out.stress_fields(s)})
            self.pvd.append((t, name))
        if n in self.anim_steps:
            self.anim.append((t, u / self.scale, vm / 1e6))

    def finish(self, od, rend, report, log):
        t, sc = self.t, self.scale
        mesh = self.mesh
        ku = int(np.argmax(self.umax))
        valid = ~np.isnan(self.vmmax)
        kv = int(np.nanargmax(self.vmmax))
        nv = int(self.vmmax_node[kv])
        res = {"max_displacement": self.umax[ku] / sc, "max_disp_time": float(t[ku]),
               "max_disp_node": int(self.umax_node[ku]),
               "max_disp_location": (mesh.nodes[self.umax_node[ku]] / sc).tolist(),
               "max_von_mises_MPa": self.vmmax[kv] / 1e6, "max_vm_time": float(t[kv]), "max_vm_node": nv,
               "max_vm_location": (mesh.nodes[nv] / sc).tolist(),
               "stress_every_step": self.stress_every}
        res["probes"] = {}
        for k, p in enumerate(self.probes):
            mag = np.linalg.norm(self.pu[k], axis=1)
            j = int(np.argmax(mag))
            res["probes"][p["name"]] = {
                "max_disp": float(mag[j] / sc), "time": float(t[j]),
                "max_abs_disp_xyz": (np.max(np.abs(self.pu[k]), axis=0) / sc).tolist(),
                "max_abs_vel_xyz": (np.max(np.abs(self.pv[k]), axis=0) / sc).tolist(),
                "max_abs_acc_xyz_m_s2": np.max(np.abs(self.pa[k]), axis=0).tolist()}
        res["reactions_peak_N"] = {g["name"]: np.max(np.abs(self.reac[k]), axis=0).tolist()
                                   for k, g in enumerate(self.groups)}
        log(f"과도응답: 최대 변위 {res['max_displacement']:.5g} {report.unit} @ {t[ku] * 1e3:.4g} ms, "
            f"최대 von Mises {res['max_von_mises_MPa']:.5g} MPa @ {t[kv] * 1e3:.4g} ms")

        # CSV
        hdr = ["time_s", f"max_disp_{report.unit}", "max_von_mises_MPa"]
        cols = [t, self.umax / sc, self.vmmax / 1e6]
        for k, p in enumerate(self.probes):
            for q, lab, f in (("u", report.unit, 1 / sc), ("v", f"{report.unit}/s", 1 / sc), ("a", "m/s2", 1.0)):
                arr = {"u": self.pu, "v": self.pv, "a": self.pa}[q][k]
                for c, ax in enumerate("xyz"):
                    hdr.append(f"{p['name']}_{q}{ax}_{lab}")
                    cols.append(arr[:, c] * f)
        for k, g in enumerate(self.groups):
            for c, ax in enumerate("xyz"):
                hdr.append(f"reaction_{g['name']}_F{ax}_N")
                cols.append(self.reac[k][:, c])
        for i, ld in enumerate(self.loads):
            hdr.append(f"load_{ld.name}_multiplier")
            cols.append(self.H[i])
        out.write_csv(os.path.join(od, "time_history.csv"), hdr, cols)

        if self.vtk:
            out.write_pvd(os.path.join(od, "vtk", "transient.pvd"), self.pvd)
            self.vtk.write("transient_envelope.vtu", {
                "max_displacement_mag": self.env_u / sc, "max_von_mises_MPa": self.env_vm / 1e6,
                "time_of_max_von_mises_s": self.env_vm_t})
            if self.peak["u"] is not None:
                u = self.peak["u"]
                self.vtk.write("transient_peak_stress.vtu", {"displacement": u.reshape(-1, 3) / sc,
                                                             **out.stress_fields(self.peak["s"])})
        if rend:
            tm = t * 1e3
            out.plot_stack(os.path.join(od, "transient_max.png"), tm, [
                (f"max |u| [{report.unit}]", [("max |u|", self.umax / sc)]),
                ("max von Mises [MPa]", [("max VM", tm[valid], self.vmmax[valid] / 1e6)])],
                "time [ms]", "Transient response: maxima over the model")
            report.images.append(("과도응답 최대 변위/응력 이력", "transient_max.png"))
            for k, p in enumerate(self.probes):
                fn = f"probe_{_safe(p['name'])}.png"
                out.plot_stack(os.path.join(od, fn), tm, [
                    (f"disp [{report.unit}]", [(f"u{a}", self.pu[k][:, c] / sc) for c, a in enumerate("xyz")]),
                    (f"vel [{report.unit}/s]", [(f"v{a}", self.pv[k][:, c] / sc) for c, a in enumerate("xyz")]),
                    ("acc [m/s²]", [(f"a{a}", self.pa[k][:, c]) for c, a in enumerate("xyz")])],
                    "time [ms]", f"Probe '{p['name']}' (node {p['node']})")
                report.images.append((f"측정점 '{p['name']}' 응답", fn))
            if self.groups:
                out.plot_stack(os.path.join(od, "reactions.png"), tm, [
                    (f"{g['name']} [N]", [(f"F{a}", self.reac[k][:, c]) for c, a in enumerate("xyz")])
                    for k, g in enumerate(self.groups)], "time [ms]", "Reaction forces at constraints")
                report.images.append(("구속면 반력", "reactions.png"))
            if self.peak["u"] is not None:
                d = self.peak["u"] / sc
                fac = rend.auto_factor(d)
                vmp = von_mises(self.peak["s"]) / 1e6
                rend.figure(os.path.join(od, "transient_peak_von_mises.png"), d, vmp, fac, "von Mises [MPa]",
                            f"Peak stress instant t = {t[self.peak['step']] * 1e3:.4g} ms (deformation x{fac:.3g})")
                report.images.append(("최대 응력 시점의 von Mises 분포", "transient_peak_von_mises.png"))
            rend.figure(os.path.join(od, "transient_envelope_von_mises.png"), None, self.env_vm / 1e6, 1.0,
                        "max von Mises over time [MPa]", "Envelope of von Mises stress")
            report.images.append(("시간 전체 von Mises 최대값 분포(엔벨로프)", "transient_envelope_von_mises.png"))
            if self.anim:
                fac = 0.08 * rend.size / (self.env_u.max() / sc) if self.env_u.max() > 0 else 1.0
                try:
                    out.animate(rend, os.path.join(od, "transient.gif"), [a[1] for a in self.anim],
                                [a[0] for a in self.anim], fac, [a[2] for a in self.anim],
                                float(np.max(self.env_vm) / 1e6), "von Mises [MPa]")
                    report.images.append(("과도응답 애니메이션", "transient.gif"))
                except Exception as e:  # animation is optional
                    log(f"애니메이션 생성 실패(무시): {e}")
        return res


def run_harmonic(h, mesh, scale, K, M, damp, free, loads, modes, cmodal, probes, SR, vtk, rend, od, report, log):
    freqs_m, omega, Phi = modes
    if "frequencies" in h:
        f = np.asarray(h["frequencies"], float)
    else:
        f0, f1 = map(float, h["freq_range"])
        n = int(h.get("n_points", 300))
        f = np.geomspace(f0, f1, n) if h.get("spacing", "linear") == "log" else np.linspace(f0, f1, n)
        undamped = cmodal is None or not np.any(cmodal > 0)
        if h["method"] == "modal" and h.get("include_modes", True) and not undamped:
            inr = freqs_m[(freqs_m >= f0) & (freqs_m <= f1)]
            f = np.unique(np.concatenate([f, inr, inr * 0.995, inr * 1.005]))
            f = f[(f >= f0) & (f <= f1)]
    if "loads" in h:
        names = set(h["loads"])
        unknown = names - {ld.name for ld in loads}
        if unknown:
            raise ValueError(f"analysis.harmonic.loads: 정의되지 않은 하중 이름 {sorted(unknown)}")
        loads = [ld for ld in loads if ld.name in names]
    if not loads:
        raise ValueError("조화응답해석에는 하중이 필요합니다.")
    ls = float(h.get("load_scale", 1.0))
    if ls != 1.0:
        loads = [_scaled(ld, ls) for ld in loads]
    log("  가진 하중: " + ", ".join(f"{ld.name}(합력 {np.round(ld.vector.reshape(-1, 3).sum(0), 4).tolist()} N, "
                               f"위상 {ld.phase_deg:g}°)" for ld in loads))
    log(f"조화응답해석 ({h['method']}): {f[0]:.4g} ~ {f[-1]:.4g} Hz, {len(f)} 점")
    if cmodal is None or not np.any(cmodal > 0):
        log("  주의: 감쇠가 없어 공진점 응답이 매우 큽니다 (이론상 무한대). damping 을 지정하는 것을 권장합니다.")
    if h["method"] == "modal" and f[-1] > 0.67 * freqs_m[-1]:
        log(f"  주의: 최고 해석주파수가 계산된 최고 모드({freqs_m[-1]:.4g} Hz)에 가깝습니다. n_modes 를 늘리는 것을 권장합니다.")
    W = 2 * np.pi * f
    nn = mesh.n_nodes
    umax = np.zeros(len(f))
    umax_node = np.zeros(len(f), int)
    pu = np.zeros((len(probes), len(f), 3), complex)
    U_at = {}
    keep = set()
    if h["method"] == "modal":
        Q = harmonic_modal(omega, cmodal, Phi, loads, f)
        for s in range(0, len(f), 50):
            Uc = Phi @ Q[:, s:s + 50]
            amp = np.sqrt((np.abs(Uc.reshape(nn, 3, -1)) ** 2).sum(axis=1))
            umax[s:s + 50] = amp.max(axis=0)
            umax_node[s:s + 50] = amp.argmax(axis=0)
            for k, p in enumerate(probes):
                pu[k, s:s + 50] = Uc[3 * p["node"]:3 * p["node"] + 3].T
        get_u = lambda i: Phi @ Q[:, i]
    else:
        sols = []
        for i, u in enumerate(harmonic_direct(K, M, damp, free, loads, f, Progress(log))):
            amp = np.sqrt((np.abs(u.reshape(nn, 3)) ** 2).sum(axis=1))
            umax[i], umax_node[i] = amp.max(), amp.argmax()
            for k, p in enumerate(probes):
                pu[k, i] = u[3 * p["node"]:3 * p["node"] + 3]
            sols.append(u)
        get_u = lambda i: sols[i]
    ip = int(np.argmax(umax))
    res = {"method": h["method"], "freq_range_Hz": [float(f[0]), float(f[-1])], "n_points": len(f),
           "peak_freq_Hz": float(f[ip]), "peak_disp_amplitude": float(umax[ip] / scale),
           "peak_disp_node": int(umax_node[ip])}
    out_f = [float(f[ip])] + [float(x) for x in h.get("output_frequencies", [])]
    res["outputs"] = {}
    phases = np.linspace(0, 2 * np.pi, 36, endpoint=False)
    for fo in out_f:
        i = int(np.argmin(np.abs(f - fo)))
        uc = get_u(i)
        vm_env = np.zeros(nn)
        for ph in phases:
            vm_env = np.maximum(vm_env, von_mises(SR.nodal_stress(np.real(uc * np.exp(1j * ph)))))
        j = int(np.argmax(vm_env))
        res["outputs"][f"{f[i]:.4g}Hz"] = {"max_von_mises_amplitude_MPa": vm_env[j] / 1e6, "node": j,
                                           "location": (mesh.nodes[j] / scale).tolist(),
                                           "max_disp_amplitude": float(umax[i] / scale)}
        log(f"  {f[i]:.4g} Hz: 변위 진폭 최대 {umax[i] / scale:.5g} {report.unit}, von Mises 진폭 최대 {vm_env[j] / 1e6:.5g} MPa")
        amp = np.abs(uc.reshape(-1, 3))
        if vtk:
            vtk.write(f"harmonic_{f[i]:.4g}Hz.vtu", {
                "disp_real": np.real(uc).reshape(-1, 3) / scale, "disp_imag": np.imag(uc).reshape(-1, 3) / scale,
                "disp_amplitude": np.sqrt((amp ** 2).sum(axis=1)) / scale, "von_mises_amplitude_MPa": vm_env / 1e6})
        if rend:
            d = np.real(uc * np.exp(-1j * np.angle(uc[np.argmax(np.abs(uc))]))) / scale
            fac = rend.auto_factor(d)
            fn = f"harmonic_{f[i]:.4g}Hz_von_mises.png"
            rend.figure(os.path.join(od, fn), d, vm_env / 1e6, fac, "von Mises amplitude [MPa]",
                        f"Harmonic response at {f[i]:.4g} Hz (deformation x{fac:.3g})")
            report.images.append((f"{f[i]:.4g} Hz 조화응답 von Mises 진폭", fn))
    # CSV + plots
    hdr = ["freq_Hz", f"max_disp_amp_{report.unit}"]
    cols = [f, umax / scale]
    for k, p in enumerate(probes):
        for c, ax in enumerate("xyz"):
            hdr += [f"{p['name']}_u{ax}_amp_{report.unit}", f"{p['name']}_u{ax}_phase_deg",
                    f"{p['name']}_a{ax}_amp_m_s2"]
            cols += [np.abs(pu[k, :, c]) / scale, np.degrees(np.angle(pu[k, :, c])), W ** 2 * np.abs(pu[k, :, c])]
    out.write_csv(os.path.join(od, "frequency_response.csv"), hdr, cols)
    if rend:
        vl = freqs_m[(freqs_m >= f[0]) & (freqs_m <= f[-1])]
        out.plot_lines(os.path.join(od, "frf_max.png"), f, [("max |u|", umax / scale)], "frequency [Hz]",
                       f"max displacement amplitude [{report.unit}]", "Frequency response (max over model)",
                       logy=True, vlines=vl)
        report.images.append(("주파수응답: 모델 최대 변위 진폭", "frf_max.png"))
        for k, p in enumerate(probes):
            fn = f"frf_{_safe(p['name'])}.png"
            out.plot_stack(os.path.join(od, fn), f, [
                (f"|u| [{report.unit}]", [(f"u{a}", np.abs(pu[k, :, c]) / scale) for c, a in enumerate("xyz")]),
                ("phase [deg]", [(f"u{a}", np.degrees(np.angle(pu[k, :, c]))) for c, a in enumerate("xyz")])],
                "frequency [Hz]", f"FRF at probe '{p['name']}'")
            report.images.append((f"측정점 '{p['name']}' 주파수응답", fn))
    return res


# --------------------------------------------------------------------------
class Report:
    def __init__(self, S, unit):
        self.S, self.unit, self.images = S, unit, []

    def write(self, path):
        S, u = self.S, self.unit
        L = ["# 동역학 해석 결과 보고서", ""]
        L += ["## 1. 모델", "",
              f"- STEP 파일: `{os.path.basename(S['step_file'])}`",
              f"- 메시: {S['mesh']['element_type'].upper()} 요소 {S['mesh']['elements']:,}개, "
              f"절점 {S['mesh']['nodes']:,}개, 자유도 {S['mesh']['dof']:,}, 요소크기 {S['mesh']['size']:.4g} {u}",
              f"- 총 질량: {S['mass_kg']:.6g} kg", ""]
        L += ["| 재료 | E [GPa] | ν | 밀도 [kg/m³] | 항복강도 [MPa] |", "|---|---|---|---|---|"]
        for m in S["materials"]:
            sy = f"{m['yield_strength'] / 1e6:.4g}" if "yield_strength" in m else "-"
            L.append(f"| {m['name']} | {m['E'] / 1e9:.4g} | {m['nu']:.3g} | {m['density']:.5g} | {sy} |")
        L += ["", "## 2. 경계조건 및 하중", "", "| 구분 | 이름 | 종류 | 면 번호 | 내용 |", "|---|---|---|---|---|"]
        for c in S["constraints"]:
            L.append(f"| 구속 | {c['name']} | {c['type']} | {c['surfaces']} | |")
        for ld in S["loads"]:
            r = ld["resultant_N"]
            L.append(f"| 하중 | {ld['name']} | {ld['type']} | {ld.get('surfaces') or '-'} | "
                     f"합력 [{r[0]:.4g}, {r[1]:.4g}, {r[2]:.4g}] N, 시간함수 {ld['time']} |")
        if "damping" in S:
            L += ["", f"- 감쇠: {S['damping']}"]
        if os.path.exists(os.path.join(os.path.dirname(path), "setup_loads.png")):
            L += ["", "![경계조건](setup_loads.png)"]
        sec = 3
        if "static" in S:
            st = S["static"]
            L += ["", f"## {sec}. 정적해석 (하중 최대값 기준)", "",
                  f"- 최대 변위: **{st['max_displacement']:.5g} {u}** (위치 {_fmt(st['max_disp_location'])})",
                  f"- 최대 von Mises 응력: **{st['max_von_mises_MPa']:.5g} MPa** (위치 {_fmt(st['max_vm_location'])})"]
            L += _sf_lines(st.get("safety_factor"))
            for k, v in st["reactions_N"].items():
                L.append(f"- 반력 '{k}': [{v[0]:.4g}, {v[1]:.4g}, {v[2]:.4g}] N")
            sec += 1
        if "modal" in S:
            md = S["modal"]
            L += ["", f"## {sec}. 고유진동 해석", "", "| 모드 | 진동수 [Hz] | 유효질량 X | Y | Z |", "|---|---|---|---|---|"]
            for i, fq in enumerate(md["frequencies_Hz"]):
                e = md["effective_mass_fraction"][i]
                L.append(f"| {i + 1} | {fq:.5g} | {e[0] * 100:.1f}% | {e[1] * 100:.1f}% | {e[2] * 100:.1f}% |")
            cm_ = md["cumulative_mass_fraction"]
            L.append(f"| 누적 | | {cm_[0] * 100:.1f}% | {cm_[1] * 100:.1f}% | {cm_[2] * 100:.1f}% |")
            sec += 1
        if "transient" in S:
            tr = S["transient"]
            L += ["", f"## {sec}. 과도응답 해석", "",
                  f"- 방법: {tr['method']} (Newmark 평균가속도), dt = {tr['dt']:.4g} s, {tr['n_steps']} 스텝, "
                  f"종료시간 {tr['end_time']:.4g} s",
                  f"- 최대 변위: **{tr['max_displacement']:.5g} {u}** @ t = {tr['max_disp_time'] * 1e3:.4g} ms "
                  f"(위치 {_fmt(tr['max_disp_location'])})",
                  f"- 최대 von Mises 응력: **{tr['max_von_mises_MPa']:.5g} MPa** @ t = {tr['max_vm_time'] * 1e3:.4g} ms "
                  f"(위치 {_fmt(tr['max_vm_location'])})"]
            L += _sf_lines(tr.get("safety_factor"))
            if "dynamic_amplification_disp" in tr:
                L.append(f"- 동적증폭계수 (과도/정적): 변위 {tr['dynamic_amplification_disp']:.3f}, "
                         f"응력 {tr['dynamic_amplification_vm']:.3f}")
            for k, v in tr["reactions_peak_N"].items():
                L.append(f"- 반력 최대 |F| '{k}': [{v[0]:.4g}, {v[1]:.4g}, {v[2]:.4g}] N")
            for k, v in tr["probes"].items():
                L.append(f"- 측정점 '{k}': 최대 변위 {v['max_disp']:.5g} {u} @ {v['time'] * 1e3:.4g} ms, "
                         f"최대 가속도 |a| [{', '.join(f'{x:.4g}' for x in v['max_abs_acc_xyz_m_s2'])}] m/s²")
            sec += 1
        if "harmonic" in S:
            hm = S["harmonic"]
            L += ["", f"## {sec}. 조화(주파수)응답 해석", "",
                  f"- 방법: {hm['method']}, {hm['freq_range_Hz'][0]:.4g} ~ {hm['freq_range_Hz'][1]:.4g} Hz ({hm['n_points']} 점)",
                  f"- 최대 응답 주파수: **{hm['peak_freq_Hz']:.5g} Hz**, 변위 진폭 {hm['peak_disp_amplitude']:.5g} {u}"]
            for k, v in hm["outputs"].items():
                L.append(f"- {k}: von Mises 진폭 최대 {v['max_von_mises_amplitude_MPa']:.5g} MPa (위치 {_fmt(v['location'])})")
            sec += 1
        L += ["", f"## {sec}. 그림", ""]
        for cap, fn in self.images:
            L += [f"### {cap}", "", f"![{cap}]({fn})", ""]
        L += ["## 출력 파일", "",
              "- `summary.json`: 주요 결과 수치", "- `time_history.csv`, `frequency_response.csv`, `modes.csv`: 이력/스펙트럼 데이터",
              "- `vtk/`: ParaView 결과 (`transient.pvd` 를 열면 시간 애니메이션, `modes.vtu` 모드형상, "
              "`transient_envelope.vtu` 최대값 분포)", "- `log.txt`: 해석 로그", ""]
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(L))


def _scaled(ld, k):
    from .loads import Load

    out = Load(ld.name, ld.kind, ld.vector * k, ld.time, ld.info)
    out.phase_deg = ld.phase_deg
    return out


def _sf_lines(sf):
    out = []
    for k, v in (sf or {}).items():
        flag = " ⚠ 항복 초과 (선형해석 범위를 벗어남)" if v["safety_factor"] < 1 else ""
        out.append(f"- 안전계수 ({k}, 항복강도 {v['yield_MPa']:.4g} MPa): **{v['safety_factor']:.3g}**{flag}")
    return out


def _fmt(p):
    return "(" + ", ".join(f"{x:.4g}" for x in p) + ")"


def _safe(s):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in s)


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    return o
