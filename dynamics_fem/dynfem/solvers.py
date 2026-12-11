"""Static, modal, transient (Newmark-beta) and harmonic solvers."""
from __future__ import annotations

import os

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla


try:  # optional fast sparse Cholesky (SuiteSparse CHOLMOD via scikit-sparse)
    if os.environ.get("DYNFEM_SOLVER", "").lower() == "superlu":
        raise ImportError("SuperLU forced by DYNFEM_SOLVER")
    from sksparse import cholmod as _cholmod
    HAVE_CHOLMOD = True
except Exception:  # pragma: no cover - depends on the installation
    _cholmod = None
    HAVE_CHOLMOD = False


class SingularMatrixError(RuntimeError):
    pass


def factorize(A, spd=True):
    """Return solve(b) for a sparse matrix. SPD matrices use CHOLMOD when available, else SuperLU."""
    A = sp.csc_matrix(A)
    if spd and HAVE_CHOLMOD:
        try:
            if hasattr(_cholmod, "cho_factor"):          # scikit-sparse >= 0.5
                f = _cholmod.cho_factor(A)
                return f.solve
            return _cholmod.cholesky(A)                    # scikit-sparse 0.4
        except _cholmod.CholmodNotPositiveDefiniteError as e:
            raise SingularMatrixError(str(e)) from e
    try:
        return spla.splu(A).solve
    except RuntimeError as e:
        raise SingularMatrixError(str(e)) from e


def solver_name():
    return "CHOLMOD" if HAVE_CHOLMOD else "SuperLU"


def _reduce(A, free):
    return A[free][:, free].tocsc()


def _expand(x_free, free, n_dof):
    out = np.zeros((n_dof,) + x_free.shape[1:], dtype=x_free.dtype)
    out[free] = x_free
    return out


def static(K, F, free):
    Kf = _reduce(K, free)
    try:
        solve = factorize(Kf)
    except SingularMatrixError as e:
        raise ValueError("정적해석 실패: 강성행렬이 특이합니다. 강체운동을 막는 구속조건이 필요합니다.") from e
    u = solve(F[free])
    if not np.all(np.isfinite(u)):
        raise ValueError("정적해석 실패: 강성행렬이 특이합니다. 강체운동을 막는 구속조건이 필요합니다.")
    return _expand(u, free, K.shape[0])


def modal(K, M, free, n_modes):
    """Lowest `n_modes` modes. Returns (freq_Hz, omega, Phi_full) with Phi mass-normalised."""
    Kf, Mf = _reduce(K, free), _reduce(M, free)
    n = Kf.shape[0]
    n_modes = int(min(n_modes, n - 2))
    ratio = Kf.diagonal() / Mf.diagonal()
    # any negative shift returns the lowest eigenvalues; this one keeps K - sigma*M well conditioned
    sigma = -1e-6 * float(np.median(ratio))
    shifted = factorize(Kf - sigma * Mf)
    OPinv = spla.LinearOperator(Kf.shape, matvec=shifted, dtype=float)
    lam, phi = spla.eigsh(Kf, k=n_modes, M=Mf, sigma=sigma, which="LM", OPinv=OPinv)
    order = np.argsort(lam)
    lam, phi = lam[order], phi[:, order]
    # re-normalise to unit modal mass (guards against eigsh scaling quirks)
    mm = np.einsum("ij,ij->j", phi, Mf @ phi)
    phi = phi / np.sqrt(mm)
    # fix sign: largest component positive (deterministic plots)
    idx = np.argmax(np.abs(phi), axis=0)
    phi = phi * np.sign(phi[idx, np.arange(phi.shape[1])])
    omega = np.sqrt(np.clip(lam, 0.0, None))
    return omega / (2 * np.pi), omega, _expand(phi, free, K.shape[0])


def participation(M, Phi, free):
    """Effective modal mass per direction (n_modes, 3) and total mass of the free DOFs (3,)."""
    n_nodes = M.shape[0] // 3
    eff, tot = np.zeros((Phi.shape[1], 3)), np.zeros(3)
    for d in range(3):
        r = np.zeros(M.shape[0])
        r[d::3] = 1.0
        r_free = np.zeros_like(r)
        r_free[free] = r[free]
        Mr = M @ r_free
        gamma = Phi.T @ Mr
        eff[:, d] = gamma ** 2
        tot[d] = r_free @ Mr
    return eff, tot


class Newmark:
    def __init__(self, dt, gamma=0.5, beta=0.25):
        if beta <= 0:
            raise ValueError("Newmark beta 는 0 보다 커야 합니다 (암시적 방법).")
        self.dt, self.g, self.b = dt, gamma, beta
        self.a0 = 1 / (beta * dt ** 2)
        self.a1 = gamma / (beta * dt)
        self.a2 = 1 / (beta * dt)
        self.a3 = 1 / (2 * beta) - 1
        self.a4 = gamma / beta - 1
        self.a5 = dt / 2 * (gamma / beta - 2)

    def update(self, u_new, u, v, a):
        a_new = self.a0 * (u_new - u) - self.a2 * v - self.a3 * a
        v_new = v + self.dt * ((1 - self.g) * a + self.g * a_new)
        return v_new, a_new


def load_history(loads, t):
    """(n_loads, n_steps) multipliers."""
    return np.array([ld.time(t) for ld in loads]) if loads else np.zeros((0, len(t)))


class Damping:
    """C = alpha*M + beta*K + U diag(c) U^T.

    The low-rank term with U = M*Phi gives exactly the requested damping to the
    computed modes without filling the sparse matrix; linear systems with it are
    solved by the Woodbury identity (one sparse solve per step).
    """

    def __init__(self, M, K, alpha=0.0, beta=0.0, U=None, c=None):
        self.M, self.K, self.alpha, self.beta = M, K, float(alpha), float(beta)
        self.U = self.c = None
        if U is not None and c is not None and np.any(c > 0):
            keep = c > 0
            self.U, self.c = np.ascontiguousarray(U[:, keep]), c[keep]

    @property
    def is_zero(self):
        return self.alpha == 0 and self.beta == 0 and self.U is None

    def sparse(self):
        if self.alpha == 0 and self.beta == 0:
            return sp.csr_matrix(self.M.shape)
        return (self.alpha * self.M + self.beta * self.K).tocsr()

    def rows(self, dofs):
        """Callable v -> (C v)[dofs] for full-length v."""
        Cs = self.sparse()[dofs]
        if self.U is None:
            return lambda v: Cs @ v
        Ug, U, c = self.U[dofs], self.U, self.c
        return lambda v: Cs @ v + Ug @ (c * (U.T @ v))


def _woodbury(solveA, U, w):
    """Solver for (A + U diag(w) U^T) x = b given solveA = A^{-1}."""
    if U is None:
        return solveA
    Z = solveA(U)
    if Z.ndim == 1:
        Z = Z[:, None]
    G = U.T @ Z
    Q = np.linalg.inv(np.eye(len(w)) + w[:, None] * G)

    def solve(b):
        x0 = solveA(b)
        return x0 - Z @ (Q @ (w * (U.T @ x0)))
    return solve


def transient_direct(K, M, damp, free, loads, t, recorder, gamma=0.5, beta=0.25, progress=None):
    """Direct Newmark integration of M a + C v + K u = F(t) on the free DOFs (zero initial state)."""
    n_dof = K.shape[0]
    dt = t[1] - t[0]
    Kf, Mf, Cs = _reduce(K, free), _reduce(M, free), _reduce(damp.sparse(), free)
    Uf = damp.U[free] if damp.U is not None else None
    Fs = np.array([ld.vector[free] for ld in loads]).T if loads else np.zeros((len(free), 0))
    H = load_history(loads, t)
    nm = Newmark(dt, gamma, beta)
    solve = _woodbury(factorize(Kf + nm.a0 * Mf + nm.a1 * Cs), Uf, None if Uf is None else nm.a1 * damp.c)
    has_cs = Cs.nnz > 0

    def Cmul(x):
        y = Cs @ x if has_cs else np.zeros_like(x)
        if Uf is not None:
            y += Uf @ (damp.c * (Uf.T @ x))
        return y

    u = np.zeros(len(free))
    v = np.zeros(len(free))
    a = factorize(Mf)(Fs @ H[:, 0]) if Fs.shape[1] else np.zeros(len(free))
    recorder(0, t[0], _expand(u, free, n_dof), _expand(v, free, n_dof), _expand(a, free, n_dof))
    for n in range(1, len(t)):
        rhs = Fs @ H[:, n] + Mf @ (nm.a0 * u + nm.a2 * v + nm.a3 * a)
        if not damp.is_zero:
            rhs += Cmul(nm.a1 * u + nm.a4 * v + nm.a5 * a)
        u_new = solve(rhs)
        v, a = nm.update(u_new, u, v, a)
        u = u_new
        recorder(n, t[n], _expand(u, free, n_dof), _expand(v, free, n_dof), _expand(a, free, n_dof))
        if progress:
            progress(n, len(t) - 1)


def transient_modal(omega, cmodal, Phi, free, loads, t, recorder, gamma=0.5, beta=0.25, progress=None):
    """Modal superposition: q'' + c_i q' + w_i^2 q = Phi_i^T F(t), integrated with Newmark."""
    dt = t[1] - t[0]
    P = np.array([Phi.T @ ld.vector for ld in loads]).T if loads else np.zeros((Phi.shape[1], 0))
    H = load_history(loads, t)
    nm = Newmark(dt, gamma, beta)
    w2 = omega ** 2
    keff = w2 + nm.a0 + nm.a1 * cmodal
    q = np.zeros_like(omega)
    qd = np.zeros_like(omega)
    qdd = P @ H[:, 0]
    recorder(0, t[0], Phi @ q, Phi @ qd, Phi @ qdd)
    for n in range(1, len(t)):
        rhs = P @ H[:, n] + (nm.a0 * q + nm.a2 * qd + nm.a3 * qdd) + cmodal * (nm.a1 * q + nm.a4 * qd + nm.a5 * qdd)
        q_new = rhs / keff
        qd, qdd = nm.update(q_new, q, qd, qdd)
        q = q_new
        recorder(n, t[n], Phi @ q, Phi @ qd, Phi @ qdd)
        if progress:
            progress(n, len(t) - 1)


def harmonic_modal(omega, cmodal, Phi, loads, freqs):
    """Complex modal coordinates (n_modes, n_freq) for loads F_k * exp(i*phase_k) * exp(i*W*t)."""
    Fc = sum(ld.vector * np.exp(1j * np.deg2rad(ld.phase_deg)) for ld in loads)
    P = Phi.T @ Fc
    W = 2 * np.pi * np.asarray(freqs)
    den = omega[:, None] ** 2 - W[None, :] ** 2 + 1j * W[None, :] * cmodal[:, None]
    # undamped exact resonance: response is unbounded; cap it instead of dividing by zero
    tiny = 1e-9 * np.maximum(omega[:, None] ** 2, W[None, :] ** 2) + 1e-30
    den = np.where(np.abs(den) < tiny, tiny, den)
    return P[:, None] / den


def harmonic_direct(K, M, damp, free, loads, freqs, progress=None):
    """Full complex solve per frequency; returns generator of full complex displacement vectors."""
    Fc = sum(ld.vector * np.exp(1j * np.deg2rad(ld.phase_deg)) for ld in loads)
    Kf, Mf, Cs = _reduce(K, free), _reduce(M, free), _reduce(damp.sparse(), free)
    Uf = damp.U[free] if damp.U is not None else None
    for i, f in enumerate(freqs):
        W = 2 * np.pi * f
        A = (Kf - W ** 2 * Mf + 1j * W * Cs).tocsc()
        lu = spla.splu(A)
        solve = _woodbury(lu.solve, Uf, None if Uf is None else 1j * W * damp.c)
        yield _expand(solve(Fc[free].astype(complex)), free, K.shape[0])
        if progress:
            progress(i + 1, len(freqs))
