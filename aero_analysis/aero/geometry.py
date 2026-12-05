"""STEP 파일 → 표면 삼각형 패널 메시.

gmsh(OpenCASCADE 커널)로 STEP을 읽어 표면을 삼각형으로 나눕니다.
패널마다 STEP 면 번호(face tag)를 기억하므로 ROI를 면 번호로도 고를 수 있습니다.
"""
import numpy as np


class SurfaceMesh:
    """삼각형 표면 메시와 패널 기하량.

    nodes  (Nn,3) 절점 좌표 [m]
    tris   (N,3)  절점 번호 (바깥쪽 법선 기준 반시계)
    face   (N,)   STEP 면 번호
    """

    def __init__(self, nodes, tris, face):
        self.nodes = np.asarray(nodes, float)
        self.tris = np.asarray(tris, np.int64)
        self.face = np.asarray(face, np.int64)
        self._clean()
        self.orient_outward()
        self._geometry()
        self._edges()

    # ------------------------------------------------------------ 정리
    def _clean(self):
        # 겹치는 절점 병합
        span = np.ptp(self.nodes, axis=0).max()
        tol = 1e-9 * span
        key = np.round(self.nodes / tol).astype(np.int64)
        _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
        self.nodes = self.nodes[first]
        self.tris = inv.ravel()[self.tris]
        # 퇴화 삼각형 제거
        v = self.nodes[self.tris]
        area = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
        keep = (area > 1e-12 * span ** 2) & (self.tris[:, 0] != self.tris[:, 1]) \
            & (self.tris[:, 1] != self.tris[:, 2]) & (self.tris[:, 0] != self.tris[:, 2])
        self.tris, self.face = self.tris[keep], self.face[keep]

    def _edge_map(self):
        e = np.concatenate([self.tris[:, [0, 1]], self.tris[:, [1, 2]], self.tris[:, [2, 0]]])
        owner = np.tile(np.arange(len(self.tris)), 3)
        return e, owner

    def orient_outward(self):
        """이웃 삼각형끼리 방향을 맞추고(BFS), 닫힌 덩어리마다 부피가 양수가 되게 뒤집습니다."""
        n = len(self.tris)
        e, owner = self._edge_map()
        key = np.sort(e, axis=1)
        _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
        inv = inv.ravel()
        order = np.argsort(inv, kind="stable")
        starts = np.concatenate([[0], np.cumsum(cnt)])
        adj = [[] for _ in range(n)]
        for g in np.where(cnt == 2)[0]:
            i, j = order[starts[g]], order[starts[g] + 1]
            ti, tj = owner[i], owner[j]
            same_dir = e[i, 0] == e[j, 0]       # 같은 방향으로 지나가면 방향이 반대
            adj[ti].append((tj, same_dir))
            adj[tj].append((ti, same_dir))
        flip = np.zeros(n, bool)
        comp = -np.ones(n, np.int64)
        c = 0
        for s in range(n):
            if comp[s] >= 0:
                continue
            comp[s] = c
            stack = [s]
            while stack:
                t = stack.pop()
                for u, same in adj[t]:
                    if comp[u] < 0:
                        comp[u] = c
                        flip[u] = flip[t] ^ same
                        stack.append(u)
            c += 1
        self.tris[flip] = self.tris[flip][:, ::-1]
        # 덩어리별 부호 있는 부피
        v = self.nodes[self.tris]
        vol = np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2])) / 6.0
        cvol = np.bincount(comp, weights=vol, minlength=c)
        bad = cvol[comp] < 0
        self.tris[bad] = self.tris[bad][:, ::-1]
        self.component = comp
        self.n_components = c
        self.volume = float(np.abs(cvol).sum())
        self.open_edges = int((cnt == 1).sum())

    def _geometry(self):
        v = self.nodes[self.tris]
        cr = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
        nrm = np.linalg.norm(cr, axis=1)
        self.area = 0.5 * nrm
        self.normal = cr / nrm[:, None]
        self.centroid = v.mean(axis=1)
        self.verts = v
        self.size = np.sqrt(self.area).mean()
        self.bbox = np.array([self.nodes.min(0), self.nodes.max(0)])
        self.length = float(np.ptp(self.nodes, axis=0).max())

    def _edges(self):
        """내부 모서리 (node_a, node_b, tri_1, tri_2)."""
        e, owner = self._edge_map()
        key = np.sort(e, axis=1)
        _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
        inv = inv.ravel()
        order = np.argsort(inv, kind="stable")
        starts = np.concatenate([[0], np.cumsum(cnt)])
        g = np.where(cnt == 2)[0]
        i, j = order[starts[g]], order[starts[g] + 1]
        self.edge_nodes = e[i]           # tri_1 의 방향 그대로
        self.edge_tris = np.stack([owner[i], owner[j]], axis=1)

    @property
    def n(self):
        return len(self.tris)

    def vertex_neighbors(self):
        """절점을 공유하는 패널 목록 (CSR: ptr, idx)."""
        n = self.n
        rows = np.repeat(np.arange(n), 3)
        cols = self.tris.ravel()
        import scipy.sparse as sp
        T = sp.csr_matrix((np.ones(3 * n), (rows, cols)), shape=(n, len(self.nodes)))
        A = (T @ T.T).tocsr()
        A.setdiag(0)
        A.eliminate_zeros()
        return A.indptr, A.indices

    def summary(self):
        return (f"패널 {self.n}개, 절점 {len(self.nodes)}개, 면 {len(np.unique(self.face))}개, "
                f"닫힌 덩어리 {self.n_components}개, 열린 모서리 {self.open_edges}개, "
                f"표면적 {self.area.sum():.4g} m², 부피 {self.volume:.4g} m³")


# ----------------------------------------------------------------- STEP 읽기
def _add_refine_fields(regions, scale, smax):
    """국부 세분화 영역 → gmsh 크기 필드. 반환: 필드 번호 리스트."""
    import gmsh
    F = gmsh.model.mesh.field
    ids = []
    for r in regions:
        h = float(r["mesh_size"]) * scale
        t = r.get("type", "box")
        vals = {"VIn": h, "VOut": max(smax, h)}
        if t == "box":
            fid = F.add("Box")
            lo, hi = np.asarray(r["min"], float), np.asarray(r["max"], float)
            vals.update(XMin=lo[0], YMin=lo[1], ZMin=lo[2], XMax=hi[0], YMax=hi[1], ZMax=hi[2],
                        Thickness=4 * h)
        elif t == "sphere":
            fid = F.add("Ball")
            c = np.asarray(r["center"], float)
            vals.update(XCenter=c[0], YCenter=c[1], ZCenter=c[2], Radius=r["radius"], Thickness=4 * h)
        elif t == "cylinder":
            fid = F.add("Cylinder")
            p0, p1 = np.asarray(r["p0"], float), np.asarray(r["p1"], float)
            c, ax = (p0 + p1) / 2, (p1 - p0) / 2          # gmsh: 중심 ± 축 벡터
            vals.update(XCenter=c[0], YCenter=c[1], ZCenter=c[2], XAxis=ax[0], YAxis=ax[1],
                        ZAxis=ax[2], Radius=r["radius"])
        elif t == "faces":
            fid = F.add("Constant")
            F.setNumbers(fid, "SurfacesList", [int(x) for x in r["faces"]])
            F.setNumber(fid, "IncludeBoundary", 1)
        elif t == "all":
            fid = F.add("Constant")
            vals = {"VIn": h, "VOut": h}
        else:
            raise ValueError(f"알 수 없는 영역 형식: {t}")
        for k, v in vals.items():
            F.setNumber(fid, k, float(v))
        ids.append(fid)
    if ids:
        fmin = F.add("Min")
        F.setNumbers(fmin, "FieldsList", ids)
        F.setAsBackgroundMesh(fmin)
    return ids


def _gmsh_mesh(g, scale, heal, algorithm=6):
    """scale: 모든 요소 크기에 곱하는 배율(패널 수 조절용)."""
    import gmsh
    m = g["mesh"]
    try:   # interruptible=False: 메인 스레드가 아닌 곳(GUI 작업 스레드)에서도 동작
        gmsh.initialize(readConfigFiles=False, interruptible=False)
    except TypeError:
        gmsh.initialize(readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("Geometry.OCCScaling", g["unit_scale"])
        gmsh.model.add("step")
        gmsh.model.occ.importShapes(g["step_file"])
        gmsh.model.occ.synchronize()
        if heal:
            gmsh.model.occ.healShapes()
            gmsh.model.occ.synchronize()
        vols = gmsh.model.getEntities(3)
        if g["fuse"] and len(vols) > 1:
            gmsh.model.occ.fuse(vols[:1], vols[1:])
            gmsh.model.occ.synchronize()
        if not gmsh.model.getEntities(2):
            raise ValueError("STEP 파일에 면(surface)이 없습니다.")
        lo = np.array(gmsh.model.getBoundingBox(-1, -1))
        dims = np.sort(lo[3:] - lo[:3])
        ref = float(dims[1])                  # 중간 크기 치수 (날개라면 시위 정도)
        smin = (m["size_min"] or 0.004 * ref) * scale
        smax = (m["size_max"] or 0.05 * ref) * scale
        gmsh.option.setNumber("Mesh.MeshSizeMin", smin)
        gmsh.option.setNumber("Mesh.MeshSizeMax", smax)
        cp = int(round(m["curvature_points"] / scale)) if m["curvature_points"] else 0
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", max(cp, 6) if cp else 0)
        gmsh.option.setNumber("Mesh.Algorithm", algorithm)
        _add_refine_fields(g.get("_refine", []), scale, smax)
        gmsh.model.mesh.generate(2)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        lookup = -np.ones(int(tags.max()) + 1, np.int64)
        lookup[tags.astype(np.int64)] = np.arange(len(tags))
        nodes = coords.reshape(-1, 3)
        tris, face = [], []
        for dim, stag in gmsh.model.getEntities(2):
            etypes, _, enodes = gmsh.model.mesh.getElements(dim, stag)
            for et, en in zip(etypes, enodes):
                if et == 2:                      # 3절점 삼각형
                    t = lookup[en.astype(np.int64)].reshape(-1, 3)
                    tris.append(t)
                    face.append(np.full(len(t), stag))
        return nodes, np.concatenate(tris), np.concatenate(face), (smin, smax)
    finally:
        gmsh.finalize()


def _mesh_with_fallback(g, scale, log):
    """메시 생성이 실패하면 알고리즘/형상 치유 옵션을 바꿔 다시 시도."""
    tries = [(g["heal"], 6), (g["heal"], 1), (not g["heal"], 6), (not g["heal"], 1)]
    err = None
    for heal, alg in tries:
        try:
            return _gmsh_mesh(g, scale, heal, alg)
        except Exception as e:     # gmsh는 일반 Exception을 던짐
            err = e
            log(f"  메시 생성 실패(heal={heal}, algorithm={alg}): {e} → 다른 설정으로 재시도")
    raise RuntimeError(f"STEP 표면 메시 생성 실패: {err}")


def load_step(geom_cfg, log=print, refine=()):
    """설정의 geometry 항목으로 STEP을 읽어 SurfaceMesh를 만듭니다.

    refine: mesh_size 가 있는 영역 리스트(ROI 또는 geometry.mesh.refine)
    패널 수가 max_panels를 넘으면 모든 크기를 같은 비율로 키워 다시 생성합니다.
    """
    g = dict(geom_cfg)
    g["_refine"] = [r for r in list(refine) + list(geom_cfg["mesh"].get("refine") or [])
                    if r.get("mesh_size")]
    limit = geom_cfg["mesh"]["max_panels"]
    scale = 1.0
    for attempt in range(8):
        nodes, tris, face, sizes = _mesh_with_fallback(g, scale, log)
        n = len(tris)
        if n <= limit:
            break
        f = np.sqrt(n / limit) * 1.05
        scale *= f
        log(f"  패널 {n}개 > max_panels {limit} → 모든 요소 크기 ×{scale:.2f} 로 다시 생성")
    mesh = SurfaceMesh(nodes, tris, face)
    mesh.mesh_size = sizes
    mesh.mesh_scale = scale
    return mesh


def face_table(mesh):
    """STEP 면 번호별 면적과 중심 (ROI 'faces' 지정용)."""
    rows = []
    for f in np.unique(mesh.face):
        s = mesh.face == f
        A = mesh.area[s].sum()
        c = (mesh.centroid[s] * mesh.area[s, None]).sum(0) / A
        lo, hi = mesh.verts[s].reshape(-1, 3).min(0), mesh.verts[s].reshape(-1, 3).max(0)
        rows.append((int(f), int(s.sum()), A, c, lo, hi))
    return rows
