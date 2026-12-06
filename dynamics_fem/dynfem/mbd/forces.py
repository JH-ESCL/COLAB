"""Force elements: spring-damper, torsion spring, bushing, single-component force,
vector force/torque and sphere contacts (Adams IMPACT-style with Coulomb friction).

Each element implements
  apply(st, t, Q)   add generalized forces (per part [F(3), torque about CM(3)], SI)
  measure(st, t)    dict of output quantities in model units
Stiffness/damping parameters are in model units (e.g. N/mm, N*s/mm, N*mm/deg).
"""
from __future__ import annotations

import numpy as np

from .constraints import joint_angle
from .expr import Expression, step
from .rigid import cross, rotvec_from_mat


def add_force(Q, part, f, s):
    """Force f [N] at arm s [m] (from the part's CM)."""
    if part.is_ground:
        return
    k = 6 * part.index
    Q[k:k + 3] += f
    Q[k + 3:k + 6] += cross(s, f)


def add_torque(Q, part, tau):
    if part.is_ground:
        return
    k = 6 * part.index
    Q[k + 3:k + 6] += tau


class Element:
    kind = ""
    potential = 0.0

    def energy(self, st, t):
        return 0.0


class Spring(Element):
    """Translational spring-damper between two points: F = -k (L - L0) - c dL/dt + preload (+ pushes apart)."""
    kind = "spring"

    def __init__(self, name, mi, mj, k, c, free_length, preload, units):
        self.name, self.mi, self.mj, self.u = name, mi, mj, units
        self.k, self.c, self.L0, self.F0 = k, c, free_length, preload

    def _geom(self, st):
        Pi, si, _, vi, _ = st.marker(self.mi)
        Pj, sj, _, vj, _ = st.marker(self.mj)
        d = Pi - Pj
        L = np.linalg.norm(d)
        u = d / L if L > 0 else np.zeros(3)
        return si, sj, u, L / self.u.L, ((vi - vj) @ u) / self.u.L

    def force(self, st):
        si, sj, u, L, Ld = self._geom(st)
        return -self.k * (L - self.L0) - self.c * Ld + self.F0, si, sj, u, L, Ld

    def apply(self, st, t, Q):
        F, si, sj, u, _, _ = self.force(st)
        add_force(Q, self.mi.part, F * u, si)
        add_force(Q, self.mj.part, -F * u, sj)

    def measure(self, st, t):
        F, _, _, _, L, Ld = self.force(st)
        return {"force_N": F, "length": L, "velocity": Ld}

    def energy(self, st, t):
        _, _, _, L, _ = self._geom(st)
        return 0.5 * self.k * (L - self.L0) ** 2 * self.u.L   # N/len * len^2 -> N*len -> J


class TorsionSpring(Element):
    """Rotational spring-damper about the J z-axis: T = -kt (th - th0) - ct dth/dt + preload."""
    kind = "torsion_spring"

    def __init__(self, name, mi, mj, kt, ct, preload, theta0, units):
        self.name, self.mi, self.mj, self.u = name, mi, mj, units
        self.kt, self.ct, self.T0, self.th0 = kt, ct, preload, theta0

    def _geom(self, st):
        _, _, Ai, _, wi = st.marker(self.mi)
        _, _, Aj, _, wj = st.marker(self.mj)
        z = Aj[:, 2]
        th = joint_angle(Ai[:, 0], Aj[:, 0], Aj[:, 1]) / self.u.A
        thd = ((wi - wj) @ z) / self.u.A
        return z, th, thd

    def apply(self, st, t, Q):
        z, th, thd = self._geom(st)
        T = (-self.kt * (th - self.th0) - self.ct * thd + self.T0) * self.u.L   # N*len -> N*m
        add_torque(Q, self.mi.part, T * z)
        add_torque(Q, self.mj.part, -T * z)

    def measure(self, st, t):
        z, th, thd = self._geom(st)
        return {"torque": -self.kt * (th - self.th0) - self.ct * thd + self.T0, "angle": th, "angular_velocity": thd}

    def energy(self, st, t):
        _, th, _ = self._geom(st)
        return 0.5 * self.kt * (th - self.th0) ** 2 * self.u.L * self.u.A   # kt_SI = kt*L/A


class Bushing(Element):
    """Linear 6-component bushing between I and J markers, in the J frame."""
    kind = "bushing"

    def __init__(self, name, mi, mj, K, C, KT, CT, units):
        self.name, self.mi, self.mj, self.u = name, mi, mj, units
        self.K, self.C, self.KT, self.CT = (np.asarray(x, float) for x in (K, C, KT, CT))

    def _ft(self, st):
        Pi, si, Ai, vi, wi = st.marker(self.mi)
        Pj, sj, Aj, vj, wj = st.marker(self.mj)
        d = Pi - Pj
        dl = Aj.T @ d / self.u.L
        dd = Aj.T @ (vi - vj - cross(wj, d)) / self.u.L
        th = rotvec_from_mat(Aj.T @ Ai) / self.u.A
        om = Aj.T @ (wi - wj) / self.u.A
        Fl = -self.K * dl - self.C * dd
        Tl = -self.KT * th - self.CT * om
        return Aj @ Fl, Aj @ Tl * self.u.L, Pi, si, dl, th, Fl, Tl

    def apply(self, st, t, Q):
        F, T, Pi, si, *_ = self._ft(st)
        add_force(Q, self.mi.part, F, si)
        add_torque(Q, self.mi.part, T)
        rj = st.pose(self.mj.part)[0]
        add_force(Q, self.mj.part, -F, Pi - rj)       # reaction through the same point
        add_torque(Q, self.mj.part, -T)

    def measure(self, st, t):
        *_, dl, th, Fl, Tl = self._ft(st)
        out = {}
        for k, a in enumerate("xyz"):
            out[f"F{a}_N"], out[f"T{a}"] = Fl[k], Tl[k]
            out[f"d{a}"], out[f"r{a}"] = dl[k], th[k]
        return out

    def energy(self, st, t):
        *_, dl, th, _, _ = self._ft(st)
        return 0.5 * (self.K @ dl ** 2 + self.KT @ th ** 2 * self.u.A) * self.u.L


class SForce(Element):
    """Single-component action-reaction force along the line I-J; f(time, dm, vr), + repulsive [N]."""
    kind = "sforce"

    def __init__(self, name, mi, mj, expr, units):
        self.name, self.mi, self.mj, self.u = name, mi, mj, units
        self.expr = Expression(expr, ("time", "dm", "vr"))

    def _f(self, st, t):
        Pi, si, _, vi, _ = st.marker(self.mi)
        Pj, sj, _, vj, _ = st.marker(self.mj)
        d = Pi - Pj
        L = np.linalg.norm(d)
        u = d / L if L > 0 else np.zeros(3)
        dm, vr = L / self.u.L, ((vi - vj) @ u) / self.u.L
        return self.expr.value(time=t, dm=dm, vr=vr), u, si, sj, dm

    def apply(self, st, t, Q):
        F, u, si, sj, _ = self._f(st, t)
        add_force(Q, self.mi.part, F * u, si)
        add_force(Q, self.mj.part, -F * u, sj)

    def measure(self, st, t):
        F, _, _, _, dm = self._f(st, t)
        return {"force_N": F, "length": dm}


class VectorLoad(Element):
    """Action-only force [N] at a marker or torque [N*len] on a part; components are f(time).
    frame 'ground' (fixed directions) or 'part' (rotate with the part)."""

    def __init__(self, name, kind, marker, components, frame, units):
        self.name, self.kind, self.m, self.u = name, kind, marker, units
        self.exprs = [Expression(c) for c in components]
        if frame not in ("ground", "part"):
            raise ValueError(f"하중 '{name}': frame 은 ground 또는 part 입니다.")
        self.frame = frame

    def _vec(self, st, t):
        val = np.array([e.value(time=t) for e in self.exprs])
        _, s, Am, _, _ = st.marker(self.m)
        return (Am @ val if self.frame == "part" else val), s

    def apply(self, st, t, Q):
        val, s = self._vec(st, t)
        if self.kind == "force":
            add_force(Q, self.m.part, val, s)
        else:
            add_torque(Q, self.m.part, val * self.u.L)

    def measure(self, st, t):
        val, _ = self._vec(st, t)
        unit = "N" if self.kind == "force" else "Nlen"
        return {f"{a}_{unit}": val[k] for k, a in enumerate("xyz")}


class Contact(Element):
    """Sphere-plane or sphere-sphere contact.

    Normal force (Adams IMPACT): Fn = k*pen^e + STEP(pen, 0, 0, dmax, c) * dpen/dt, clipped at 0.
    Friction: mu = STEP(|vt|, 0, 0, vs, mus) below vs, STEP(|vt|, vs, mus, vd, mud) above.
    """
    kind = "contact"

    def __init__(self, name, sphere, radius, other, other_kind, radius_j, k, e, c, dmax,
                 mus, mud, vs, vd, units):
        self.name, self.mi, self.ri = name, sphere, radius
        self.mj, self.kj, self.rj = other, other_kind, radius_j
        self.k, self.e, self.c, self.dmax = k, e, c, dmax
        self.mus, self.mud, self.vs, self.vd = mus, mud, vs, vd
        self.u = units

    def _eval(self, st):
        Ci, si, _, vCi, wi = st.marker(self.mi)
        Pj, sj, Aj, vPj, wj = st.marker(self.mj)
        if self.kj == "plane":
            n = Aj[:, 2]
            gap = (Ci - Pj) @ n - self.ri
        else:
            d = Ci - Pj
            dist = np.linalg.norm(d)
            n = d / dist if dist > 0 else np.array([0, 0, 1.0])
            gap = dist - self.ri - self.rj
        if gap >= 0:
            return None
        Qp = Ci - self.ri * n                          # contact point on the sphere surface
        ri_, _, vi_, _ = st.pose(self.mi.part)
        rj_, _, vj_, _ = st.pose(self.mj.part)
        vQi = vi_ + cross(wi, Qp - ri_)
        vQj = vj_ + cross(wj, Qp - rj_)
        vrel = vQi - vQj
        L = self.u.L
        pen = -gap / L
        pend = -(vrel @ n) / L
        Fn = self.k * pen ** self.e + step(pen, 0.0, 0.0, self.dmax, self.c) * pend
        Fn = max(Fn, 0.0)
        vt = vrel - (vrel @ n) * n
        vts = np.linalg.norm(vt) / L
        if vts < self.vs:
            mu = step(vts, 0.0, 0.0, self.vs, self.mus)
        else:
            mu = step(vts, self.vs, self.mus, self.vd, self.mud)
        ft = -mu * Fn * vt / (np.linalg.norm(vt) if vts > 0 else 1.0)
        return Fn * n + ft, Qp, ri_, rj_, Fn, mu * Fn, pen

    def apply(self, st, t, Q):
        r = self._eval(st)
        if r is None:
            return
        f, Qp, ri_, rj_, *_ = r
        add_force(Q, self.mi.part, f, Qp - ri_)
        add_force(Q, self.mj.part, -f, Qp - rj_)

    def measure(self, st, t):
        r = self._eval(st)
        if r is None:
            return {"normal_force_N": 0.0, "friction_force_N": 0.0, "penetration": 0.0}
        return {"normal_force_N": r[4], "friction_force_N": r[5], "penetration": r[6]}

    def energy(self, st, t):
        r = self._eval(st)
        if r is None:
            return 0.0
        pen = r[6]
        return self.k * pen ** (self.e + 1) / (self.e + 1) * self.u.L
