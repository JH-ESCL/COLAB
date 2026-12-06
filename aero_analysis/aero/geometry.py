"""형상 파일(STEP/IGES/BREP/STL) → 표면 삼각형 패널 메시.

gmsh(OpenCASCADE 커널)로 STEP을 읽어 표면을 삼각형으로 나눕니다.
패널마다 STEP 면 번호(face tag)를 기억하므로 ROI를 면 번호로도 고를 수 있습니다.
"""
import os

import numpy as np


class SurfaceMesh:
    """삼각형 표면 메시와 패널 기하량.

    nodes  (Nn,3) 절점 좌표 [m]
    tris   (N,3)  절점 번호 (바깥쪽 법선 기준 반시계)
    face   (N,)   STEP 면 번호
    """

    def __init__(self, nodes, tris, face, _orient=True):
        self.nodes = np.asarray(nodes, float)
        self.tris = np.asarray(tris, np.int64)
        self.face = np.asarray(face, np.int64)
        if _orient:
            self._clean()
            self.orient_outward()
        self._geometry()
        self._edges()

    def subset(self, keep):
        """일부 패널만 남긴 메시 (방향은 그대로, 열린 모서리 생김)."""
        m = SurfaceMesh(self.nodes, self.tris[keep], self.face[keep], _orient=False)
        for k in ("component", "n_components", "volume", "mesh_size", "mesh_scale"):
            if hasattr(self, k):
                setattr(m, k, getattr(self, k))
        m.component = self.component[keep]
        e = np.sort(np.concatenate([m.tris[:, [0, 1]], m.tris[:, [1, 2]], m.tris[:, [2, 0]]]), axis=1)
        _, cnt = np.unique(e, axis=0, return_counts=True)
        m.open_edges = int((cnt == 1).sum())
        m.removed = ~np.asarray(keep)
        return m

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


CAD_EXT = (".step", ".stp", ".iges", ".igs", ".brep", ".brp")
MESH_EXT = (".stl", ".msh", ".vtk")
AXIS_NAMES = ("+x", "-x", "+y", "-y", "+z", "-z")


def _axis(name):
    name = str(name).strip().lower()
    if len(name) == 1:
        name = "+" + name
    if name not in AXIS_NAMES:
        raise ValueError(f"축 이름은 {', '.join(AXIS_NAMES)} 중 하나여야 합니다: {name}")
    v = np.zeros(3)
    v["xyz".index(name[1])] = 1.0 if name[0] == "+" else -1.0
    return v


def _rot(axis, deg):
    c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
    i, j = [(1, 2), (2, 0), (0, 1)][axis]
    R = np.eye(3)
    R[i, i], R[i, j], R[j, i], R[j, j] = c, -s, s, c
    return R


def orientation(o):
    """geometry.orientation → (R0, Rr, t).

    R0: 파일 좌표 → 해석 좌표 축 맞춤 (파일의 forward 축 → +x 하류, up 축 → +z 위)
    Rr: 추가 회전 rotate_deg [rx, ry, rz] (해석 좌표 x, y, z 축 순서, 오른손 법칙. ry > 0 = 기수 들기)
    t : 평행 이동 [m]
    """
    o = o or {}
    f, u = _axis(o.get("forward", "+x")), _axis(o.get("up", "+z"))
    if abs(f @ u) > 0.5:
        raise ValueError("orientation 의 forward 와 up 은 서로 다른(수직인) 축이어야 합니다.")
    R0 = np.array([f, np.cross(u, f), u])
    rx, ry, rz = [float(a) for a in (o.get("rotate_deg") or (0, 0, 0))]
    Rr = _rot(2, rz) @ _rot(1, ry) @ _rot(0, rx)
    return R0, Rr, np.asarray(o.get("translate") or (0, 0, 0), float)


def _affine(o, center_file, scale=1.0):
    """파일 좌표 p → 해석 좌표: Rr (R0 s p - c) + c + t  (c = 축 맞춤 뒤 형상 중심, 그 둘레로 회전)."""
    R0, Rr, t = orientation(o)
    c = R0 @ (scale * np.asarray(center_file, float))
    M = Rr @ R0 * scale
    off = -Rr @ c + c + t
    if np.allclose(M, np.eye(3)) and np.allclose(off, 0):
        return None
    return np.hstack([M, off[:, None]]).ravel().tolist()


def geometry_kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in MESH_EXT:
        return "mesh"
    return "cad"                       # STEP / IGES / BREP (그 밖의 확장자도 OCC 로 시도)


def _load_cad(g, heal, log):
    import gmsh
    # OCC 는 STEP/IGES 를 파일에 적힌 단위에서 mm 로 바꿔 읽음 → auto 는 ×0.001 로 m.
    # BREP 은 단위 정보가 없어 크기로 추정.
    auto = str(g["unit_scale"]).lower() == "auto"
    ext = os.path.splitext(g["step_file"])[1].lower()
    gmsh.option.setNumber("Geometry.OCCScaling", 0.001 if auto else float(g["unit_scale"]))
    gmsh.model.occ.importShapes(g["step_file"])
    gmsh.model.occ.synchronize()
    if auto and ext in (".brep", ".brp"):
        bb = np.array(gmsh.model.getBoundingBox(-1, -1))
        L = float((bb[3:] - bb[:3]).max()) * 1000.0
        sc = stl_unit(L)
        if sc != 0.001:
            gmsh.model.occ.dilate(gmsh.model.getEntities(3) or gmsh.model.getEntities(2), 0, 0, 0,
                                  sc * 1000, sc * 1000, sc * 1000)
            gmsh.model.occ.synchronize()
        st = g.setdefault("_state", {})
        if not st.get("unit_logged"):
            st["unit_logged"] = True
            log(f"  [단위] BREP 파일에는 단위 정보가 없습니다. 최대 치수 {L:.4g} → {'mm' if sc < 1 else 'm'} 로 가정")
    if heal:
        gmsh.model.occ.healShapes()
        gmsh.model.occ.synchronize()
    if not gmsh.model.getEntities(2):
        raise ValueError("형상 파일에 면(surface)이 없습니다.")
    bb = np.array(gmsh.model.getBoundingBox(-1, -1))
    A = _affine(g.get("orientation"), (bb[:3] + bb[3:]) / 2)
    if A is not None:
        vols = gmsh.model.getEntities(3)
        free = [(2, s) for _, s in gmsh.model.getEntities(2)
                if len(gmsh.model.getAdjacencies(2, s)[0]) == 0]
        gmsh.model.occ.affineTransform(vols + free, A)
        gmsh.model.occ.synchronize()
    vols = gmsh.model.getEntities(3)
    if g["fuse"] and len(vols) > 1:
        gmsh.model.occ.fuse(vols[:1], vols[1:])
        gmsh.model.occ.synchronize()


def stl_unit(L):
    """단위 정보가 없는 메시 파일: 최대 치수 수치로 단위 추정."""
    return 0.001 if L > 20.0 else 1.0


def _load_mesh(g, log, remesh):
    import gmsh
    gmsh.merge(g["step_file"])
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    if len(tags) == 0:
        raise ValueError("메시 파일에 절점이 없습니다.")
    xyz = xyz.reshape(-1, 3)
    lo, hi = xyz.min(0), xyz.max(0)
    if str(g["unit_scale"]).lower() == "auto":
        sc = stl_unit(float((hi - lo).max()))
        st = g.setdefault("_state", {})
        if not st.get("unit_logged"):
            st["unit_logged"] = True
            log(f"  [단위] {os.path.splitext(g['step_file'])[1]} 파일에는 단위 정보가 없습니다. "
            f"최대 치수 {float((hi - lo).max()):.4g} → {'mm' if sc < 1 else 'm'} 로 가정 (다르면 unit_scale 지정)")
    else:
        sc = float(g["unit_scale"])
    A = _affine(g.get("orientation"), (lo + hi) / 2, sc) or \
        np.hstack([np.eye(3) * sc, np.zeros((3, 1))]).ravel().tolist()
    gmsh.model.mesh.affineTransform(A)
    gmsh.model.mesh.removeDuplicateNodes()
    if remesh:     # 면 분류 → 매개변수화된 면 → 새 삼각형 메시 (gmsh 튜토리얼 t13 방식)
        angle, boundary = remesh
        gmsh.model.mesh.classifySurfaces(np.radians(angle), boundary, True, np.pi)
        gmsh.model.mesh.createGeometry()
        gmsh.model.geo.synchronize()
        # 원래 STL 절점 간격이 새 메시 크기를 묶지 않게
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)


def _gmsh_mesh(g, scale, heal, algorithm=6, log=print, remesh=(40, True)):
    """scale: 모든 요소 크기에 곱하는 배율(패널 수 조절용)."""
    import gmsh
    m = g["mesh"]
    try:   # interruptible=False: 메인 스레드가 아닌 곳(GUI 작업 스레드)에서도 동작
        gmsh.initialize(readConfigFiles=False, interruptible=False)
    except TypeError:
        gmsh.initialize(readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("shape")
        kind = geometry_kind(g["step_file"])
        if kind == "cad":
            _load_cad(g, heal, log)
        else:
            _load_mesh(g, log, remesh)
        lo = np.array(gmsh.model.getBoundingBox(-1, -1))
        dims = np.sort(lo[3:] - lo[:3])
        ref = float(dims[1]) if dims[1] > 1e-3 * dims[2] else float(dims[2])   # 중간 크기 치수
        smin = (m["size_min"] or 0.004 * ref) * scale
        smax = (m["size_max"] or 0.05 * ref) * scale
        gmsh.option.setNumber("Mesh.MeshSizeMin", smin)
        gmsh.option.setNumber("Mesh.MeshSizeMax", smax)
        cp = int(round(m["curvature_points"] / scale)) if m["curvature_points"] else 0
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", max(cp, 6) if cp else 0)
        gmsh.option.setNumber("Mesh.Algorithm", algorithm)
        if kind == "cad" or remesh:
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
        if not tris:
            raise ValueError("삼각형 요소가 만들어지지 않았습니다.")
        return nodes, np.concatenate(tris), np.concatenate(face), (smin, smax)
    finally:
        gmsh.finalize()


def _mesh_with_fallback(g, scale, log):
    """메시 생성이 실패하면 알고리즘/형상 치유/합치기 옵션을 바꿔 다시 시도."""
    if geometry_kind(g["step_file"]) == "mesh":
        # 면 분류 각/경계 포함 여부에 따라 성공 여부가 달라서 몇 가지를 시도, 안 되면 원래 삼각형 사용
        tries = [dict(remesh=r) for r in ((40, True), (60, False), (40, False), (90, False))] + \
                [dict(remesh=False)]
    else:
        h = g["heal"]
        tries = [dict(heal=h, algorithm=6), dict(heal=h, algorithm=1), dict(heal=not h, algorithm=6),
                 dict(heal=not h, algorithm=1), dict(heal=True, algorithm=6, fuse=False)]
    err = None
    st = g.setdefault("_state", {})
    start = st.get("try", 0)              # 앞에서 성공한 방법부터 (패널 수 조절 반복 때)
    for k, t0 in enumerate(tries[start:], start):
        t = dict(t0)
        gg = dict(g, fuse=t.pop("fuse", g["fuse"]))
        try:
            out = _gmsh_mesh(gg, scale, t.pop("heal", False), t.pop("algorithm", 6), log, **t)
            st["try"] = k
            if gg["fuse"] != g["fuse"]:
                log("  [주의] 솔리드 합치기(fuse)에 실패해 합치지 않고 메시를 만들었습니다. 겹친 부분의 내부 면이 남을 수 있습니다.")
            if t0.get("remesh", True) is False:
                log("  [주의] 메시 파일을 gmsh 로 다시 나누지 못해 원래 삼각형을 씁니다 "
                    "(패널이 많으면 정점 군집화로 줄임, ROI mesh_size 는 무시됨).")
            return out + (t0.get("remesh", True) is False,)
        except Exception as e:     # gmsh는 일반 Exception을 던짐
            err = e
            log(f"  메시 생성 실패({t0}): {str(e)[:80]} → 다른 설정으로 재시도")
    raise RuntimeError(f"표면 메시 생성 실패: {err}")


def cluster_decimate(nodes, tris, face, h):
    """정점 군집화로 삼각형 수 줄이기: 크기 h 격자 칸마다 정점 하나로 합침."""
    key = np.floor((nodes - nodes.min(0)) / h).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    cnt = np.bincount(inv)
    new = np.zeros((len(cnt), 3))
    np.add.at(new, inv, nodes)
    new /= cnt[:, None]
    t = inv[tris]
    ok = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    t, f = t[ok], face[ok]
    _, idx, c = np.unique(np.sort(t, 1), axis=0, return_inverse=True, return_counts=True)
    keep = c[idx.ravel()] == 1                 # 겹쳐 접힌 삼각형 쌍은 모두 제거
    return new, t[keep], f[keep]


def _decimate_to(nodes, tris, face, limit, log):
    v = nodes[tris]
    A = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1).sum()
    h = np.sqrt(A / (0.5 * limit))
    for _ in range(12):
        n2, t2, f2 = cluster_decimate(nodes, tris, face, h)
        if len(t2) <= limit:
            log(f"  삼각형 {len(tris)}개 → 정점 군집화(격자 {h:.3g} m)로 {len(t2)}개")
            return n2, t2, f2
        h *= np.sqrt(len(t2) / limit) * 1.05
    return n2, t2, f2


def _build(g, log):
    limit = g["mesh"]["max_panels"]
    scale = 1.0
    for attempt in range(8):
        nodes, tris, face, sizes, raw = _mesh_with_fallback(g, scale, log)
        n = len(tris)
        if raw and n > limit:              # 원래 삼각형: 다시 나누는 대신 군집화로 줄임
            nodes, tris, face = _decimate_to(nodes, tris, face, limit, log)
            break
        if n <= limit or raw:
            break
        if attempt == 7:
            raise RuntimeError(f"요소 크기를 키워도 패널 수({n})가 max_panels({limit})보다 많습니다. "
                               "mesh.size_max 를 키우거나 curvature_points 를 줄이세요.")
        f = np.sqrt(n / limit) * 1.05
        scale *= f
        log(f"  패널 {n}개 > max_panels {limit} → 모든 요소 크기 ×{scale:.2f} 로 다시 생성")
    mesh = SurfaceMesh(nodes, tris, face)
    mesh.mesh_size = sizes
    mesh.mesh_scale = scale
    return mesh


def drop_slivers(mesh, log=print, frac=1e-5):
    """CAD 변환에서 생긴 아주 작은 떨어진 조각(뾰족한 끝의 찌꺼기 삼각형 등) 제거."""
    a = np.bincount(mesh.component, weights=mesh.area, minlength=mesh.n_components)
    bad = a < frac * a.sum()
    if not bad.any():
        return mesh
    keep = ~bad[mesh.component]
    log(f"  아주 작은 떨어진 조각 {bad.sum()}개 (패널 {(~keep).sum()}개) 제거")
    m = SurfaceMesh(mesh.nodes, mesh.tris[keep], mesh.face[keep])
    m.mesh_size, m.mesh_scale = mesh.mesh_size, mesh.mesh_scale
    return m


def load_step(geom_cfg, log=print, refine=()):
    """설정의 geometry 항목으로 형상 파일(STEP/IGES/BREP/STL)을 읽어 SurfaceMesh를 만듭니다.

    refine: mesh_size 가 있는 영역 리스트(ROI 또는 geometry.mesh.refine)
    패널 수가 max_panels를 넘으면 모든 크기를 같은 비율로 키워 다시 생성합니다.
    닫히지 않은(열린 모서리가 있는) CAD 형상은 형상 치유(heal)로 한 번 더 시도해 나은 쪽을 씁니다.
    """
    g = dict(geom_cfg)
    g["_state"] = {}
    if not os.path.exists(g["step_file"]):
        raise FileNotFoundError(f"형상 파일이 없습니다: {g['step_file']}")
    g["_refine"] = [r for r in list(refine) + list(geom_cfg["mesh"].get("refine") or [])
                    if r.get("mesh_size")]
    mesh = _build(g, log)
    mesh = drop_slivers(mesh, log)
    if mesh.open_edges and not g["heal"] and geometry_kind(g["step_file"]) == "cad":
        log(f"  열린 모서리 {mesh.open_edges}개 → 형상 치유(heal)로 다시 시도")
        try:
            m2 = drop_slivers(_build(dict(g, heal=True), log), log)
            if m2.open_edges < mesh.open_edges:
                log(f"  형상 치유 결과 사용 (열린 모서리 {m2.open_edges}개)")
                mesh = m2
        except Exception as e:
            log(f"  형상 치유 실패: {e}")
    L = mesh.length
    if L < 1e-3 or L > 1e4:
        log(f"  [주의] 형상 크기 {L:.4g} m: 단위가 맞는지 확인하세요 (geometry.unit_scale).")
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
