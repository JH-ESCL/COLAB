"""Joints, joint primitives and motions as scalar constraint equations.

Every scalar equation Phi(q, t) = 0 provides
  phi            value
  ri, rj         Jacobian rows (6) for the I and J parts w.r.t. [v, w]
  phit           explicit time derivative  (velocity eq.: C nu + phit = 0)
  psi            quadratic-velocity + time terms (acceleration eq.: C nudot + psi = 0)

with I marker on part i, J marker on part j, d = P_i - P_j.
"""
from __future__ import annotations

import numpy as np

from .expr import Expression
from .rigid import cross

X, Y, Z = 0, 1, 2


def _point(k, Pi, si, Pj, sj, wi, wj):
    e = np.eye(3)[k]
    phi = (Pi - Pj)[k]
    ri = np.concatenate([e, cross(si, e)])
    rj = np.concatenate([-e, -cross(sj, e)])
    psi = (cross(wi, cross(wi, si)) - cross(wj, cross(wj, sj)))[k]
    return phi, ri, rj, 0.0, psi


def _dot1(a, b, wi, wj, c=0.0):
    """a (on i) . b (on j) = c."""
    phi = a @ b - c
    ri = np.concatenate([np.zeros(3), cross(a, b)])
    rj = np.concatenate([np.zeros(3), cross(b, a)])
    psi = (cross(wi, cross(wi, a)) @ b + a @ cross(wj, cross(wj, b))
           + 2 * cross(wi, a) @ cross(wj, b))
    return phi, ri, rj, 0.0, psi


def _dot2(b, Pi, si, vPi, Pj, sj, vPj, wi, wj, f=(0.0, 0.0, 0.0)):
    """b (on j) . (P_i - P_j) = f(t)."""
    d = Pi - Pj
    dd = vPi - vPj
    phi = b @ d - f[0]
    ri = np.concatenate([b, cross(si, b)])
    rj = np.concatenate([-b, cross(b, d) - cross(sj, b)])
    psi = (cross(wj, cross(wj, b)) @ d + 2 * cross(wj, b) @ dd
           + b @ (cross(wi, cross(wi, si)) - cross(wj, cross(wj, sj))) - f[2])
    return phi, ri, rj, -f[1], psi


def joint_angle(xi, xj, yj):
    """Rotation of I about the J z-axis, (-pi, pi]."""
    return np.arctan2(xi @ yj, xi @ xj)


def _angle(xi, xj, yj, zj, wi, wj, f=(0.0, 0.0, 0.0)):
    th = joint_angle(xi, xj, yj)
    phi = (th - f[0] + np.pi) % (2 * np.pi) - np.pi
    ri = np.concatenate([np.zeros(3), zj])
    rj = np.concatenate([np.zeros(3), -zj])
    psi = (wi - wj) @ cross(wj, zj) - f[2]
    return phi, ri, rj, -f[1], psi


# equations per joint type: ('p', k) point, ('d1', a_axis_i, b_axis_j), ('d2', b_axis_j)
JOINT_EQS = {
    "fixed": [("p", X), ("p", Y), ("p", Z), ("d1", Z, X), ("d1", Z, Y), ("d1", X, Y)],
    "revolute": [("p", X), ("p", Y), ("p", Z), ("d1", Z, X), ("d1", Z, Y)],
    "spherical": [("p", X), ("p", Y), ("p", Z)],
    "cylindrical": [("d1", Z, X), ("d1", Z, Y), ("d2", X), ("d2", Y)],
    "translational": [("d1", Z, X), ("d1", Z, Y), ("d2", X), ("d2", Y), ("d1", X, Y)],
    "planar": [("d1", Z, X), ("d1", Z, Y), ("d2", Z)],
    "universal": [("p", X), ("p", Y), ("p", Z), ("d1", Z, Z)],
    # joint primitives
    "inline": [("d2", X), ("d2", Y)],
    "inplane": [("d2", Z)],
    "orientation": [("d1", Z, X), ("d1", Z, Y), ("d1", X, Y)],
    "parallel_axes": [("d1", Z, X), ("d1", Z, Y)],
    "perpendicular": [("d1", Z, Z)],
}
# which relative motion a joint leaves free (for motions / ICs / outputs)
FREE_ROTATION = {"revolute", "cylindrical"}
FREE_TRANSLATION = {"translational", "cylindrical"}


class Joint:
    def __init__(self, name, kind, mi, mj):
        if kind not in JOINT_EQS:
            raise ValueError(f"조인트 '{name}': 알 수 없는 type '{kind}' ({', '.join(JOINT_EQS)})")
        self.name, self.kind, self.mi, self.mj = name, kind, mi, mj
        self.eqs = JOINT_EQS[kind]

    @property
    def n_eq(self):
        return len(self.eqs)

    def evaluate(self, st, t):
        Pi, si, Ai, vPi, wi = st.marker(self.mi)
        Pj, sj, Aj, vPj, wj = st.marker(self.mj)
        out = []
        for e in self.eqs:
            if e[0] == "p":
                out.append(_point(e[1], Pi, si, Pj, sj, wi, wj))
            elif e[0] == "d1":
                out.append(_dot1(Ai[:, e[1]], Aj[:, e[2]], wi, wj))
            else:
                out.append(_dot2(Aj[:, e[1]], Pi, si, vPi, Pj, sj, vPj, wi, wj))
        return out

    # relative coordinates along the free directions (outputs)
    def rel_rotation(self, st):
        _, _, Ai, _, wi = st.marker(self.mi)
        _, _, Aj, _, wj = st.marker(self.mj)
        return joint_angle(Ai[:, X], Aj[:, X], Aj[:, Y]), (wi - wj) @ Aj[:, Z]

    def rel_translation(self, st):
        Pi, _, _, vPi, _ = st.marker(self.mi)
        Pj, _, Aj, vPj, wj = st.marker(self.mj)
        d = Pi - Pj
        return Aj[:, Z] @ d, Aj[:, Z] @ (vPi - vPj) + cross(wj, Aj[:, Z]) @ d


class Motion:
    """Prescribed relative displacement along a joint's free direction: f(time).

    dof 'rotation' (revolute/cylindrical): angle [rad in expression] of I about J z.
    dof 'translation' (translational/cylindrical): displacement [model length] of I along J z.
    """

    def __init__(self, name, joint, dof, expr, units):
        self.name, self.joint, self.dof = name, joint, dof
        if dof == "rotation" and joint.kind not in FREE_ROTATION:
            raise ValueError(f"모션 '{name}': rotation 은 revolute/cylindrical 조인트에만 가능합니다.")
        if dof == "translation" and joint.kind not in FREE_TRANSLATION:
            raise ValueError(f"모션 '{name}': translation 은 translational/cylindrical 조인트에만 가능합니다.")
        self.expr = Expression(expr)
        self.scale = 1.0 if dof == "rotation" else units.L   # expression units -> SI
        self.n_eq = 1

    def f(self, t):
        f, f1, f2 = self.expr.jet(t)
        return f * self.scale, f1 * self.scale, f2 * self.scale

    def evaluate(self, st, t):
        Pi, si, Ai, vPi, wi = st.marker(self.joint.mi)
        Pj, sj, Aj, vPj, wj = st.marker(self.joint.mj)
        if self.dof == "rotation":
            return [_angle(Ai[:, X], Aj[:, X], Aj[:, Y], Aj[:, Z], wi, wj, self.f(t))]
        return [_dot2(Aj[:, Z], Pi, si, vPi, Pj, sj, vPj, wi, wj, self.f(t))]


class FixedValue(Motion):
    """Temporary constraint used during assembly for joint initial displacements."""

    def __init__(self, joint, dof, value_si):
        self.name, self.joint, self.dof, self.n_eq = f"ic_{joint.name}", joint, dof, 1
        self.value = value_si

    def f(self, t):
        return self.value, 0.0, 0.0
