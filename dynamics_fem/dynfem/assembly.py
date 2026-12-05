"""Global stiffness / mass assembly and stress recovery for linear elastic solids."""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp

from .elements import tet_rule

CHUNK = 4000


def lame(E, nu):
    E, nu = np.asarray(E, float), np.asarray(nu, float)
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    mu = E / (2 * (1 + nu))
    return lam, mu


def material_arrays(mesh, materials):
    """Per-element E, nu, rho from the material list (each may restrict to volume tags)."""
    ne = mesh.elems.shape[0]
    E = np.full(ne, np.nan)
    nu = np.full(ne, np.nan)
    rho = np.full(ne, np.nan)
    for m in materials:
        mask = np.ones(ne, bool) if not m.get("volumes") else np.isin(mesh.elem_volume, m["volumes"])
        E[mask], nu[mask], rho[mask] = m["E"], m["nu"], m["density"]
    if np.isnan(E).any():
        missing = sorted(set(mesh.elem_volume[np.isnan(E)].tolist()))
        raise ValueError(f"재료가 지정되지 않은 볼륨이 있습니다: {missing}")
    return E, nu, rho


def _jacobian(X, dN):
    """X (ne,nen,3), dN (nq,nen,3) -> J (ne,nq,3,3) with J_ij = dx_i/dxi_j, detJ, invJ."""
    J = np.einsum("eai,qaj->eqij", X, dN)
    det = np.linalg.det(J)
    if np.any(det == 0):
        raise RuntimeError("자코비안이 0인 요소가 있습니다 (찌그러진 요소).")
    inv = np.linalg.inv(J)
    return J, np.abs(det), inv


def _dofs(conn):
    return (3 * conn[:, :, None] + np.arange(3)).reshape(conn.shape[0], -1)


def _B(dNdx):
    """dNdx (ne,nq,nen,3) -> B (ne,nq,6,3nen), Voigt [xx,yy,zz,yz,xz,xy] (engineering shear)."""
    ne, nq, nen, _ = dNdx.shape
    B = np.zeros((ne, nq, 6, 3 * nen))
    dx, dy, dz = dNdx[..., 0], dNdx[..., 1], dNdx[..., 2]
    B[:, :, 0, 0::3] = dx
    B[:, :, 1, 1::3] = dy
    B[:, :, 2, 2::3] = dz
    B[:, :, 3, 1::3] = dz
    B[:, :, 3, 2::3] = dy
    B[:, :, 4, 0::3] = dz
    B[:, :, 4, 2::3] = dx
    B[:, :, 5, 0::3] = dy
    B[:, :, 5, 1::3] = dx
    return B


def _D(lam, mu):
    n = lam.shape[0]
    D = np.zeros((n, 6, 6))
    for i in range(3):
        for j in range(3):
            D[:, i, j] = lam
        D[:, i, i] += 2 * mu
        D[:, 3 + i, 3 + i] = mu
    return D


def assemble(mesh, E, nu, rho):
    """Return (K, M) as CSR matrices in SI units, DOF order 3*node+component."""
    el = mesh.element
    nen = el.n_nodes
    ndof = mesh.n_dof
    qk, wk = tet_rule(2 * (el.order - 1))       # exact for straight-sided elements
    qm, wm = tet_rule(2 * el.order)
    dNk, dNm, Nm = el.dN(qk), el.dN(qm), el.N(qm)
    lam, mu = lame(E, nu)

    K = sp.csr_matrix((ndof, ndof))
    Ms = sp.csr_matrix((mesh.n_nodes, mesh.n_nodes))
    for s in range(0, mesh.elems.shape[0], CHUNK):
        conn = mesh.elems[s:s + CHUNK]
        X = mesh.nodes[conn]
        # stiffness
        _, det, inv = _jacobian(X, dNk)
        dNdx = np.einsum("qaj,eqji->eqai", dNk, inv)
        B = _B(dNdx)
        DB = np.einsum("ekl,eqlj->eqkj", _D(lam[s:s + CHUNK], mu[s:s + CHUNK]), B)
        Ke = np.einsum("eqki,eqkj,eq->eij", B, DB, det * wk, optimize=True)
        dofs = _dofs(conn)
        r = np.repeat(dofs, 3 * nen, axis=1).ravel()
        c = np.tile(dofs, (1, 3 * nen)).ravel()
        K = K + sp.csr_matrix((Ke.ravel(), (r, c)), shape=(ndof, ndof))
        # scalar consistent mass
        _, detm, _ = _jacobian(X, dNm)
        Me = np.einsum("qa,qb,eq->eab", Nm, Nm, detm * wm * rho[s:s + CHUNK, None])
        r = np.repeat(conn, nen, axis=1).ravel()
        c = np.tile(conn, (1, nen)).ravel()
        Ms = Ms + sp.csr_matrix((Me.ravel(), (r, c)), shape=(mesh.n_nodes,) * 2)
    M = sp.kron(Ms, sp.eye(3), format="csr")
    K = 0.5 * (K + K.T)
    return K.tocsr(), M


def element_volumes(mesh):
    el = mesh.element
    q, w = tet_rule(2)
    out = np.empty(mesh.elems.shape[0])
    dN = el.dN(q)
    for s in range(0, mesh.elems.shape[0], CHUNK):
        _, det, _ = _jacobian(mesh.nodes[mesh.elems[s:s + CHUNK]], dN)
        out[s:s + CHUNK] = det @ w
    return out


class StressRecovery:
    """Nodal-averaged stress from a displacement vector.

    Stresses are evaluated at every element node and averaged over the elements
    sharing that node. Per call cost ~ 900 flops per tet10.
    """

    def __init__(self, mesh, E, nu):
        el = mesh.element
        self.conn = mesh.elems
        dN = el.dN(el.local)                    # evaluate at element nodes
        dNdx = np.empty((mesh.elems.shape[0], el.n_nodes, el.n_nodes, 3))
        for s in range(0, mesh.elems.shape[0], CHUNK):
            _, _, inv = _jacobian(mesh.nodes[mesh.elems[s:s + CHUNK]], dN)
            dNdx[s:s + CHUNK] = np.einsum("qaj,eqji->eqai", dN, inv)
        # (ne, eval_pt*3, node): G = A @ u_e gives du_i/dx_j at [e, 3*a + j, i] via one batched matmul
        self.A = np.ascontiguousarray(dNdx.transpose(0, 1, 3, 2)).reshape(dNdx.shape[0], -1, el.n_nodes)
        del dNdx
        self.lam, self.mu = lame(E, nu)
        ne, nen = mesh.elems.shape
        cnt = np.bincount(mesh.elems.ravel(), minlength=mesh.n_nodes).astype(float)
        self.avg = sp.csr_matrix((1.0 / cnt[mesh.elems.ravel()], (mesh.elems.ravel(), np.arange(ne * nen))),
                                 shape=(mesh.n_nodes, ne * nen))

    def nodal_stress(self, u):
        """u (n_dof,) -> stress (n_nodes, 6) Voigt [xx,yy,zz,yz,xz,xy] in Pa."""
        ue = u.reshape(-1, 3)[self.conn]                       # (ne, nen, 3)
        ne = ue.shape[0]
        G = (self.A @ ue).reshape(ne, -1, 3, 3)                # G[e, a, j, i] = du_i/dx_j
        tr = G[..., 0, 0] + G[..., 1, 1] + G[..., 2, 2]
        lam = self.lam[:, None]
        mu = self.mu[:, None]
        s = np.empty(G.shape[:2] + (6,))
        s[..., 0] = lam * tr + 2 * mu * G[..., 0, 0]
        s[..., 1] = lam * tr + 2 * mu * G[..., 1, 1]
        s[..., 2] = lam * tr + 2 * mu * G[..., 2, 2]
        s[..., 3] = mu * (G[..., 1, 2] + G[..., 2, 1])
        s[..., 4] = mu * (G[..., 0, 2] + G[..., 2, 0])
        s[..., 5] = mu * (G[..., 0, 1] + G[..., 1, 0])
        return self.avg @ s.reshape(-1, 6)


def von_mises(s):
    sxx, syy, szz, syz, sxz, sxy = (s[..., i] for i in range(6))
    return np.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                   + 3.0 * (syz ** 2 + sxz ** 2 + sxy ** 2))


def principal(s):
    """Principal stresses (n,3), sorted descending."""
    T = np.empty(s.shape[:-1] + (3, 3))
    T[..., 0, 0], T[..., 1, 1], T[..., 2, 2] = s[..., 0], s[..., 1], s[..., 2]
    T[..., 1, 2] = T[..., 2, 1] = s[..., 3]
    T[..., 0, 2] = T[..., 2, 0] = s[..., 4]
    T[..., 0, 1] = T[..., 1, 0] = s[..., 5]
    return np.linalg.eigvalsh(T)[..., ::-1]
