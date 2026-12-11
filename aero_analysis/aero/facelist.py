"""STEP 면 번호 확인용 표와 그림 (ROI type: faces 지정에 사용)."""
import os

import numpy as np

from .geometry import face_table, load_step


def list_faces(cfg, log=print):
    mesh = load_step(cfg["geometry"], log, refine=cfg["roi"])
    log(mesh.summary())
    rows = face_table(mesh)
    log(f"{'face':>5} {'panels':>7} {'area[m2]':>10}   {'centroid [m]':<30} bbox min → max [m]")
    for f, n, A, c, lo, hi in rows:
        log(f"{f:5d} {n:7d} {A:10.4g}   {np.array2string(c, precision=3):<30} "
            f"{np.array2string(lo, precision=3)} → {np.array2string(hi, precision=3)}")
    from . import plots
    import matplotlib.pyplot as plt
    plots._style()
    out = cfg["output"]["dir"]
    os.makedirs(out, exist_ok=True)
    fid = np.unique(mesh.face, return_inverse=True)[1].ravel()
    cmap = plt.matplotlib.colors.ListedColormap(plots.SERIES)
    vals = (fid % len(plots.SERIES)).astype(float)
    norm = plt.matplotlib.colors.Normalize(-0.5, len(plots.SERIES) - 0.5)
    allm = np.ones(mesh.n, bool)
    fig = plt.figure(figsize=(16, 6))
    ax = fig.add_subplot(1, 3, 1, projection="3d")
    plots._surface(ax, mesh, vals, allm, cmap, norm, view=(22, -128))
    ax.set_title("isometric", fontsize=9)
    for col, sg in ((2, 1), (3, -1)):
        a2 = fig.add_subplot(1, 3, col)
        plots._proj2d(a2, mesh, vals, allm, cmap, norm, 2, sg)
        a2.set_title(plots._view_name(2, sg), fontsize=9)
        for f, n, A, c, lo, hi in rows:
            s = mesh.face == f
            nz = (mesh.area[s] * mesh.normal[s, 2]).sum() / mesh.area[s].sum()
            facing = nz * sg > 0.2 or (abs(nz) <= 0.2 and sg == 1)   # 위/아래 어느 쪽도 아니면 위에서 표시
            if facing:
                a2.text(c[0], c[1], str(f), fontsize=9, fontweight="bold", ha="center", va="center",
                        color=plots.INK, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.8))
    fig.suptitle("STEP face numbers (use in roi: {type: faces, faces: [...]})", fontweight="bold")
    p = os.path.join(out, "00_faces.png")
    fig.savefig(p, dpi=cfg["output"]["dpi"], bbox_inches="tight")
    log(f"그림: {p}")
