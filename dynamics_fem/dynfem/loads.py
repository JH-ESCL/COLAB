"""Selection of geometry faces, constraints and load vectors.

Coordinates in the input (selectors, points) are in the user's length unit and
are converted to metres with `scale` (metres per user unit).
"""
from __future__ import annotations

import numpy as np

from .elements import tri_rule
from .timefunc import TimeFunction

AXES = {"x": 0, "y": 1, "z": 2}
COMP = {"x": 0, "y": 1, "z": 2, "ux": 0, "uy": 1, "uz": 2}


# --------------------------------------------------------------------------
# Face selection
# --------------------------------------------------------------------------
def select_surfaces(mesh, where, scale, what="선택"):
    """Resolve a `where` selector to a sorted list of gmsh surface tags.

    Supported keys (union of all given):
      surfaces: [tags]
      plane: {axis: x|y|z, value: <coord>|min|max, tol: <len>}  (planar faces lying on the plane)
      box:   {min: [x,y,z], max: [x,y,z]}                          (faces fully inside the box)
      sphere/near: {point: [x,y,z], radius: r}                     (faces whose centroid is within r)
    """
    if not isinstance(where, dict) or not where:
        raise ValueError(f"{what}: 'where' 에 선택 조건(surfaces/plane/box/near)을 지정하세요.")
    all_bb = np.array([s.bbox for s in mesh.surfaces])
    lo, hi = all_bb[:, 0].min(axis=0), all_bb[:, 1].max(axis=0)
    diag = np.linalg.norm(hi - lo)
    tags = set()
    known = {s.tag for s in mesh.surfaces}
    for key, val in where.items():
        if key == "surfaces":
            ids = [int(v) for v in (val if isinstance(val, (list, tuple)) else [val])]
            bad = [i for i in ids if i not in known]
            if bad:
                raise ValueError(f"{what}: 존재하지 않는 면 번호 {bad}. 'inspect' 명령으로 면 번호를 확인하세요.")
            tags.update(ids)
        elif key == "plane":
            ax = AXES[str(val["axis"]).lower()]
            v = val["value"]
            if v == "min":
                coord = lo[ax]
            elif v == "max":
                coord = hi[ax]
            else:
                coord = float(v) * scale
            tol = float(val["tol"]) * scale if "tol" in val else 1e-5 * diag + 1e-9
            for s in mesh.surfaces:
                if abs(s.bbox[0, ax] - coord) <= tol and abs(s.bbox[1, ax] - coord) <= tol:
                    tags.add(s.tag)
        elif key == "box":
            bmin = np.asarray(val["min"], float) * scale
            bmax = np.asarray(val["max"], float) * scale
            tol = 1e-6 * diag
            for s in mesh.surfaces:
                if np.all(s.bbox[0] >= bmin - tol) and np.all(s.bbox[1] <= bmax + tol):
                    tags.add(s.tag)
        elif key in ("near", "sphere"):
            p = np.asarray(val["point"], float) * scale
            r = float(val["radius"]) * scale
            for s in mesh.surfaces:
                if np.linalg.norm(s.centroid - p) <= r:
                    tags.add(s.tag)
        else:
            raise ValueError(f"{what}: 알 수 없는 선택 조건 '{key}'")
    if not tags:
        raise ValueError(f"{what}: 조건 {where} 에 해당하는 면이 없습니다. 'inspect' 로 면 정보를 확인하세요.")
    return sorted(tags)


def surface_nodes(mesh, tags):
    return np.unique(np.concatenate([mesh.surf_tris[t].ravel() for t in tags]))


def nearest_node(mesh, point_m):
    d = np.linalg.norm(mesh.nodes - point_m, axis=1)
    i = int(np.argmin(d))
    return i, d[i]


# --------------------------------------------------------------------------
# Surface integration
# --------------------------------------------------------------------------
class SurfaceQuadrature:
    """Quadrature points over a set of boundary faces with outward normals."""

    def __init__(self, mesh, tags, degree=4):
        fe = mesh.face_element
        tris = np.vstack([mesh.surf_tris[t] for t in tags])
        q, w = tri_rule(degree)
        N = fe.N(q)                         # (nq, nfn)
        dN = fe.dN(q)                       # (nq, nfn, 2)
        X = mesh.nodes[tris]                # (nt, nfn, 3)
        x = np.einsum("qa,tai->tqi", N, X)
        a1 = np.einsum("qa,tai->tqi", dN[:, :, 0], X)
        a2 = np.einsum("qa,tai->tqi", dN[:, :, 1], X)
        n = np.cross(a1, a2)
        dA = np.linalg.norm(n, axis=-1)
        n = n / dA[..., None]
        sign = _outward_sign(mesh, tris)
        self.tris, self.N = tris, N
        self.x = x                          # (nt, nq, 3)
        self.n = n * sign[:, None, None]    # outward unit normal
        self.dA = dA * w[None, :]           # (nt, nq)
        self.area = self.dA.sum()
        self.centroid = np.einsum("tqi,tq->i", x, self.dA) / self.area

    def nodal_force(self, traction, n_dof):
        """traction (nt, nq, 3) [Pa] -> consistent nodal force vector (n_dof,)."""
        fe = np.einsum("qa,tqi,tq->tai", self.N, traction, self.dA)
        F = np.zeros(n_dof)
        dofs = 3 * self.tris[:, :, None] + np.arange(3)
        np.add.at(F, dofs.ravel(), fe.ravel())
        return F


def _outward_sign(mesh, tris):
    """+1 / -1 per boundary triangle so its (a1 x a2) normal points out of the solid."""
    vi = mesh.face_element.vertex_indices()
    tv = np.sort(tris[:, vi], axis=1)
    ev = mesh.element.vertex_indices()
    conn = mesh.elems[:, ev]
    faces = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]])
    allf = np.sort(conn[:, faces], axis=2).reshape(-1, 3)
    owner = np.repeat(np.arange(conn.shape[0]), 4)
    nn = np.int64(mesh.n_nodes)
    key = lambda f: (f[:, 0].astype(np.int64) * nn + f[:, 1]) * nn + f[:, 2]
    k_all, k_tri = key(allf), key(tv)
    order = np.argsort(k_all)
    pos = np.searchsorted(k_all[order], k_tri)
    pos = np.clip(pos, 0, len(order) - 1)
    found = k_all[order][pos] == k_tri
    if not found.all():
        raise RuntimeError("경계면 삼각형과 사면체 요소의 연결을 찾지 못했습니다.")
    elem = owner[order][pos]
    tet_c = mesh.nodes[conn[elem]].mean(axis=1)
    P = mesh.nodes[tris[:, vi]]
    tri_c = P.mean(axis=1)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    return np.where(np.einsum("ti,ti->t", n, tri_c - tet_c) >= 0, 1.0, -1.0)


# --------------------------------------------------------------------------
# Constraints
# --------------------------------------------------------------------------
def build_constraints(mesh, specs, scale):
    """Return (fixed_dof_mask, groups) where groups are dicts used for reaction output."""
    fixed = np.zeros(mesh.n_dof, bool)
    groups = []
    for i, c in enumerate(specs or []):
        name = c.get("name", f"constraint_{i + 1}")
        kind = c.get("type", "fixed").lower()
        tags = select_surfaces(mesh, c.get("where"), scale, f"구속조건 '{name}'")
        nodes = surface_nodes(mesh, tags)
        if kind == "fixed":
            comps = [0, 1, 2]
        elif kind in ("displacement", "roller", "symmetry"):
            if kind == "symmetry":
                comps = [AXES[str(c["axis"]).lower()]]
            else:
                comps = sorted({COMP[str(x).lower()] for x in c["components"]})
            for k in ("value", "values"):
                if k in c and np.any(np.asarray(c[k], float) != 0):
                    raise ValueError(f"구속조건 '{name}': 0 이 아닌 강제변위는 지원하지 않습니다. "
                                     "지반 가진은 하중 type: base_acceleration 을 사용하세요.")
        else:
            raise ValueError(f"구속조건 '{name}': 알 수 없는 type '{kind}' (fixed/displacement/symmetry)")
        dofs = (3 * nodes[:, None] + np.array(comps)[None, :]).ravel()
        fixed[dofs] = True
        groups.append({"name": name, "type": kind, "surfaces": tags, "nodes": nodes,
                       "dofs": (3 * nodes[:, None] + np.arange(3)).ravel(), "components": comps})
    return fixed, groups


# --------------------------------------------------------------------------
# Loads
# --------------------------------------------------------------------------
class Load:
    def __init__(self, name, kind, vector, timefunc, info):
        self.name, self.kind, self.vector, self.time, self.info = name, kind, vector, timefunc, info
        self.phase_deg = 0.0


def build_loads(mesh, M, specs, scale, base_dir):
    """Return list of Load with spatial vectors F (n_dof,) [N]; F(t) = sum F_k * f_k(t)."""
    loads = []
    for i, L in enumerate(specs or []):
        name = L.get("name", f"load_{i + 1}")
        kind = L.get("type", "").lower()
        tf = TimeFunction(L.get("time"), base_dir)
        info = {}
        if kind == "force":
            tags = select_surfaces(mesh, L.get("where"), scale, f"하중 '{name}'")
            sq = SurfaceQuadrature(mesh, tags)
            Fv = np.asarray(_vec(L, "vector", name), float)
            trac = np.broadcast_to(Fv / sq.area, sq.x.shape)
            F = sq.nodal_force(trac, mesh.n_dof)
            info = {"surfaces": tags, "area_m2": sq.area, "total_N": Fv.tolist()}
        elif kind == "pressure":
            tags = select_surfaces(mesh, L.get("where"), scale, f"하중 '{name}'")
            sq = SurfaceQuadrature(mesh, tags)
            p = float(L["value"])
            F = sq.nodal_force(-p * sq.n, mesh.n_dof)
            info = {"surfaces": tags, "area_m2": sq.area, "pressure_Pa": p,
                    "resultant_N": _resultant(F).tolist()}
        elif kind in ("moment", "torque"):
            tags = select_surfaces(mesh, L.get("where"), scale, f"하중 '{name}'")
            sq = SurfaceQuadrature(mesh, tags)
            Mv = np.asarray(_vec(L, "vector", name), float)
            # pure couple (zero net force), so the reference point does not matter;
            # traction varies linearly about the face centroid like a rigid rotation
            c = sq.centroid
            r = sq.x - c
            rr = np.einsum("tqi,tqi->tq", r, r)
            Ic = (np.eye(3) * np.sum(rr * sq.dA) - np.einsum("tqi,tqj,tq->ij", r, r, sq.dA))
            theta = np.linalg.solve(Ic, Mv)
            F = sq.nodal_force(np.cross(theta, r), mesh.n_dof)
            info = {"surfaces": tags, "center_m": c.tolist(), "moment_Nm": Mv.tolist()}
        elif kind in ("acceleration", "gravity", "body_acceleration"):
            a = np.asarray(_vec(L, "vector", name), float)
            F = M @ np.tile(a, mesh.n_nodes)
            info = {"acceleration_m_s2": a.tolist()}
        elif kind == "base_acceleration":
            a = np.asarray(_vec(L, "vector", name), float)
            F = -(M @ np.tile(a, mesh.n_nodes))
            info = {"base_acceleration_m_s2": a.tolist(),
                    "note": "결과는 지반(구속면)에 대한 상대 변위/속도/가속도"}
        elif kind in ("point_force", "nodal_force"):
            p = np.asarray(L["point"], float) * scale
            node, dist = nearest_node(mesh, p)
            Fv = np.asarray(_vec(L, "vector", name), float)
            F = np.zeros(mesh.n_dof)
            F[3 * node:3 * node + 3] = Fv
            info = {"node": node, "distance_m": dist, "total_N": Fv.tolist()}
        else:
            raise ValueError(f"하중 '{name}': 알 수 없는 type '{kind}' "
                             "(force/pressure/moment/acceleration/base_acceleration/point_force)")
        ld = Load(name, kind, F, tf, info)
        ld.phase_deg = float(L.get("phase_deg", 0.0))
        loads.append(ld)
    return loads


def _vec(L, key, name):
    if key not in L or len(L[key]) != 3:
        raise ValueError(f"하중 '{name}': '{key}' 에 [x, y, z] 3성분 벡터가 필요합니다.")
    return L[key]


def _resultant(F):
    return F.reshape(-1, 3).sum(axis=0)
