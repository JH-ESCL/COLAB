"""MBD analysis pipeline: input -> model verify -> assembly -> (static) -> dynamics -> results."""
from __future__ import annotations

import json
import os

import numpy as np

from ..run import Log, Progress, _jsonable
from .constraints import FREE_ROTATION, FREE_TRANSLATION
from .rigid import cross, euler_zyx
from . import post


def load_input(path):
    import yaml

    with open(path, encoding="utf-8") as f:
        cfg = json.load(f) if path.lower().endswith(".json") else yaml.safe_load(f)
    cfg["_base_dir"] = os.path.dirname(os.path.abspath(path))
    return cfg


def run_mbd(config, quiet=False, extra_elements=None):
    """extra_elements: 선택. callable(sysm) → 힘 요소 리스트 (apply/measure/energy 를 가진 객체).
    연동 해석처럼 상태에 따라 바뀌는 외부 하중(공력, 축약 구조 강성 등)을 모델에 더할 때 씁니다."""
    from .model import build_model

    cfg = load_input(config) if isinstance(config, str) else dict(config)
    base = cfg.get("_base_dir", ".")
    O = cfg.get("output") or {}
    od = O.get("dir", "results")
    od = od if os.path.isabs(od) else os.path.join(base, od)
    os.makedirs(od, exist_ok=True)
    log = Log(os.path.join(od, "log.txt"), quiet)
    sysm = build_model(cfg, log)
    if extra_elements is not None:
        sysm.elements.extend(extra_elements(sysm))
    U = sysm.units
    S = {"model": sysm.name, "units": {"length": U.length, "angle": U.angle, "force": "N", "mass": "kg", "time": "s"},
         "gravity": (sysm.g / U.L).tolist()}

    log(f"모델 '{sysm.name}': 부품 {sysm.nb}개, 조인트 {len(sysm.joints)}개, 모션 {len(sysm.motions)}개, "
        f"힘 요소 {len(sysm.elements)}개 (단위 {U.length}, kg, N, s, {U.angle})")
    S["parts"] = []
    for p in sysm.parts:
        ev = np.linalg.eigvalsh(p.J0)
        S["parts"].append({"name": p.name, "mass_kg": p.mass, "cm": (p.cm0 / U.L).tolist(),
                           "inertia_kg_len2": (p.J0 / U.L ** 2).tolist(),
                           "principal_inertia_kg_len2": (ev / U.L ** 2).tolist(), **p.info})
        log(f"  부품 '{p.name}': 질량 {p.mass:.6g} kg, 무게중심 {_v(p.cm0 / U.L)} {U.length}, "
            f"주관성모멘트 {_v(ev / U.L ** 2)} kg·{U.length}²" + (f"  ({p.info['source']})" if "source" in p.info else ""))

    # ---------------- verify ----------------
    y0 = sysm.initial_state()
    ver = sysm.verify(y0, 0.0)
    S["verify"] = ver
    log(f"모델 점검: 구속식 {ver['equations']}개, 독립 {ver['rank']}개, 자유도 {ver['dof']} "
        f"(Gruebler 계산 {ver['gruebler']})")
    for r in ver["redundant"]:
        log(f"  경고: '{r['name']}' 의 구속식 {r['equations']} 이(가) 중복(redundant)되어 제외됨 — 반력 분배가 유일하지 않을 수 있습니다.")
    if ver["dof"] == 0:
        log("  자유도 0: 모션에 의해 완전히 구동되는 기구학(kinematic) 시스템입니다.")

    # ---------------- assembly ----------------
    sysm.extra = list(sysm.ic_disp)
    y0, it = sysm.project_positions(y0, 0.0)
    moved = max(np.linalg.norm(y0[:3 * sysm.nb].reshape(-1, 3) - np.array([p.cm0 for p in sysm.parts]), axis=1)) / U.L \
        if sysm.nb else 0.0
    sysm.extra = []
    y0, _ = sysm.project_positions(y0, 0.0)
    extra_rows = []
    for jt, dof, val in sysm.ic_vel:
        st = sysm.state(y0)
        row = np.zeros(sysm.n)
        _, si, Ai, _, _ = st.marker(jt.mi)
        Pj, sj, Aj, _, _ = st.marker(jt.mj)
        z = Aj[:, 2]
        for part, sign, s in ((jt.mi.part, 1, si), (jt.mj.part, -1, sj)):
            if part.is_ground:
                continue
            k = 6 * part.index
            if dof == "rotation":
                row[k + 3:k + 6] += sign * z
            else:
                row[k:k + 3] += sign * z
                row[k + 3:k + 6] += sign * cross(s, z)
        extra_rows.append((row, val))
    y0 = sysm.project_velocities(y0, 0.0, extra_rows)
    log(f"초기 조립 완료 (반복 {it}회, 부품 최대 이동 {moved:.4g} {U.length})")
    S["assembly"] = {"iterations": it, "max_move": moved}

    # ---------------- static ----------------
    A = cfg.get("analysis") or {"dynamic": {"end_time": 1.0}}
    if A.get("static"):
        y0, info = sysm.static_equilibrium(y0, 0.0, log=log)
        S["static"] = info
        st = sysm.state(y0)
        nud, lam, st, Q, RI = sysm.accelerations(y0, 0.0)
        S["static"]["parts"] = {p.name: (st.r[p.index] / U.L).tolist() for p in sysm.parts}
        S["static"]["reactions"] = {k: {"F_N": F.tolist(), f"T_N{U.length}": (T / U.L).tolist()}
                                    for k, (F, T) in sysm.reactions(lam, RI, st).items()}
        S["static"]["elements"] = {e.name: e.measure(st, 0.0) for e in sysm.elements}
        log(f"정적평형: {'수렴' if info['converged'] else '미수렴'} ({info['iterations']}회)")
        for p in sysm.parts:
            log(f"  '{p.name}' 무게중심 {_v(st.r[p.index] / U.L)} {U.length} (초기 대비 이동 "
                f"{_v((st.r[p.index] - p.cm0) / U.L)})")
        for k, v in S["static"]["reactions"].items():
            log(f"  반력 '{k}': F {_v(v['F_N'])} N")

    rec = None
    if A.get("dynamic"):
        D = A["dynamic"] if isinstance(A["dynamic"], dict) else {}
        T = float(D.get("end_time", 1.0))
        n = int(D.get("steps", 500))
        method = str(D.get("integrator", "LSODA"))
        log(f"동역학 해석: 0 ~ {T:g} s, 출력 {n} 스텝, 적분기 {method}")
        rec = Recorder(sysm)
        t, stats = sysm.simulate(y0, T, n, rec, method=method, rtol=float(D.get("rtol", 1e-7)),
                                 atol=float(D.get("atol", 1e-9)),
                                 max_step=float(D["max_step"]) if "max_step" in D else None,
                                 progress=Progress(log))
        rec.finish()
        S["dynamic"] = {"end_time": T, "steps": n, "integrator": method, "rhs_evaluations": stats["nfev"],
                        "max_constraint_error": float(np.max(rec.data["system.constraint_error"])),
                        "channels": rec.extremes()}
        en = rec.data["energy.total_J"]
        S["dynamic"]["energy_change_J"] = float(en[-1] - en[0])
        log(f"  적분 완료: 함수 평가 {stats['nfev']}회, 최대 구속 오차 {S['dynamic']['max_constraint_error']:.3g} m")
        post.write_all(sysm, rec, od, O, S, log)

    with open(os.path.join(od, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(_jsonable(S), f, indent=2, ensure_ascii=False)
    post.report(sysm, S, rec, od)
    log(f"완료. 결과 폴더: {od}")
    log.save()
    return S, rec


def _v(a):
    return "(" + ", ".join(f"{x:.5g}" for x in np.asarray(a, float)) + ")"


class Recorder:
    """Evaluates all output channels at every output step (model units)."""

    def __init__(self, sysm):
        self.s = sysm
        self.data = {}
        self.t = []
        self.Y = []
        U = sysm.units
        self.lu, self.au = U.length, U.angle

    def _put(self, key, val):
        self.data.setdefault(key, []).append(float(val))

    def __call__(self, k, t, y):
        s, U = self.s, self.s.units
        L, A = U.L, U.A
        lu, au = self.lu, self.au
        nud, lam, st, Q, RI = s.accelerations(y, t)
        self.t.append(t)
        self.Y.append(y.copy())
        nud = nud.reshape(-1, 6)
        for p in s.parts:
            i = p.index
            for c, ax in enumerate("xyz"):
                self._put(f"{p.name}.{ax}_{lu}", st.r[i][c] / L)
            for c, ax in enumerate("xyz"):
                self._put(f"{p.name}.v{ax}_{lu}/s", st.v[i][c] / L)
            for c, ax in enumerate("xyz"):
                self._put(f"{p.name}.a{ax}_{lu}/s2", nud[i][c] / L)
            e = euler_zyx(st.A[i])
            for c, nm in enumerate(("yaw", "pitch", "roll")):
                self._put(f"{p.name}.{nm}_{au}", e[c] / A)
            for c, ax in enumerate("xyz"):
                self._put(f"{p.name}.w{ax}_{au}/s", st.w[i][c] / A)
            for c, ax in enumerate("xyz"):
                self._put(f"{p.name}.dw{ax}_{au}/s2", nud[i][3 + c] / A)
        react = s.reactions(lam, RI, st)
        for item in s.joints + s.motions:
            F, Tq = react[item.name]
            for c, ax in enumerate("xyz"):
                self._put(f"{item.name}.F{ax}_N", F[c])
            for c, ax in enumerate("xyz"):
                self._put(f"{item.name}.T{ax}_N{lu}", Tq[c] / L)
            self._put(f"{item.name}.F_mag_N", np.linalg.norm(F))
            self._put(f"{item.name}.T_mag_N{lu}", np.linalg.norm(Tq) / L)
            jt = getattr(item, "joint", item)
            if hasattr(item, "joint"):            # motion: driving effort and power
                _, _, Aj, _, _ = st.marker(jt.mj)
                z = Aj[:, 2]
                if item.dof == "rotation":
                    th, thd = jt.rel_rotation(st)
                    drive = Tq @ z
                    self._put(f"{item.name}.drive_torque_N{lu}", drive / L)
                    self._put(f"{item.name}.power_W", drive * thd)
                else:
                    d, dd = jt.rel_translation(st)
                    drive = F @ z
                    self._put(f"{item.name}.drive_force_N", drive)
                    self._put(f"{item.name}.power_W", drive * dd)
            else:
                if jt.kind in FREE_ROTATION:
                    th, thd = jt.rel_rotation(st)
                    self._put(f"{item.name}.angle_{au}", th / A)
                    self._put(f"{item.name}.ang_vel_{au}/s", thd / A)
                if jt.kind in FREE_TRANSLATION:
                    d, dd = jt.rel_translation(st)
                    self._put(f"{item.name}.disp_{lu}", d / L)
                    self._put(f"{item.name}.vel_{lu}/s", dd / L)
        for e in s.elements:
            for kk, v in e.measure(st, t).items():
                kk = kk.replace("Nlen", f"N{lu}") if kk.endswith("Nlen") else kk
                self._put(f"{e.name}.{kk}", v)
        for m in s.markers:
            P, sv, _, vP, w = st.marker(m)
            if m.part.is_ground:
                aP = np.zeros(3)
            else:
                i = m.part.index
                aP = nud[i][:3] + cross(nud[i][3:], sv) + cross(w, cross(w, sv))
            for c, ax in enumerate("xyz"):
                self._put(f"{m.name}.{ax}_{lu}", P[c] / L)
            for c, ax in enumerate("xyz"):
                self._put(f"{m.name}.v{ax}_{lu}/s", vP[c] / L)
            for c, ax in enumerate("xyz"):
                self._put(f"{m.name}.a{ax}_{lu}/s2", aP[c] / L)
        ke, pe, se = s.energies(st, t)
        self._put("energy.kinetic_J", ke)
        self._put("energy.gravity_J", pe)
        self._put("energy.elastic_J", se)
        self._put("energy.total_J", ke + pe + se)
        phi = s.constraint_eqs(st, t, active=s._active_all())[0]
        self._put("system.constraint_error", float(np.max(np.abs(phi))) if len(phi) else 0.0)

    def finish(self):
        self.t = np.array(self.t)
        self.Y = np.array(self.Y)
        self.data = {k: np.array(v) for k, v in self.data.items()}

    def extremes(self):
        out = {}
        for k, v in self.data.items():
            i, j = int(np.argmax(v)), int(np.argmin(v))
            out[k] = {"max": float(v[i]), "t_max": float(self.t[i]), "min": float(v[j]), "t_min": float(self.t[j])}
        return out
