"""Isoparametric simplex elements (tetrahedra, triangles) and quadrature rules.

Shape functions are built from the reference node coordinates gmsh reports for
each element type, so node ordering always matches the mesh.
"""
from __future__ import annotations

import numpy as np


# --------------------------------------------------------------------------
# Quadrature
# --------------------------------------------------------------------------
def _gauss01(n: int):
    x, w = np.polynomial.legendre.leggauss(n)
    return 0.5 * (x + 1.0), 0.5 * w


def tet_rule(degree: int):
    """Quadrature on the reference tet {x,y,z >= 0, x+y+z <= 1}, exact to `degree`."""
    if degree <= 1:
        return np.array([[0.25, 0.25, 0.25]]), np.array([1.0 / 6.0])
    if degree == 2:
        a, b = 0.5854101966249685, 0.1381966011250105
        pts = np.array([[b, b, b], [a, b, b], [b, a, b], [b, b, a]])
        return pts, np.full(4, 1.0 / 24.0)
    # collapsed (Duffy) Gauss product rule: x=u, y=(1-u)v, z=(1-u)(1-v)w
    n = (degree + 3) // 2 + 1
    g, w = _gauss01(n)
    U, V, W = np.meshgrid(g, g, g, indexing="ij")
    WU, WV, WW = np.meshgrid(w, w, w, indexing="ij")
    x = U
    y = (1 - U) * V
    z = (1 - U) * (1 - V) * W
    wt = WU * WV * WW * (1 - U) ** 2 * (1 - V)
    return np.column_stack([x.ravel(), y.ravel(), z.ravel()]), wt.ravel()


def tri_rule(degree: int):
    """Quadrature on the reference triangle {x,y >= 0, x+y <= 1}, exact to `degree`."""
    if degree <= 1:
        return np.array([[1 / 3, 1 / 3]]), np.array([0.5])
    n = (degree + 2) // 2 + 1
    g, w = _gauss01(n)
    U, V = np.meshgrid(g, g, indexing="ij")
    WU, WV = np.meshgrid(w, w, indexing="ij")
    x = U
    y = (1 - U) * V
    wt = WU * WV * (1 - U)
    return np.column_stack([x.ravel(), y.ravel()]), wt.ravel()


# --------------------------------------------------------------------------
# Shape functions
# --------------------------------------------------------------------------
class SimplexElement:
    """Lagrange simplex element of order 1 or 2 in `dim` dimensions (2: triangle, 3: tet).

    `local_coords` is (n_nodes, dim) in the reference element, as given by gmsh.
    Each node is identified as a vertex (one barycentric coordinate == 1) or an
    edge midpoint (two barycentric coordinates == 0.5).
    """

    def __init__(self, dim: int, local_coords: np.ndarray):
        self.dim = dim
        self.local = np.asarray(local_coords, float).reshape(-1, dim)
        self.n_nodes = self.local.shape[0]
        self.n_vertices = dim + 1
        bary = self._bary(self.local)
        self.node_kind = []  # ('v', i) or ('e', i, j)
        for b in bary:
            ones = np.where(np.isclose(b, 1.0))[0]
            halves = np.where(np.isclose(b, 0.5))[0]
            if len(ones) == 1:
                self.node_kind.append(("v", int(ones[0])))
            elif len(halves) == 2:
                self.node_kind.append(("e", int(halves[0]), int(halves[1])))
            else:
                raise ValueError(f"지원하지 않는 요소 절점 위치: {b}")
        self.order = 2 if any(k[0] == "e" for k in self.node_kind) else 1
        # dL/dxi (n_vertices, dim)
        self.dL = np.vstack([-np.ones(dim), np.eye(dim)])

    def _bary(self, xi):
        xi = np.atleast_2d(xi)
        return np.column_stack([1.0 - xi.sum(axis=1), xi])

    def N(self, xi):
        """Shape function values, (n_points, n_nodes)."""
        L = self._bary(xi)
        out = np.empty((L.shape[0], self.n_nodes))
        for a, k in enumerate(self.node_kind):
            if k[0] == "v":
                Li = L[:, k[1]]
                out[:, a] = Li if self.order == 1 else Li * (2 * Li - 1)
            else:
                out[:, a] = 4 * L[:, k[1]] * L[:, k[2]]
        return out

    def dN(self, xi):
        """Shape function derivatives w.r.t. reference coords, (n_points, n_nodes, dim)."""
        L = self._bary(xi)
        out = np.empty((L.shape[0], self.n_nodes, self.dim))
        for a, k in enumerate(self.node_kind):
            if k[0] == "v":
                i = k[1]
                fac = np.ones(L.shape[0]) if self.order == 1 else 4 * L[:, i] - 1
                out[:, a, :] = fac[:, None] * self.dL[i][None, :]
            else:
                i, j = k[1], k[2]
                out[:, a, :] = 4 * (L[:, j, None] * self.dL[i][None, :] + L[:, i, None] * self.dL[j][None, :])
        return out

    def vtk_permutation(self):
        """Index list converting this element's node order to VTK/meshio order."""
        if self.order == 1:
            return list(range(self.n_nodes))
        if self.dim == 3:
            edges = [(0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3)]
        else:
            edges = [(0, 1), (1, 2), (0, 2)]
        vert = {k[1]: a for a, k in enumerate(self.node_kind) if k[0] == "v"}
        edge = {(k[1], k[2]): a for a, k in enumerate(self.node_kind) if k[0] == "e"}
        return [vert[i] for i in range(self.n_vertices)] + [edge[e] for e in edges]

    def vertex_indices(self):
        return [a for a, k in enumerate(self.node_kind) if k[0] == "v"]
