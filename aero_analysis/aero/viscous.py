"""평판 경계층 상관식으로 표면마찰 추정.

국부 진행 거리 x_s : 자유류에 수직한 평면을 격자로 나누고, 같은 칸(±1칸)에서
                    가장 상류에 있는 패널을 국부 앞전으로 보고 자유류 방향 거리를 잽니다.
층류  Cf = 0.664 / √Re_x                    (Blasius)
난류  Cf = 0.0592 / Re_x^0.2 · (1+0.144M²)^-0.65   (Prandtl 1/7 법칙 + 압축성 보정)
Re_x < transition_re 이면 층류, 그 이상은 난류 (transition_re = 0 → 완전 난류)
"""
import numpy as np


def running_length(mesh, vhat, cell=None):
    c = mesh.centroid
    ref = np.array([0, 0, 1.0]) if abs(vhat[2]) < 0.9 else np.array([1.0, 0, 0])
    e1 = np.cross(vhat, ref)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(vhat, e1)
    s = c @ vhat
    if cell is None:
        cell = 2.0 * mesh.size
    i, j = np.floor(c @ e1 / cell).astype(np.int64), np.floor(c @ e2 / cell).astype(np.int64)
    i -= i.min()
    j -= j.min()
    ni, nj = i.max() + 3, j.max() + 3
    grid = np.full((ni, nj), np.inf)
    np.minimum.at(grid, (i + 1, j + 1), s)
    # 이웃 칸까지 최소값 확장
    g = grid.copy()
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            g[1:-1, 1:-1] = np.minimum(g[1:-1, 1:-1], grid[1 + di:ni - 1 + di, 1 + dj:nj - 1 + dj])
    x0 = g[i + 1, j + 1]
    return np.maximum(s - x0, 0.0) + 0.5 * mesh.size


def skin_friction(mesh, vhat, V_local, state, transition_re):
    """패널별 벽 전단응력 벡터 [Pa]와 Cf (국부 동압 기준)."""
    xs = running_length(mesh, vhat)
    Ve = np.linalg.norm(V_local, axis=1) * state["V"]           # 경계층 바깥 속도 [m/s]
    Ve = np.maximum(Ve, 1e-3 * state["V"])
    re = state["rho"] * Ve * xs / state["mu"]
    lam = 0.664 / np.sqrt(np.maximum(re, 1.0))
    turb = 0.0592 / np.maximum(re, 1.0) ** 0.2 * (1 + 0.144 * state["M"] ** 2) ** -0.65
    cf = turb if transition_re <= 0 else np.where(re < transition_re, lam, turb)
    tdir = V_local / np.maximum(np.linalg.norm(V_local, axis=1), 1e-12)[:, None]
    tau = (cf * 0.5 * state["rho"] * Ve ** 2)[:, None] * tdir
    return tau, cf, re
