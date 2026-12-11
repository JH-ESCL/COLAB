"""Equations of motion and analyses for a constrained rigid multibody system.

  M nudot + C^T lambda = Q(q, nu, t)       (Newton-Euler, global frame, about CM)
  Phi(q, t) = 0                             (joints + motions)

nu = [v_1, w_1, v_2, w_2, ...]. Accelerations come from the index-1 form
  (C M^-1 C^T) lambda = C M^-1 Q + psi + Baumgarte terms
and the state is projected back onto the position/velocity constraint
manifolds after every output step (removes drift).
"""
from __future__ import annotations

import numpy as np
from scipy.integrate import solve_ivp

from .rigid import State, cross, pack, quat_from_rotvec, quat_mul


class ConstraintSet:
    def __init__(self, items):
        self.items = list(items)         # Joint / Motion objects
        self.slices = []
        k = 0
        for it in self.items:
            self.slices.append(slice(k, k + it.n_eq))
            k += it.n_eq
        self.m = k


class MBSystem:
    def __init__(self, parts, joints, motions, elements, gravity, units, name="model"):
        self.ground = [p for p in parts if p.is_ground][0]
        self.parts = [p for p in parts if not p.is_ground]
        self.all_parts = parts
        self.nb = len(self.parts)
        self.n = 6 * self.nb
        self.joints, self.motions, self.elements = joints, motions, elements
        self.g = np.asarray(gravity, float)      # m/s^2
        self.units = units
        self.cons = ConstraintSet(joints + motions)
        self.active = np.ones(self.cons.m, bool)     # redundant rows are switched off by verify()
        self.extra = []                               # temporary (assembly) constraints
        self.alpha = self.beta = 0.0                  # Baumgarte
        self.name = name

    # ------------------------------------------------------------------
    def initial_state(self):
        r = np.array([p.cm0 for p in self.parts]).reshape(-1, 3)
        q = np.tile([1.0, 0, 0, 0], (self.nb, 1))
        v = np.array([p.v0 for p in self.parts]).reshape(-1, 3)
        w = np.array([p.w0 for p in self.parts]).reshape(-1, 3)
        return pack(r, q, v, w)

    def state(self, y):
        return State(self.all_parts, y)

    def nu(self, y):
        nb = self.nb
        v = y[7 * nb:10 * nb].reshape(nb, 3)
        w = y[10 * nb:13 * nb].reshape(nb, 3)
        return np.hstack([v, w]).ravel()

    def set_nu(self, y, nu):
        nb = self.nb
        nu = nu.reshape(nb, 6)
        y = y.copy()
        y[7 * nb:10 * nb] = nu[:, :3].ravel()
        y[10 * nb:13 * nb] = nu[:, 3:].ravel()
        return y

    # ------------------------------------------------------------------
    def constraint_eqs(self, st, t, items=None, active=None):
        """phi, C (m x n), phit, psi, and the I/J rows of every equation (for reactions)."""
        items = self.cons.items + self.extra if items is None else items
        rows = []
        for it in items:
            for e in it.evaluate(st, t):
                rows.append((it, e))
        m = len(rows)
        phi, phit, psi = np.zeros(m), np.zeros(m), np.zeros(m)
        C = np.zeros((m, self.n))
        RI = np.zeros((m, 6))
        for k, (it, (ph, ri, rj, pt, ps)) in enumerate(rows):
            joint = it if not hasattr(it, "joint") else it.joint
            pi, pj = joint.mi.part, joint.mj.part
            phi[k], phit[k], psi[k] = ph, pt, ps
            RI[k] = ri
            if not pi.is_ground:
                C[k, 6 * pi.index:6 * pi.index + 6] += ri
            if not pj.is_ground:
                C[k, 6 * pj.index:6 * pj.index + 6] += rj
        if active is not None:
            phi, C, phit, psi, RI = phi[active], C[active], phit[active], psi[active], RI[active]
        return phi, C, phit, psi, RI

    def _active_all(self):
        return np.concatenate([self.active, np.ones(sum(e.n_eq for e in self.extra), bool)])

    def mass(self, st):
        """Block-diagonal M and M^-1 as (nb, 6, 6) arrays."""
        Mb = np.zeros((self.nb, 6, 6))
        Mi = np.zeros((self.nb, 6, 6))
        for p in self.parts:
            i = p.index
            A = st.A[i]
            J = A @ p.J0 @ A.T
            Mb[i, :3, :3] = p.mass * np.eye(3)
            Mb[i, 3:, 3:] = J
            Mi[i, :3, :3] = np.eye(3) / p.mass
            Mi[i, 3:, 3:] = A @ np.linalg.inv(p.J0) @ A.T
        return Mb, Mi

    def generalized_forces(self, st, t, Mb):
        Q = np.zeros(self.n)
        for p in self.parts:
            i = p.index
            Q[6 * i:6 * i + 3] += p.mass * self.g
            w = st.w[i]
            Q[6 * i + 3:6 * i + 6] -= cross(w, Mb[i, 3:, 3:] @ w)     # gyroscopic
        for e in self.elements:
            e.apply(st, t, Q)
        return Q

    @staticmethod
    def _bd(B, x):
        return np.einsum("bij,bj->bi", B, x.reshape(B.shape[0], 6)).ravel()

    def accelerations(self, y, t):
        st = self.state(y)
        nu = self.nu(y)
        Mb, Mi = self.mass(st)
        Q = self.generalized_forces(st, t, Mb)
        phi, C, phit, psi, RI = self.constraint_eqs(st, t, active=self._active_all())
        if C.shape[0]:
            rhs_c = -psi - 2 * self.alpha * (C @ nu + phit) - self.beta ** 2 * phi
            MiCt = np.column_stack([self._bd(Mi, c) for c in C]) if C.shape[0] else np.zeros((self.n, 0))
            S = C @ MiCt
            b = C @ self._bd(Mi, Q) - rhs_c
            try:
                lam = np.linalg.solve(S, b)
            except np.linalg.LinAlgError:
                lam = np.linalg.lstsq(S, b, rcond=None)[0]
            nud = self._bd(Mi, Q - C.T @ lam)
        else:
            lam = np.zeros(0)
            nud = self._bd(Mi, Q)
        return nud, lam, st, Q, RI

    def rhs(self, t, y):
        nb = self.nb
        nud, *_ = self.accelerations(y, t)
        q = y[3 * nb:7 * nb].reshape(nb, 4)
        w = y[10 * nb:13 * nb].reshape(nb, 3)
        qd = np.array([0.5 * quat_mul(np.r_[0.0, w[i]], q[i]) for i in range(nb)]).reshape(-1)
        nud = nud.reshape(nb, 6)
        return np.concatenate([y[7 * nb:10 * nb], qd, nud[:, :3].ravel(), nud[:, 3:].ravel()])

    # ------------------------------------------------------------------
    def apply_dx(self, y, dx):
        """Move positions by a tangent increment dx = [dr, dtheta] per part."""
        nb = self.nb
        y = y.copy()
        dx = dx.reshape(nb, 6)
        r = y[:3 * nb].reshape(nb, 3) + dx[:, :3]
        q = y[3 * nb:7 * nb].reshape(nb, 4)
        q = np.array([quat_mul(quat_from_rotvec(dx[i, 3:]), q[i]) for i in range(nb)])
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        y[:3 * nb] = r.ravel()
        y[3 * nb:7 * nb] = q.ravel()
        return y

    def project_positions(self, y, t, tol=1e-11, maxit=30):
        st = self.state(y)
        _, Mi = self.mass(st)
        for it in range(maxit):
            st = self.state(y)
            phi, C, *_ = self.constraint_eqs(st, t, active=self._active_all())
            if not len(phi) or np.max(np.abs(phi)) < tol:
                return y, it
            MiCt = np.column_stack([self._bd(Mi, c) for c in C])
            S = C @ MiCt
            dx = -MiCt @ np.linalg.lstsq(S, phi, rcond=None)[0]
            y = self.apply_dx(y, dx)
        st = self.state(y)
        phi = self.constraint_eqs(st, t, active=self._active_all())[0]
        if np.max(np.abs(phi)) > 1e-6:
            raise RuntimeError(f"구속조건을 만족하는 위치를 찾지 못했습니다 (조립 실패, 잔차 {np.max(np.abs(phi)):.3g}). "
                               "조인트 위치·축과 모션 초기값을 확인하세요.")
        return y, maxit

    def project_velocities(self, y, t, extra_rows=None):
        """Mass-weighted projection of nu onto C nu + phit = 0 (plus optional extra velocity rows)."""
        st = self.state(y)
        _, Mi = self.mass(st)
        phi, C, phit, *_ = self.constraint_eqs(st, t, active=self._active_all())
        if extra_rows:
            C = np.vstack([C] + [r[0][None, :] for r in extra_rows]) if len(C) else np.array([r[0] for r in extra_rows])
            phit = np.concatenate([phit, [-r[1] for r in extra_rows]])
        if not len(C):
            return y
        nu = self.nu(y)
        MiCt = np.column_stack([self._bd(Mi, c) for c in C])
        S = C @ MiCt
        nu = nu - MiCt @ np.linalg.lstsq(S, C @ nu + phit, rcond=None)[0]
        return self.set_nu(y, nu)

    # ------------------------------------------------------------------
    def verify(self, y, t=0.0):
        """DOF count and redundant-constraint detection (like Adams 'Model verify')."""
        st = self.state(y)
        phi, C, *_ = self.constraint_eqs(st, t)
        m = C.shape[0]
        gruebler = self.n - m
        if m == 0:
            return {"parts": self.nb, "equations": 0, "rank": 0, "dof": self.n, "gruebler": self.n, "redundant": []}
        # greedy independent row selection (motions are kept preferentially: they come last, so
        # process them first)
        order = list(range(self.cons.slices[len(self.joints)].start if self.motions else m, m)) + \
            list(range(0, self.cons.slices[len(self.joints)].start if self.motions else m))
        scale = np.maximum(np.linalg.norm(C, axis=1), 1e-30)
        keep = []
        basis = np.zeros((0, self.n))
        for r in order:
            v = C[r] / scale[r]
            if basis.shape[0]:
                v = v - basis.T @ (basis @ v)
            nv = np.linalg.norm(v)
            if nv > 1e-8:
                basis = np.vstack([basis, v / nv])
                keep.append(r)
        active = np.zeros(m, bool)
        active[keep] = True
        self.active = active
        redundant = []
        for it, sl in zip(self.cons.items, self.cons.slices):
            bad = [k - sl.start for k in range(sl.start, sl.stop) if not active[k]]
            if bad:
                redundant.append({"name": it.name, "equations": bad})
        motion_rows = range(self.cons.slices[len(self.joints)].start, m) if self.motions else []
        if any(not active[k] for k in motion_rows):
            raise ValueError("모션이 다른 구속과 중복(충돌)됩니다. 모션이 걸린 방향이 이미 구속되어 있는지 확인하세요.")
        return {"parts": self.nb, "equations": m, "rank": int(active.sum()), "dof": int(self.n - active.sum()),
                "gruebler": int(gruebler), "redundant": redundant}

    # ------------------------------------------------------------------
    def reactions(self, lam, RI, st):
        """Per joint/motion: force [N] and torque [N m] on the I part at the I marker (global)."""
        out = {}
        act = self.active
        # map active rows back to items
        k = 0
        for it, sl in zip(self.cons.items, self.cons.slices):
            n_act = int(act[sl].sum())
            rows = slice(k, k + n_act)
            k += n_act
            g = -(RI[rows].T @ lam[rows]) if n_act else np.zeros(6)
            joint = it if not hasattr(it, "joint") else it.joint
            _, s, _, _, _ = st.marker(joint.mi)
            F = g[:3]
            T = g[3:] - cross(s, F)
            out[it.name] = (F, T)
        return out

    def energies(self, st, t):
        ke = pe = 0.0
        for p in self.parts:
            i = p.index
            A = st.A[i]
            ke += 0.5 * p.mass * st.v[i] @ st.v[i] + 0.5 * st.w[i] @ (A @ p.J0 @ A.T) @ st.w[i]
            pe -= p.mass * self.g @ st.r[i]
        se = sum(e.energy(st, t) for e in self.elements)
        return ke, pe, se

    # ------------------------------------------------------------------
    def static_equilibrium(self, y, t=0.0, tol=1e-7, maxit=60, log=print):
        """Newton iteration on [Q(q) - C^T lam = 0, Phi = 0] with velocities zero."""
        y = self.set_nu(y, np.zeros(self.n))
        y, _ = self.project_positions(y, t)
        st = self.state(y)
        Mb, Mi = self.mass(st)
        size = getattr(self, "size", 0.1)
        lam = None

        def residual(yy, lam):
            st = self.state(yy)
            Mb_, _ = self.mass(st)
            Q = self.generalized_forces(st, t, Mb_)
            phi, C, *_ = self.constraint_eqs(st, t, active=self._active_all())
            if lam is None:
                lam = np.linalg.lstsq(C.T, Q, rcond=None)[0] if len(phi) else np.zeros(0)
            return np.concatenate([Q - C.T @ lam, phi]), C, lam, Q

        R, C, lam, Q = residual(y, lam)
        fscale = max(1.0, np.max(np.abs(Q)))
        for it in range(maxit):
            res_f = np.max(np.abs(R[:self.n])) / fscale
            res_c = np.max(np.abs(R[self.n:])) if len(R) > self.n else 0.0
            if res_f < tol and res_c < 1e-9:
                return y, {"iterations": it, "converged": True, "residual": res_f}
            m = len(lam)
            Jm = np.zeros((self.n + m, self.n + m))
            h = 1e-7 * size
            for k in range(self.n):
                dx = np.zeros(self.n)
                dx[k] = h if k % 6 < 3 else 1e-7
                Rk, *_ = residual(self.apply_dx(y, dx), lam)
                Jm[:, k] = (Rk - R) / dx[k]
            Jm[:self.n, self.n:] = -C.T
            delta = np.linalg.lstsq(Jm, -R, rcond=None)[0]
            dx = delta[:self.n].reshape(self.nb, 6)
            # limit step
            lim_t, lim_r = 0.1 * size, 0.2
            fac = min(1.0, lim_t / max(np.max(np.abs(dx[:, :3])), 1e-30), lim_r / max(np.max(np.abs(dx[:, 3:])), 1e-30))
            y = self.apply_dx(y, fac * dx.ravel())
            lam = lam + fac * delta[self.n:]
            y, _ = self.project_positions(y, t)
            R, C, _, Q = residual(y, lam)
        log(f"경고: 정적평형 해석이 {maxit}회 안에 수렴하지 않았습니다 (힘 잔차 {res_f:.3g}).")
        return y, {"iterations": maxit, "converged": False, "residual": res_f}

    def simulate(self, y0, t_end, n_out, recorder, method="LSODA", rtol=1e-7, atol=1e-9, max_step=None,
                 progress=None, project_every=None):
        """Integrate with output every t_end/n_out; the state is projected onto the constraint
        manifold every `project_every` output steps (integrator restarts there)."""
        t = np.linspace(0.0, t_end, n_out + 1)
        every = int(project_every) if project_every else max(1, n_out // 40)
        seg = every * (t[1] - t[0])
        self.alpha = self.beta = 4.0 / seg
        y = y0
        recorder(0, t[0], y)
        stats = {"nfev": 0, "segments": 0}
        k = 0
        while k < n_out:
            k1 = min(k + every, n_out)
            sol = solve_ivp(self.rhs, (t[k], t[k1]), y, method=method, rtol=rtol, atol=atol,
                            t_eval=t[k + 1:k1 + 1], max_step=max_step if max_step else np.inf)
            if not sol.success:
                raise RuntimeError(f"적분 실패 (t = {t[k]:.6g} s): {sol.message}")
            stats["nfev"] += sol.nfev
            stats["segments"] += 1
            for j in range(k + 1, k1):
                recorder(j, t[j], sol.y[:, j - k - 1])
            y = sol.y[:, -1]
            y, _ = self.project_positions(y, t[k1])
            y = self.project_velocities(y, t[k1])
            recorder(k1, t[k1], y)
            if progress:
                progress(k1, n_out)
            k = k1
        return t, stats
