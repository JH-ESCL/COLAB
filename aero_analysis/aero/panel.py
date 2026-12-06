"""3차원 소스-더블릿 패널법 (Morino/Dirichlet 정식화, 상수 강도 삼각형 패널).

비점성·비압축 퍼텐셜 유동을 풀고 압축성은 Karman-Tsien 또는 Prandtl-Glauert로 보정합니다.
뒷전(날카로운 모서리)에서 Kutta 조건을 걸고 자유류 방향으로 곧은 후류를 붙여 양력을 만듭니다.

내부 퍼텐셜 = 0 조건:   Σ_j μ_j Ω_ij + Σ_w μ_w Ω_iw = Σ_j σ_j S_ij ,  σ_j = -V̂·n_j
  Ω  : 패널이 점에 대해 이루는 부호 있는 입체각 (바깥 법선 쪽에서 볼 때 +)
  S  : ∫ 1/r dS
표면 바깥 퍼텐셜 = μ 이므로 표면 속도 = V̂_t + ∇_s μ.
"""
import numpy as np
import scipy.linalg as sla


# ------------------------------------------------------------ 영향 함수
def _solid_angle(a, b, c):
    """점 → 꼭짓점 벡터 a,b,c (…,3). 반시계 삼각형을 법선 쪽에서 보면 +."""
    la, lb, lc = (np.linalg.norm(x, axis=-1) for x in (a, b, c))
    num = np.einsum("...k,...k->...", a, np.cross(b, c))
    den = (la * lb * lc + np.einsum("...k,...k->...", a, b) * lc
           + np.einsum("...k,...k->...", a, c) * lb + np.einsum("...k,...k->...", b, c) * la)
    return -2.0 * np.arctan2(num, den), (la, lb, lc)


def influence(points, verts, normals, want_source=True):
    """points (m,3), verts (N,3,3) → Ω (m,N), S (m,N)."""
    P = points[:, None, :]
    a, b, c = verts[None, :, 0] - P, verts[None, :, 1] - P, verts[None, :, 2] - P
    om, (la, lb, lc) = _solid_angle(a, b, c)
    if not want_source:
        return om, None
    z = -np.einsum("mnk,nk->mn", a, normals)          # (P - v0)·n
    S = -z * om
    for (q0, r0), (q1, r1), v0, v1 in (((a, la), (b, lb), 0, 1),
                                       ((b, lb), (c, lc), 1, 2),
                                       ((c, lc), (a, la), 2, 0)):
        t = verts[:, v1] - verts[:, v0]
        d = np.linalg.norm(t, axis=1)
        m_out = np.cross(t, normals) / d[:, None]       # 바깥쪽 모서리 법선(면 안)
        h = np.einsum("mnk,nk->mn", q0, m_out)
        s = r0 + r1
        L = np.log((s + d + 1e-300) / np.maximum(s - d, 1e-14 * d))
        S += h * L
    return om, S


def _chunks(m, N, budget=2.0e6):
    step = max(1, int(budget // max(N, 1)))
    for i in range(0, m, step):
        yield slice(i, min(m, i + step))


# ------------------------------------------------------------ 뒷전 / 후류
def find_trailing_edges(mesh, cfg):
    """날카로운 모서리 중 하류를 향한 것을 뒷전으로 고릅니다 (기체 x축 = 하류)."""
    a = cfg["analysis"]
    if not a["lifting"] or (isinstance(a["lifting"], str) and a["lifting"].lower() not in ("auto", "true")):
        return np.zeros((0, 2), np.int64), np.zeros((0, 2), np.int64)
    t1, t2 = mesh.edge_tris[:, 0], mesh.edge_tris[:, 1]
    n1, n2 = mesh.normal[t1], mesh.normal[t2]
    cos_lim = -np.cos(np.radians(a["te_max_wedge_deg"]))
    sharp = np.einsum("ij,ij->i", n1, n2) < cos_lim
    xdir = np.array([1.0, 0.0, 0.0])
    p0, p1 = mesh.nodes[mesh.edge_nodes[:, 0]], mesh.nodes[mesh.edge_nodes[:, 1]]
    tdir = (p1 - p0) / np.linalg.norm(p1 - p0, axis=1)[:, None]
    bis = n1 + n2
    # 모서리가 쐐기 안쪽에서 바깥(하류)으로 열리는지: 두 패널 중심이 모서리보다 상류
    mid = 0.5 * (p0 + p1)
    up = ((mesh.centroid[t1] - mid) @ xdir < 0) & ((mesh.centroid[t2] - mid) @ xdir < 0)
    ok = sharp & up & (bis @ xdir > -1e-9) & (np.abs(tdir @ xdir) < 0.9)
    if a["te_region"]:
        inbox = np.zeros(len(ok), bool)
        for box in a["te_region"]:
            lo, hi = np.asarray(box["min"], float), np.asarray(box["max"], float)
            inbox |= np.all((mid >= lo) & (mid <= hi), axis=1)
        ok &= inbox
    return mesh.edge_nodes[ok], mesh.edge_tris[ok]


def _ray_hit(mesh, origin, direction, skip):
    """origin 에서 direction 으로 쏜 반직선이 처음 만나는 패널까지 거리 (없으면 inf)."""
    v0, v1, v2 = mesh.verts[:, 0], mesh.verts[:, 1], mesh.verts[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    p = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-14
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    t0 = origin - v0
    u = np.einsum("ij,ij->i", t0, p) * inv
    q = np.cross(t0, e1)
    v = (q @ direction) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9 * mesh.length)
    hit[skip] = False
    return t[hit].min() if hit.any() else np.inf


def junction_edges(mesh, te_nodes):
    """뒷전 사슬의 끝 모서리 중 하류에 다른 표면(동체 등)이 이어지는 것 = 접합부 뒷전.

    이 모서리에서 후류를 내보내면 후류 가장자리 와류가 동체 표면을 따라 붙어 흘러
    동체 패널에 비물리적인 큰 흡입(Cp ≪ -1)이 생깁니다.
    """
    if len(te_nodes) == 0:
        return np.zeros(0, bool)
    cnt = np.bincount(te_nodes.ravel(), minlength=len(mesh.nodes))
    import scipy.sparse as sp
    T = sp.csr_matrix((np.ones(3 * mesh.n), (mesh.tris.ravel(), np.repeat(np.arange(mesh.n), 3))),
                      shape=(len(mesh.nodes), mesh.n)).tocsr()
    out = np.zeros(len(te_nodes), bool)
    for k, (a, b) in enumerate(te_nodes):
        for J in (a, b):
            if cnt[J] != 1:
                continue
            adj = T[J].indices
            if np.any(mesh.centroid[adj, 0] > mesh.nodes[J, 0] + 0.25 * mesh.size):
                out[k] = True                       # 하류에 표면이 이어짐 → 접합부
    return out


def _upper_lower(mesh, A, B, tris, wdir):
    nw = np.cross(B - A, wdir)
    nw /= np.linalg.norm(nw, axis=1)[:, None]
    up_first = np.einsum("ij,ij->i", mesh.normal[tris[:, 0]], nw) > 0
    upper = np.where(up_first, tris[:, 0], tris[:, 1])
    lower = np.where(up_first, tris[:, 1], tris[:, 0])
    return nw, upper, lower


def wake_panels(mesh, A, B, tris, wdir, length):
    """뒷전 선분(A→B)마다 wdir 방향 사각 후류(삼각형 2개). 반환: verts (2K,3,3), 법선, 상/하 패널."""
    a2, b2 = A + length * wdir, B + length * wdir
    nw, upper, lower = _upper_lower(mesh, A, B, tris, wdir)
    verts = np.concatenate([np.stack([A, B, b2], 1), np.stack([A, b2, a2], 1)])
    nrm = np.concatenate([nw, nw])
    return verts, nrm, np.concatenate([upper, upper]), np.concatenate([lower, lower])


# ------------------------------------------------------------ 표면 기울기
class SurfaceGradient:
    """패널 중심값 → 접평면 최소자승 기울기 (날카로운 모서리 건너편은 제외)."""

    def __init__(self, mesh, max_angle_deg, cut_pairs=None):
        ptr, idx = mesh.vertex_neighbors()
        c, n = mesh.centroid, mesh.normal
        cosl = np.cos(np.radians(max_angle_deg))
        cut = set()
        if cut_pairs is not None:
            for i, j in cut_pairs:
                cut.add((int(i), int(j)))
                cut.add((int(j), int(i)))
        # 접평면 기저
        ref = np.where(np.abs(n[:, 0:1]) < 0.9, [[1.0, 0, 0]], [[0, 1.0, 0]])
        e1 = np.cross(n, ref)
        e1 /= np.linalg.norm(e1, axis=1)[:, None]
        e2 = np.cross(n, e1)
        rows, cols, wx, wy = [], [], [], []
        for i in range(mesh.n):
            nb = idx[ptr[i]:ptr[i + 1]]
            nb = nb[n[nb] @ n[i] > cosl]
            if cut:
                nb = np.array([j for j in nb if (i, j) not in cut], np.int64)
            if len(nb) < 2:
                continue
            d = c[nb] - c[i]
            X = np.stack([d @ e1[i], d @ e2[i]], 1)
            w = 1.0 / np.maximum(np.linalg.norm(d, axis=1), 1e-30)
            Xw = X * w[:, None]
            G = np.linalg.pinv(Xw.T @ Xw) @ (Xw.T * w)          # (2, k)
            gx = G[0][:, None] * e1[i] + G[1][:, None] * e2[i]  # (k,3)
            rows.append(np.full(len(nb), i))
            cols.append(nb)
            wx.append(gx)
        self.rows = np.concatenate(rows)
        self.cols = np.concatenate(cols)
        self.w = np.concatenate(wx)
        self.n = mesh.n

    def __call__(self, f):
        df = (f[self.cols] - f[self.rows])[:, None] * self.w
        g = np.zeros((self.n, 3))
        np.add.at(g, self.rows, df)
        return g


# ------------------------------------------------------------ 솔버
class PanelSolver:
    def __init__(self, mesh, cfg, log=print):
        self.mesh, self.cfg, self.log = mesh, cfg, log
        N = mesh.n
        from ._kernels import HAVE_NUMBA, surface_matrices
        log(f"  영향계수 행렬 계산 ({N}×{N}, {'numba' if HAVE_NUMBA else 'numpy'}, "
            f"메모리 ~{8 * N * N / 2**20:.0f} MB) ...")
        A, Bn = surface_matrices(mesh.centroid, mesh.verts, mesh.normal, influence, _chunks)
        self.ground = ground_z(cfg, mesh)
        if self.ground is not None:
            # 지면 = 거울면 (영상법, 지면이 자유류와 같은 속도로 움직이는 조건)
            log(f"  지면 효과: z = {self.ground:g} m 에 거울상 물체 추가")
            Ai, Bi = surface_matrices(self.mirror(mesh.centroid), mesh.verts, mesh.normal, influence,
                                      _chunks, self_diag=False)
            A += Ai
            Bn += Bi
            del Ai
        self.A, self.Bn = A, Bn
        self.te_nodes, self.te_tris = find_trailing_edges(mesh, cfg)
        log(f"  뒷전 모서리 {len(self.te_nodes)}개" +
            ("" if len(self.te_nodes) or not cfg["analysis"]["lifting"]
             else "  (날카로운 뒷전이 없어 비양력 해석이 됩니다)"))
        self.grad = SurfaceGradient(mesh, cfg["analysis"]["gradient_max_angle_deg"],
                                    self.te_tris)
        # 접합부 처리: 동체에 닿은 뒷전 모서리는 Kutta 조건에서 제외 (junction: trim)
        if len(self.te_nodes) and cfg["analysis"].get("junction", "trim") == "trim":
            for _ in range(int(cfg["analysis"].get("junction_trim_edges", 1))):
                j = junction_edges(mesh, self.te_nodes)
                if not j.any():
                    break
                log(f"  날개-동체 접합부 뒷전 {j.sum()}개 제외 (후류 와류가 동체 표면에 붙지 않도록)")
                self.te_nodes, self.te_tris = self.te_nodes[~j], self.te_tris[~j]
        self.wA = mesh.nodes[self.te_nodes[:, 0]]
        self.wB = mesh.nodes[self.te_nodes[:, 1]]
        self.wT = self.te_tris

    def mirror(self, P):
        Q = np.array(P, float, copy=True)
        Q[:, 2] = 2.0 * self.ground - Q[:, 2]
        return Q

    def wake_dir(self, vhat):
        mode = self.cfg["analysis"].get("wake_direction", "body")
        return np.array([1.0, 0.0, 0.0]) if mode == "body" else np.asarray(vhat, float)

    def _factor(self, wdir):
        """후류를 더한 행렬을 LU 분해 (후류 방향이 같으면 재사용)."""
        key = tuple(np.round(wdir, 12))
        if getattr(self, "_lu_key", None) == key:
            return self._lu
        m = self.mesh
        A = self.A.copy()
        if len(self.te_nodes):
            L = self.cfg["analysis"]["wake_length"] * m.length
            wv, wn, up, lo = wake_panels(m, self.wA, self.wB, self.wT, wdir, L)
            import scipy.sparse as sp
            K = len(wv)
            W = sp.csr_matrix((np.r_[np.ones(K), -np.ones(K)],
                               (np.r_[np.arange(K), np.arange(K)], np.r_[up, lo])),
                              shape=(K, m.n))
            for sl in _chunks(m.n, K):
                om, _ = influence(m.centroid[sl], wv, wn, want_source=False)
                if self.ground is not None:
                    om += influence(self.mirror(m.centroid[sl]), wv, wn, want_source=False)[0]
                A[sl] += (W.T @ om.T).T       # μ_w = μ_upper - μ_lower
        self._lu = sla.lu_factor(A, overwrite_a=True, check_finite=False)
        self._lu_key = key
        return self._lu

    def solve(self, vhat):
        """단위 자유류 vhat에 대한 표면 속도(무차원)와 비압축 Cp."""
        m = self.mesh
        if self.ground is not None and abs(vhat[2]) > 1e-9:
            raise ValueError("지면 효과(ground)는 자유류가 지면과 평행할 때(α = 0)만 쓸 수 있습니다. "
                             "자동차 자세(피치)는 STEP 형상을 돌려서 넣어 주세요.")
        wdir = self.wake_dir(vhat)
        lu = self._factor(wdir)
        rhs = -self.Bn @ vhat                     # Σ S_ij σ_j,  σ = -V̂·n
        mu = sla.lu_solve(lu, rhs, check_finite=False)
        self.last_mu, self.last_vhat, self.last_wdir = mu, vhat, wdir
        vt = vhat - np.outer(m.normal @ vhat, np.ones(3)) * m.normal
        V = vt + self.grad(mu)
        V -= np.einsum("ij,ij->i", V, m.normal)[:, None] * m.normal
        cp0 = 1.0 - np.einsum("ij,ij->i", V, V)
        return V, cp0, mu


def trefftz(mesh, A3, B3, tris, mu, vhat, wdir=None):
    """Trefftz 평면 유도항력·양력 (면적 단위: D_i/q, L/q).

    후류 단면(후류 방향에 수직한 평면)의 2차원 더블릿 선분 μ_k 로부터
      D_i/q = -Σ μ_k (∇φ·n_k) Δs_k ,   L/q = 2 Σ μ_k (n_k·e_L) Δs_k
    """
    if len(A3) == 0:
        return 0.0, 0.0
    wdir = vhat if wdir is None else wdir            # Trefftz 평면 법선 = 후류 방향
    ref = np.array([0, 0, 1.0]) if abs(wdir[2]) < 0.9 else np.array([1.0, 0, 0])
    e1 = np.cross(ref, wdir)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(wdir, e1)
    A = np.stack([A3 @ e1, A3 @ e2], 1)
    B = np.stack([B3 @ e1, B3 @ e2], 1)
    nw3, upper, lower = _upper_lower(mesh, A3, B3, tris, wdir)
    g = mu[upper] - mu[lower]
    d = B - A
    ds = np.linalg.norm(d, axis=1)
    ok = ds > 1e-12
    A, B, d, ds, g, nw3 = A[ok], B[ok], d[ok], ds[ok], g[ok], nw3[ok]
    n2 = np.stack([nw3 @ e1, nw3 @ e2], 1)
    n2 /= np.linalg.norm(n2, axis=1)[:, None]
    mid = 0.5 * (A + B)

    def theta(P, A, B):           # 선분 AB 가 점 P 에서 이루는 각 (부호 있음)
        ra, rb = A - P, B - P
        return np.arctan2(ra[..., 0] * rb[..., 1] - ra[..., 1] * rb[..., 0],
                          np.einsum("...k,...k->...", ra, rb))

    # 부호: 각 선분의 +n 쪽에서 θ>0 이 되도록
    eps = 1e-3 * ds
    sgn = np.sign(theta(mid + eps[:, None] * n2, A, B))
    sgn[sgn == 0] = 1.0

    def grad_theta(P, X):        # ∇_P arg(X - P)
        r = X[None, :, :] - P[:, None, :]
        r2 = np.einsum("ijk,ijk->ij", r, r) + 1e-30
        return np.stack([r[..., 1], -r[..., 0]], -1) / r2[..., None]

    # θ = arg(B-P) - arg(A-P) (반시계) ;  φ = μ/(2π) · sgn · θ
    G = grad_theta(mid, B) - grad_theta(mid, A)                    # (i, k, 2)
    vel = np.einsum("ikc,k->ic", G, g * sgn) / (2 * np.pi)
    wn = np.einsum("ic,ic->i", vel, n2)
    Di = -np.sum(g * wn * ds)
    a_ = np.arctan2(vhat[2], vhat[0])
    eL = np.array([-np.sin(a_), 0.0, np.cos(a_)])
    nL = n2 @ np.array([eL @ e1, eL @ e2])
    L = 2.0 * np.sum(g * nL * ds)
    return float(Di), float(L)


def ground_z(cfg, mesh=None):
    """analysis.ground 설정 → 지면 z [m] 또는 None.  z: auto 이면 형상 최저점 바로 아래."""
    g = cfg["analysis"].get("ground") or {}
    if not g.get("enabled"):
        return None
    z = g.get("z", "auto")
    if isinstance(z, str) and z.lower() == "contact":
        if mesh is None:
            raise ValueError("ground.z = contact 는 메시가 있어야 정할 수 있습니다.")
        return float(mesh.nodes[:, 2].min())
    if isinstance(z, str) and z.lower() == "auto":
        if mesh is None:
            raise ValueError("ground.z = auto 는 메시가 있어야 정할 수 있습니다.")
        from .auto import auto_ground_z
        return auto_ground_z(mesh)
    return float(z)


def compressibility(cp0, M, gamma, mode):
    """비압축 Cp → 압축성 보정 Cp (정체점 Cp 이하로 제한)."""
    if M <= 1e-6 or mode == "none":
        return cp0.copy()
    beta = np.sqrt(max(1.0 - M * M, 1e-6))
    if mode == "prandtl-glauert":
        cp = cp0 / beta
    else:   # Karman-Tsien
        cp = cp0 / (beta + M * M / (1.0 + beta) * cp0 / 2.0)
    cp_stag = 2.0 / (gamma * M * M) * ((1 + 0.5 * (gamma - 1) * M * M) ** (gamma / (gamma - 1)) - 1)
    return np.minimum(cp, cp_stag)


def cp_critical(M, gamma=1.4):
    if M <= 1e-6:
        return -np.inf
    g = gamma
    return 2.0 / (g * M * M) * (((2 + (g - 1) * M * M) / (g + 1)) ** (g / (g - 1)) - 1)
