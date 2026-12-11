"""영향계수 행렬 계산 커널 (numba가 있으면 JIT 병렬, 없으면 numpy)."""
import math

import numpy as np

try:
    import numba as nb
    HAVE_NUMBA = True
except ImportError:            # pragma: no cover
    HAVE_NUMBA = False


if HAVE_NUMBA:
    @nb.njit(parallel=True, fastmath=False, cache=True)
    def _matrix_nb(P, V, Nrm, A, Bn, self_diag):
        m, n = P.shape[0], V.shape[0]
        for i in nb.prange(m):
            px, py, pz = P[i, 0], P[i, 1], P[i, 2]
            b0 = 0.0
            b1 = 0.0
            b2 = 0.0
            for j in range(n):
                ax = V[j, 0, 0] - px; ay = V[j, 0, 1] - py; az = V[j, 0, 2] - pz
                bx = V[j, 1, 0] - px; by = V[j, 1, 1] - py; bz = V[j, 1, 2] - pz
                cx = V[j, 2, 0] - px; cy = V[j, 2, 1] - py; cz = V[j, 2, 2] - pz
                la = math.sqrt(ax * ax + ay * ay + az * az)
                lb = math.sqrt(bx * bx + by * by + bz * bz)
                lc = math.sqrt(cx * cx + cy * cy + cz * cz)
                num = ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
                den = la * lb * lc + (ax * bx + ay * by + az * bz) * lc \
                    + (ax * cx + ay * cy + az * cz) * lb + (bx * cx + by * cy + bz * cz) * la
                om = -2.0 * math.atan2(num, den)
                if self_diag and i == j:
                    om = -2.0 * math.pi
                A[i, j] = om
                nx, ny, nz = Nrm[j, 0], Nrm[j, 1], Nrm[j, 2]
                z = -(ax * nx + ay * ny + az * nz)
                S = -z * om
                for k in range(3):
                    if k == 0:
                        qx, qy, qz, r0 = ax, ay, az, la
                        k1 = 1; r1 = lb
                    elif k == 1:
                        qx, qy, qz, r0 = bx, by, bz, lb
                        k1 = 2; r1 = lc
                    else:
                        qx, qy, qz, r0 = cx, cy, cz, lc
                        k1 = 0; r1 = la
                    k0 = k
                    tx = V[j, k1, 0] - V[j, k0, 0]
                    ty = V[j, k1, 1] - V[j, k0, 1]
                    tz = V[j, k1, 2] - V[j, k0, 2]
                    d = math.sqrt(tx * tx + ty * ty + tz * tz)
                    mx = (ty * nz - tz * ny) / d
                    my = (tz * nx - tx * nz) / d
                    mz = (tx * ny - ty * nx) / d
                    h = qx * mx + qy * my + qz * mz
                    s = r0 + r1
                    S += h * math.log((s + d + 1e-300) / max(s - d, 1e-14 * d))
                b0 += S * nx
                b1 += S * ny
                b2 += S * nz
            Bn[i, 0] = b0
            Bn[i, 1] = b1
            Bn[i, 2] = b2


def surface_matrices(points, verts, normals, influence_fn, chunks_fn, self_diag=None):
    """A (m,N) 입체각 행렬(self_diag 면 대각 = -2π), Bn = S @ normals (m,3)."""
    m, N = len(points), len(verts)
    if self_diag is None:
        self_diag = m == N
    A = np.empty((m, N))
    Bn = np.zeros((m, 3))
    if HAVE_NUMBA:
        _matrix_nb(np.ascontiguousarray(points), np.ascontiguousarray(verts),
                   np.ascontiguousarray(normals), A, Bn, bool(self_diag))
        return A, Bn
    for sl in chunks_fn(m, N):
        om, S = influence_fn(points[sl], verts, normals)
        if self_diag:
            idx = np.arange(sl.start, sl.stop)
            om[idx - sl.start, idx] = -2.0 * np.pi
        A[sl] = om
        Bn[sl] = S @ normals
    return A, Bn
