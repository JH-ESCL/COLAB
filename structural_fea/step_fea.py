#!/usr/bin/env python3
"""STEP 파일 3D 구조해석 (선형 정적, 2차 사면체 요소) + matplotlib 3D 결과 그림.

사용법
  1) 면 번호 확인:   python step_fea.py bracket.step --faces
  2) 해석 + 그림:    python step_fea.py bracket.step -c loads.json
     (--show 를 붙이면 그림 창을 띄워 마우스로 돌려 볼 수 있습니다)

단위: STEP 좌표 mm, 힘 N, 응력 MPa (E 도 MPa), 밀도 t/mm³, 중력가속도 mm/s².
하중 조건은 JSON 파일로 입력합니다 (example_loads.json 참고).
"""
import argparse, json, os, sys, time
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

class FEAError(Exception):
    """사용자에게 보여 줄 해석 오류 (지지 부족, 선택 결과 없음 등)."""


# ============================================================================ 1. STEP 읽기 + 요소 분할
EDGES = [(0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3)]          # 내부 2차 절점 순서 (4~9)
EIDX = {e: 4 + k for k, e in enumerate(EDGES)}
EIDX.update({(b, a): v for (a, b), v in list(EIDX.items())})
TFACES = [(0, 1, 2, 3), (0, 1, 3, 2), (0, 2, 3, 1), (1, 2, 3, 0)]   # (면 꼭짓점 3개, 반대 꼭짓점)


def load_step(path, size=None, verbose=True):
    import gmsh
    gmsh.initialize(interruptible=False); gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    gmsh.model.add("m")
    gmsh.model.occ.importShapes(path)
    gmsh.model.occ.synchronize()
    vols = gmsh.model.getEntities(3)
    if not vols:
        gmsh.finalize(); raise FEAError("STEP 파일에 솔리드(체적)가 없습니다. 면만 있는 모델은 해석할 수 없습니다.")
    if len(vols) > 1:                       # 여러 부품: 접촉면을 공유하도록 합침 (접착 가정)
        gmsh.model.occ.fragment(vols[:1], vols[1:]); gmsh.model.occ.synchronize()
    bb = np.array(gmsh.model.getBoundingBox(-1, -1)); diag = np.linalg.norm(bb[3:] - bb[:3])
    size = size or diag / 30
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size / 2)   # 곡률 세분화 하한 (얇고 긴 필렛에서 요소 폭증 방지)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
    gmsh.option.setNumber("Mesh.ElementOrder", 2)
    gmsh.option.setNumber("Mesh.HighOrderOptimize", 1)
    t = time.time()
    gmsh.model.mesh.generate(3)
    ntag, xyz, _ = gmsh.model.mesh.getNodes()
    lut = np.zeros(int(ntag.max()) + 1, int); lut[ntag.astype(int)] = np.arange(len(ntag))
    X = xyz.reshape(-1, 3)
    tets = []
    for _, vt in gmsh.model.getEntities(3):
        types, _, nodes = gmsh.model.mesh.getElements(3, vt)
        for ty, nd in zip(types, nodes):
            if ty == 11: tets.append(lut[nd.astype(int)].reshape(-1, 10))
    tets = np.vstack(tets)
    # 경계면 삼각형 → STEP 면 번호
    face_of = {}
    for _, st in gmsh.model.getEntities(2):
        types, _, nodes = gmsh.model.mesh.getElements(2, st)
        for ty, nd in zip(types, nodes):
            if ty == 9:
                for tri in lut[nd.astype(int)].reshape(-1, 6)[:, :3]:
                    face_of[tuple(sorted(tri))] = st
    nsurf = len(gmsh.model.getEntities(2))
    gmsh.finalize()
    # 사용하지 않는 절점 제거
    used = np.unique(tets); remap = np.full(len(X), -1); remap[used] = np.arange(len(used))
    X, tets = X[used], remap[tets]
    face_of = {tuple(sorted(remap[list(k)])): v for k, v in face_of.items()}
    tets = reorder_tet10(X, tets)
    if verbose:
        print(f"[요소 분할] 2차 사면체 {len(tets):,}개, 절점 {len(X):,}개, 자유도 {3*len(X):,}개, "
              f"요소 크기 {size:.2f} mm, 체적 {len(vols)}개, 면 {nsurf}개 ({time.time()-t:.1f}s)")
    return X, tets, face_of, size


def reorder_tet10(X, T):
    """2차 절점을 EDGES 순서로 정렬 (gmsh 순서에 의존하지 않도록 기하로 판별)."""
    mids = X[T[:, 4:]]                                              # (ne, 6, 3)
    cand = np.stack([(X[T[:, a]] + X[T[:, b]]) / 2 for a, b in EDGES], 1)
    d = np.linalg.norm(mids[:, :, None, :] - cand[:, None, :, :], axis=3)   # (ne, mid, edge)
    which = d.argmin(1)                                             # 각 모서리에 가장 가까운 2차 절점
    out = T.copy(); out[:, 4:] = np.take_along_axis(T[:, 4:], which, 1)
    return out


def boundary(X, T, face_of):
    """경계 삼각형 (꼭짓점 3 + 변 중앙 3, 바깥 방향으로 정렬)과 STEP 면 번호."""
    keys, tri6, opp, el = [], [], [], []
    for a, b, c, o in TFACES:
        keys.append(np.sort(T[:, [a, b, c]], 1))
        tri6.append(np.c_[T[:, [a, b, c]], T[:, EIDX[(a, b)]], T[:, EIDX[(b, c)]], T[:, EIDX[(c, a)]]])
        opp.append(T[:, o])
    keys, tri6, opp = np.vstack(keys), np.vstack(tri6), np.concatenate(opp)
    _, inv, cnt = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    m = cnt[inv.ravel()] == 1
    tri6, opp, keys = tri6[m], opp[m], keys[m]
    p0, p1, p2 = X[tri6[:, 0]], X[tri6[:, 1]], X[tri6[:, 2]]
    n = np.cross(p1 - p0, p2 - p0)
    flip = np.einsum("ij,ij->i", n, X[opp] - p0) > 0
    tri6[flip] = tri6[flip][:, [0, 2, 1, 5, 4, 3]]; n[flip] *= -1
    area = np.linalg.norm(n, axis=1) / 2
    fid = np.array([face_of.get(tuple(k), 0) for k in keys])
    return dict(tri=tri6, n=n / (2 * area[:, None]), area=area, cen=(p0 + p1 + p2) / 3, fid=fid)


# ============================================================================ 2. 강성행렬
GPTS = np.array([[0.1381966011250105, 0.1381966011250105, 0.1381966011250105],
                 [0.5854101966249685, 0.1381966011250105, 0.1381966011250105],
                 [0.1381966011250105, 0.5854101966249685, 0.1381966011250105],
                 [0.1381966011250105, 0.1381966011250105, 0.5854101966249685]])
GW = 1 / 24


def dN_nat(xi):
    L = np.array([1 - xi.sum(), *xi]); dL = np.array([[-1, -1, -1], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    d = np.zeros((10, 3))
    for i in range(4):
        d[i] = (4 * L[i] - 1) * dL[i]
    for k, (a, b) in enumerate(EDGES):
        d[4 + k] = 4 * (L[a] * dL[b] + L[b] * dL[a])
    return d


def Dmat(E, nu):
    lam = E * nu / ((1 + nu) * (1 - 2 * nu)); mu = E / (2 * (1 + nu))
    D = np.zeros((6, 6)); D[:3, :3] = lam; D[[0, 1, 2], [0, 1, 2]] += 2 * mu; D[3, 3] = D[4, 4] = D[5, 5] = mu
    return D


def Bmat(Xe, xi):
    """Xe: (ne,10,3) → B (ne,6,30), detJ (ne,)."""
    dn = dN_nat(xi)
    J = np.einsum("eni,nj->eij", Xe, dn)
    det = np.linalg.det(J)
    dx = np.einsum("nj,ejk->enk", dn, np.linalg.inv(J))           # (ne,10,3)
    ne = len(Xe); B = np.zeros((ne, 6, 30))
    B[:, 0, 0::3] = dx[:, :, 0]; B[:, 1, 1::3] = dx[:, :, 1]; B[:, 2, 2::3] = dx[:, :, 2]
    B[:, 3, 0::3] = dx[:, :, 1]; B[:, 3, 1::3] = dx[:, :, 0]
    B[:, 4, 1::3] = dx[:, :, 2]; B[:, 4, 2::3] = dx[:, :, 1]
    B[:, 5, 0::3] = dx[:, :, 2]; B[:, 5, 2::3] = dx[:, :, 0]
    return B, det


def assemble(X, T, D, chunk=4000):
    nd = 3 * len(X); K = sp.csr_matrix((nd, nd))
    vol = np.zeros(len(T))
    for s in range(0, len(T), chunk):
        Te = T[s:s + chunk]; Xe = X[Te]
        Ke = np.zeros((len(Te), 30, 30))
        for xi in GPTS:
            B, det = Bmat(Xe, xi)
            if (det <= 0).any():
                det = np.abs(det)
            Ke += np.einsum("eki,kl,elj->eij", B, D, B) * (GW * det)[:, None, None]
            vol[s:s + chunk] += GW * det
        dof = (3 * Te[:, :, None] + np.arange(3)).reshape(-1, 30).astype(np.int64)
        r = np.repeat(dof, 30, axis=1).ravel(); c = np.tile(dof, (1, 30)).ravel()
        K = K + sp.csr_matrix((Ke.ravel(), (r, c)), shape=(nd, nd))
    return K, vol


# ============================================================================ 3. 하중·경계조건
AX = {"x": 0, "y": 1, "z": 2}


def select(bd, X, sel, tol):
    """선택자 → 경계 삼각형 마스크. {"faces":[번호]}, {"plane":["x",값]}, {"box":[x0,y0,z0,x1,y1,z1]}."""
    tri = bd["tri"]
    if "faces" in sel:
        m = np.isin(bd["fid"], sel["faces"])
    elif "plane" in sel:
        a, v = AX[sel["plane"][0].lower()], float(sel["plane"][1])
        m = np.all(np.abs(X[tri][:, :, a] - v) < tol, axis=1)
    elif "box" in sel:
        b = np.array(sel["box"], float); P = X[tri]
        m = np.all((P >= b[:3] - tol) & (P <= b[3:] + tol), axis=(1, 2))
    else:
        raise ValueError(f"알 수 없는 선택자: {sel}")
    return m


def build_loads(cfg, X, T, bd, vol, tol):
    nd = 3 * len(X); F = np.zeros(nd); fixed = np.zeros(nd, bool)
    sup_info, load_info = [], []
    for s in cfg.get("supports", []):
        m = select(bd, X, s["select"], tol)
        if not m.any(): raise FEAError(f"지지 '{s.get('name','')}' 선택 결과가 비었습니다: {s['select']}")
        nodes = np.unique(bd["tri"][m])
        for d in s.get("fix", ["x", "y", "z"]):
            fixed[3 * nodes + AX[d]] = True
        sup_info.append(dict(name=s.get("name", "지지"), mask=m, nodes=nodes, area=bd["area"][m].sum()))
    for L in cfg.get("loads", []):
        m = select(bd, X, L["select"], tol)
        if not m.any(): raise FEAError(f"하중 '{L.get('name','')}' 선택 결과가 비었습니다: {L['select']}")
        A = bd["area"][m]; mids = bd["tri"][m][:, 3:]
        if "force" in L or "moment" in L:                   # 총 힘 (N) 을 면적에 고르게 분포
            Fv = np.asarray(L.get("force", [0, 0, 0]), float)
            t = np.tile(Fv / A.sum(), (m.sum(), 1))
            if "moment" in L:                               # 모멘트 (N·mm): 면 도심 기준 선형 분포 표면력
                c = (bd["cen"][m] * A[:, None]).sum(0) / A.sum()
                Mv = np.asarray(L["moment"], float)
                if "about" in L:                            # 다른 점 기준 모멘트 → 도심 기준으로 옮김
                    Mv = Mv + np.cross(np.asarray(L["about"], float) - c, Fv)
                rho = bd["cen"][m] - c
                J = (A * (rho ** 2).sum(1)).sum() * np.eye(3) - (A[:, None, None] * rho[:, :, None] * rho[:, None, :]).sum(0)
                if np.linalg.cond(J) > 1e12:
                    raise FEAError(f"하중 '{L.get('name','')}': 면이 선(線)에 가까워 이 방향 모멘트를 걸 수 없습니다")
                t = t + np.cross(np.linalg.solve(J, Mv), rho)
        elif "pressure" in L:                               # 압력 (MPa), + = 면을 누름
            t = -float(L["pressure"]) * bd["n"][m]
        else:
            raise ValueError("하중에는 force, moment 또는 pressure 가 필요합니다")
        # 2차 삼각형 + 균일 표면력: 꼭짓점 0, 변 중앙 절점에 각각 면적/3
        for k in range(3):
            for d in range(3):
                np.add.at(F, 3 * mids[:, k] + d, t[:, d] * A / 3)
        tot = (t * A[:, None]).sum(0)
        load_info.append(dict(name=L.get("name", "하중"), mask=m, total=tot, area=A.sum(),
                              kind="force" if ("force" in L or "moment" in L) else "pressure"))
    g = cfg.get("gravity")
    if g is not None:
        rho = float(cfg["material"]["density"])
        bf = rho * np.asarray(g, float)                     # N/mm³
        for i in range(4):
            for d in range(3): np.add.at(F, 3 * T[:, i] + d, -bf[d] * vol / 20)
        for i in range(4, 10):
            for d in range(3): np.add.at(F, 3 * T[:, i] + d, bf[d] * vol / 5)
        load_info.append(dict(name="자중", mask=None, total=bf * vol.sum(), area=0, kind="gravity"))
    return F, fixed, sup_info, load_info


# ============================================================================ 4. 풀이와 응력
def solve(K, F, fixed, X):
    """풀이 순서: pypardiso(설치 시, 가장 빠른 직접해법) → 자유도가 많으면 AMG 전처리 CG(pyamg) → scipy 직접해법."""
    free = ~fixed
    U = np.zeros_like(F)
    nfree = int(free.sum())
    try:
        try:
            import pypardiso
        except ImportError:
            pypardiso = None
        try:
            import pyamg
        except ImportError:
            pyamg = None
        if pypardiso is not None:
            U[free] = pypardiso.spsolve(K[free][:, free].tocsr(), F[free])
            print("  (직접해법 PARDISO)")
        elif pyamg is not None and nfree > 20000:
            # 고정 자유도를 단위 대각으로 남겨 절점당 3×3 블록 구조를 유지 → 블록 AMG 가 훨씬 잘 수렴
            d = np.where(fixed, 1.0, 0.0); keep = sp.diags(np.where(fixed, 0.0, 1.0))
            A = (keep @ K @ keep + sp.diags(d)).tocsr()
            b = np.where(fixed, 0.0, F)
            Xc = X - X.mean(0); n = len(X); B = np.zeros((3 * n, 6))
            B[0::3, 0] = B[1::3, 1] = B[2::3, 2] = 1                 # 강체 이동
            B[0::3, 3], B[1::3, 3] = -Xc[:, 1], Xc[:, 0]              # 강체 회전
            B[1::3, 4], B[2::3, 4] = -Xc[:, 2], Xc[:, 1]
            B[0::3, 5], B[2::3, 5] = Xc[:, 2], -Xc[:, 0]
            ml = pyamg.smoothed_aggregation_solver(sp.bsr_matrix(A, blocksize=(3, 3)), B=B, symmetry="symmetric",
                                                   strength=("symmetric", {"theta": 0.0}),
                                                   smooth=("energy", {"degree": 2}), max_coarse=1000)
            res = []
            U = ml.solve(b, tol=1e-9, accel="cg", maxiter=3000, residuals=res)
            U[fixed] = 0.0
            rel = np.linalg.norm(A @ U - b) / (np.linalg.norm(b) + 1e-30)
            print(f"  (AMG-CG 반복 {len(res)-1}회, 상대잔차 {rel:.1e})")
            if rel > 1e-6:
                raise RuntimeError("반복해법이 수렴하지 않음")
        else:
            U[free] = spla.spsolve(K[free][:, free].tocsc(), F[free])
    except FEAError:
        raise
    except Exception as e:
        raise FEAError(f"풀이 실패 ({e}). 지지조건이 강체운동을 막는지 확인하세요.")
    if not np.isfinite(U).all() or np.abs(U).max() > 1e6:
        raise FEAError("변위가 발산했습니다. 지지조건이 부족합니다 (물체가 자유롭게 움직일 수 있음).")
    return U, K @ U - F


CORNER_XI = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)


def stresses(X, T, U, D):
    """절점 평균 응력 (nn,6) 과 von Mises (nn,)."""
    Ue = U.reshape(-1, 3)[T].reshape(len(T), 30)
    acc = np.zeros((len(X), 6)); cnt = np.zeros(len(X))
    for i, xi in enumerate(CORNER_XI):
        B, _ = Bmat(X[T], xi)
        s = np.einsum("kl,elj,ej->ek", D, B, Ue)
        np.add.at(acc, T[:, i], s); np.add.at(cnt, T[:, i], 1)
    cn = cnt > 0
    S = np.zeros_like(acc); S[cn] = acc[cn] / cnt[cn, None]
    for k, (a, b) in enumerate(EDGES):                     # 변 중앙 절점 = 양 끝 평균
        S[T[:, 4 + k]] = (S[T[:, a]] + S[T[:, b]]) / 2
    sx, sy, sz, txy, tyz, tzx = S.T
    vm = np.sqrt(((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) / 2 + 3 * (txy ** 2 + tyz ** 2 + tzx ** 2))
    return S, vm


# ============================================================================ 5. matplotlib 3D 그림
def setup_mpl(show):
    import matplotlib
    if not show: matplotlib.use("Agg")
    import logging; logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    from matplotlib import font_manager
    have = {f.name for f in font_manager.fontManager.ttflist}
    for name in ["Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "WenQuanYi Zen Hei"]:
        if name in have:
            matplotlib.rcParams["font.family"] = name; break
    matplotlib.rcParams["axes.unicode_minus"] = False


def subdivide(tri6):
    """2차 삼각형 1개 → 선형 삼각형 4개 (그림을 부드럽게)."""
    a, b, c, ab, bc, ca = tri6.T
    return np.vstack([np.c_[a, ab, ca], np.c_[ab, b, bc], np.c_[ca, bc, c], np.c_[ab, bc, ca]])


def shaded(rgba, P):
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]); n /= np.linalg.norm(n, axis=1)[:, None] + 1e-30
    light = np.array([0.4, -0.5, 0.75]); light /= np.linalg.norm(light)
    k = 0.55 + 0.45 * np.abs(n @ light)
    out = rgba.copy(); out[:, :3] *= k[:, None]
    return out


def draw_surface(ax, P, tris, values=None, cmap=None, norm=None, color=(0.78, 0.78, 0.78, 1), alpha=1.0, edge=None):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    V = P[tris]
    if values is None:
        rgba = np.tile(np.array(color, float), (len(tris), 1))
    else:
        rgba = cmap(norm(values[tris].mean(1)))
    rgba = shaded(rgba, V); rgba[:, 3] = alpha
    pc = Poly3DCollection(V, facecolors=rgba, edgecolors=edge or "none", linewidths=0.15)
    ax.add_collection3d(pc)
    return pc


def frame(ax, X, elev, azim, title):
    # 축마다 실제 치수 비율 유지 (긴 보·얇은 판도 화면을 채우도록). 아주 얇은 방향은 최대 치수의 25% 로 하한
    lo, hi = X.min(0), X.max(0); c = (lo + hi) / 2; ext = hi - lo; m = ext.max()
    half = np.maximum(ext, 0.25 * m) / 2 + 0.12 * m
    ax.set_xlim(c[0] - half[0], c[0] + half[0]); ax.set_ylim(c[1] - half[1], c[1] + half[1])
    ax.set_zlim(c[2] - half[2], c[2] + half[2])
    ax.set_box_aspect(tuple(half / half.max()), zoom=1.1); ax.view_init(elev=elev, azim=azim)
    from matplotlib.ticker import MaxNLocator
    for a, h in zip((ax.xaxis, ax.yaxis, ax.zaxis), half):      # 짧은 축은 눈금 수를 줄여 글자 겹침 방지
        a.set_major_locator(MaxNLocator(max(3, int(7 * h / half.max()))))
    ax.set_xlabel("X (mm)"); ax.set_ylabel("Y (mm)"); ax.set_zlabel("Z (mm)")
    ax.set_title(title, fontsize=11)
    for a in (ax.xaxis, ax.yaxis, ax.zaxis):
        a.pane.set_alpha(0.0)


def plot_faces(X, bd, out, show):
    import matplotlib.pyplot as plt
    setup_mpl(show)
    fig = plt.figure(figsize=(13, 6.5))
    tris = subdivide(bd["tri"])
    fids = np.unique(bd["fid"])
    cmap = plt.get_cmap("tab20")
    for k, (elev, azim) in enumerate([(25, -55), (-25, 125)]):
        ax = fig.add_subplot(1, 2, k + 1, projection="3d")
        rg = np.tile(bd["fid"], 4)
        col = np.array([cmap(i % 20) for i in np.searchsorted(fids, rg)])
        from mpl_toolkits.mplot3d.art3d import Poly3DCollection
        V = X[tris]; ax.add_collection3d(Poly3DCollection(V, facecolors=shaded(col, V), edgecolors="none"))
        cam = np.array([np.cos(np.radians(elev)) * np.cos(np.radians(azim)), np.cos(np.radians(elev)) * np.sin(np.radians(azim)), np.sin(np.radians(elev))])
        for f in fids:
            m = bd["fid"] == f
            if (bd["n"][m] @ cam * bd["area"][m]).sum() <= 0: continue   # 뒤쪽 면 번호는 생략
            p = bd["cen"][m][np.argmin(np.linalg.norm(bd["cen"][m] - (bd["cen"][m] * bd["area"][m, None]).sum(0) / bd["area"][m].sum(), axis=1))]
            ax.text(*p, str(f), fontsize=8, weight="bold", ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="0.4", lw=0.5, alpha=0.85))
        frame(ax, X, elev, azim, ["앞·위에서", "뒤·아래에서"][k])
    fig.suptitle("STEP 면 번호 (하중·지지 입력 시 \"faces\": [번호] 로 사용)", fontsize=13)
    fig.tight_layout(); fig.savefig(out, dpi=150)
    if show: plt.show()
    plt.close(fig)


def plot_results(X, U, vm, bd, sup, loads, cfg, outdir, show, summary):
    import matplotlib.pyplot as plt
    from matplotlib import colors
    setup_mpl(show)
    pc = cfg.get("plot", {})
    views = pc.get("views", [[25, -55], [-20, -125]])
    Um = U.reshape(-1, 3); um = np.linalg.norm(Um, axis=1)
    diag = np.linalg.norm(X.max(0) - X.min(0))
    scale = pc.get("deform_scale", "auto")
    if scale == "auto":
        scale = 0.06 * diag / um.max() if um.max() > 0 else 0
    Xd = X + scale * Um
    tris = subdivide(bd["tri"])
    figs = []

    # (1) 모델 + 경계조건 (두 시점: 지지면이 뒤에 있어도 보이도록)
    from matplotlib.patches import Patch
    fig = plt.figure(figsize=(15, 7))
    for k, (elev, azim) in enumerate(views[:2]):
        ax = fig.add_subplot(1, 2, k + 1, projection="3d")
        draw_surface(ax, X, tris)
        for s in sup:
            draw_surface(ax, X, subdivide(bd["tri"][s["mask"]]), color=(0.15, 0.35, 0.95, 1))
        for L in loads:
            if L["mask"] is None: continue
            draw_surface(ax, X, subdivide(bd["tri"][L["mask"]]), color=(0.95, 0.35, 0.15, 1))
            c = (bd["cen"][L["mask"]] * bd["area"][L["mask"], None]).sum(0) / L["area"]
            d = L["total"] / (np.linalg.norm(L["total"]) + 1e-30) * 0.22 * diag
            ax.quiver(*(c - d), *d, color="crimson", linewidth=2.5, arrow_length_ratio=0.25)
            ax.text(*(c - d * 1.15), f"{L['name']}\n{np.linalg.norm(L['total']):,.0f} N", color="crimson", fontsize=9, ha="center")
        frame(ax, X, elev, azim, f"시점 {k+1}")
    g = [L for L in loads if L["mask"] is None]
    extra = f"   |   자중 {np.linalg.norm(g[0]['total']):,.2f} N 포함" if g else ""
    fig.legend(handles=[Patch(color=(0.15, 0.35, 0.95), label="지지(고정)면"), Patch(color=(0.95, 0.35, 0.15), label="하중면")],
               loc="upper left", fontsize=10)
    fig.suptitle("모델과 경계조건" + extra, fontsize=13)
    p = os.path.join(outdir, "01_모델_경계조건.png"); fig.savefig(p, dpi=150); figs.append(p)

    # (2) von Mises, (3) 변위
    ys = cfg.get("material", {}).get("yield")
    for key, vals, label, cm, fname in [
        ("vm", vm, "von Mises 응력 (MPa)", "jet", "02_von_Mises_응력.png"),
        ("u", um, "변위 크기 (mm)", "turbo", "03_변위.png")]:
        fig = plt.figure(figsize=(15, 7))
        vmax = pc.get("vmax_stress") if key == "vm" and pc.get("vmax_stress") else vals.max()
        norm = colors.Normalize(vmin=0 if key == "u" else vals.min(), vmax=vmax)
        cmap = plt.get_cmap(cm)
        imax = int(np.argmax(vals))
        for k, (elev, azim) in enumerate(views[:2]):
            ax = fig.add_subplot(1, 2, k + 1, projection="3d")
            draw_surface(ax, X, tris, color=(0.6, 0.6, 0.6, 1), alpha=0.07)            # 변형 전 (흐리게)
            draw_surface(ax, Xd, tris, vals, cmap, norm)
            ax.scatter(*Xd[imax], s=60, c="k", marker="v", depthshade=False)
            ax.text(*Xd[imax], f"  최대 {vals[imax]:.3g}", fontsize=9, weight="bold")
            frame(ax, Xd, elev, azim, f"시점 {k+1} (고도 {elev}°, 방위 {azim}°)")
        sm = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
        cb = fig.colorbar(sm, ax=fig.axes, shrink=0.75, pad=0.02, fraction=0.03); cb.set_label(label)
        t = f"{label} — 최대 {vals.max():.4g}  @ ({X[imax,0]:.1f}, {X[imax,1]:.1f}, {X[imax,2]:.1f}) mm   |   변형 배율 ×{scale:,.0f}"
        if key == "vm" and ys:
            t += f"   |   항복응력 {ys} MPa → 안전율 {ys / vals.max():.2f}"
        fig.suptitle(t, fontsize=12)
        p = os.path.join(outdir, fname); fig.savefig(p, dpi=150); figs.append(p)
    if show: plt.show()
    plt.close("all")
    return figs, scale


# ============================================================================ 6. 실행
def analyze(X, T, bd, cfg, size=0.0, name="", log=print):
    """메시에 하중·재료를 적용해 풉니다. GUI 와 명령줄이 함께 씁니다."""
    mat = cfg["material"]; E, nu = float(mat["E"]), float(mat["nu"])
    if not cfg.get("supports"): raise FEAError("지지조건이 없습니다. 고정할 면을 하나 이상 지정하세요.")
    if not cfg.get("loads") and cfg.get("gravity") is None: raise FEAError("하중이 없습니다.")
    D = Dmat(E, nu)
    t = time.time(); K, vol = assemble(X, T, D)
    log(f"[강성행렬] 조립 완료 ({time.time()-t:.1f}s), 체적 {vol.sum():,.1f} mm³")
    tol = 1e-4 * np.linalg.norm(X.max(0) - X.min(0)) + 1e-6
    F, fixed, sup, loads = build_loads(cfg, X, T, bd, vol, tol)
    t = time.time(); U, R = solve(K, F, fixed, X)
    log(f"[풀이] 완료 ({time.time()-t:.1f}s)")
    S, vm = stresses(X, T, U, D)
    um = np.linalg.norm(U.reshape(-1, 3), axis=1)
    Ftot = F.reshape(-1, 3).sum(0); Rtot = R.reshape(-1, 3)[fixed.reshape(-1, 3).any(1)].sum(0)
    summ = {
        "입력 파일": name, "요소": int(len(T)), "절점": int(len(X)), "요소 크기 (mm)": round(float(size), 3),
        "체적 (mm3)": round(float(vol.sum()), 2),
        "최대 von Mises (MPa)": round(float(vm.max()), 3),
        "최대 von Mises 위치 (mm)": [round(float(v), 2) for v in X[vm.argmax()]],
        "최대 변위 (mm)": round(float(um.max()), 5),
        "최대 변위 위치 (mm)": [round(float(v), 2) for v in X[um.argmax()]],
        "하중 합계 (N)": [round(float(v), 3) for v in Ftot],
        "반력 합계 (N)": [round(float(v), 3) for v in Rtot],
        "평형 오차 (N)": round(float(np.abs(Ftot + Rtot).max()), 6),
        "지지면": [{"이름": s["name"], "면적 (mm2)": round(float(s["area"]), 2)} for s in sup],
        "하중": [{"이름": L["name"], "합력 (N)": [round(float(v), 3) for v in L["total"]], "면적 (mm2)": round(float(L["area"]), 2)} for L in loads],
    }
    ys = mat.get("yield")
    if ys: summ["안전율 (항복/최대 von Mises)"] = round(float(ys) / float(vm.max()), 3)
    return dict(U=U, R=R, S=S, vm=vm, um=um, sup=sup, loads=loads, summary=summ)


def save_results(X, res, outdir):
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "결과요약.json"), "w", encoding="utf-8") as f:
        json.dump(res["summary"], f, ensure_ascii=False, indent=2)
    hdr = "x,y,z,ux,uy,uz,u_mag,sx,sy,sz,txy,tyz,tzx,von_mises"
    np.savetxt(os.path.join(outdir, "절점결과.csv"), np.c_[X, res["U"].reshape(-1, 3), res["um"], res["S"], res["vm"]],
               delimiter=",", header=hdr, comments="", fmt="%.6g", encoding="utf-8")


def run(step, cfg, outdir, show):
    t0 = time.time(); os.makedirs(outdir, exist_ok=True)
    X, T, face_of, size = load_step(step, cfg.get("mesh", {}).get("size"))
    bd = boundary(X, T, face_of)
    res = analyze(X, T, bd, cfg, size, os.path.basename(step))
    summ = res["summary"]
    figs, scale = plot_results(X, res["U"], res["vm"], bd, res["sup"], res["loads"], cfg, outdir, show, summ)
    summ["변형 배율"] = round(float(scale), 2)
    save_results(X, res, outdir)
    print("\n========== 결과 ==========")
    for k, v in summ.items():
        print(f"  {k}: {v}")
    print(f"\n그림·결과 저장 위치: {outdir}")
    for p in figs: print("  ", os.path.basename(p))
    print(f"총 소요 {time.time()-t0:.1f}s")
    return summ


def main():
    ap = argparse.ArgumentParser(description="STEP 3D 구조해석 + matplotlib 3D 결과 그림")
    ap.add_argument("step", help="STEP 파일 (.step/.stp)")
    ap.add_argument("-c", "--config", help="하중 조건 JSON 파일")
    ap.add_argument("-o", "--out", help="결과 폴더 (기본: <파일이름>_결과)")
    ap.add_argument("--faces", action="store_true", help="면 번호 목록과 그림만 출력")
    ap.add_argument("--size", type=float, help="요소 크기 (mm), JSON 값보다 우선")
    ap.add_argument("--show", action="store_true", help="그림 창 띄우기 (마우스로 회전)")
    a = ap.parse_args()
    out = a.out or os.path.splitext(a.step)[0] + "_결과"
    os.makedirs(out, exist_ok=True)
    if a.faces:
        X, T, face_of, _ = load_step(a.step, a.size)
        bd = boundary(X, T, face_of)
        print(f"\n{'면':>4} {'면적(mm²)':>11} {'중심 x, y, z (mm)':>26}  {'평균 법선':>22}  평면")
        for f in np.unique(bd["fid"]):
            m = bd["fid"] == f; A = bd["area"][m]
            c = (bd["cen"][m] * A[:, None]).sum(0) / A.sum(); n = (bd["n"][m] * A[:, None]).sum(0) / A.sum()
            flat = "예" if np.linalg.norm(n) > 0.999 else ""
            print(f"{f:>4} {A.sum():>11.1f}   ({c[0]:7.1f},{c[1]:7.1f},{c[2]:7.1f})  ({n[0]:5.2f},{n[1]:5.2f},{n[2]:5.2f})  {flat}")
        p = os.path.join(out, "00_면번호.png"); plot_faces(X, bd, p, a.show)
        print("\n면 번호 그림:", p)
        return
    if not a.config:
        ap.error("해석하려면 -c 하중조건.json 이 필요합니다 (면 번호 확인은 --faces)")
    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    if a.size: cfg.setdefault("mesh", {})["size"] = a.size
    try:
        run(a.step, cfg, out, a.show)
    except FEAError as e:
        sys.exit(f"[오류] {e}")


if __name__ == "__main__":
    main()
