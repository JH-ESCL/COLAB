"""Result writers: VTU/PVD (ParaView), CSV, PNG plots, GIF animation."""
from __future__ import annotations

import os

import numpy as np

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import cm, colors  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: E402

VOIGT = ["xx", "yy", "zz", "yz", "xz", "xy"]


# --------------------------------------------------------------------------
# ParaView
# --------------------------------------------------------------------------
class VtkWriter:
    def __init__(self, mesh, scale, out_dir):
        import meshio

        self.meshio = meshio
        perm = mesh.element.vtk_permutation()
        ctype = "tetra10" if mesh.element.order == 2 else "tetra"
        self.points = mesh.nodes / scale
        self.cells = [(ctype, mesh.elems[:, perm])]
        self.cell_data = {"volume_id": [mesh.elem_volume.astype(np.int32)]}
        self.out_dir = out_dir
        os.makedirs(out_dir, exist_ok=True)

    def write(self, name, point_data):
        pd = {k: np.ascontiguousarray(v, dtype=np.float32 if v.dtype.kind == "f" else v.dtype)
              for k, v in point_data.items()}
        m = self.meshio.Mesh(self.points, self.cells, point_data=pd, cell_data=self.cell_data)
        path = os.path.join(self.out_dir, name)
        m.write(path)
        return path


def write_pvd(path, entries):
    """entries: list of (time, relative vtu filename)."""
    with open(path, "w") as f:
        f.write('<?xml version="1.0"?>\n<VTKFile type="Collection" version="0.1">\n<Collection>\n')
        for t, fn in entries:
            f.write(f'  <DataSet timestep="{t:.9g}" part="0" file="{fn}"/>\n')
        f.write("</Collection>\n</VTKFile>\n")


def stress_fields(stress, prefix=""):
    """stress (n,6) Pa -> dict of point data in MPa."""
    from .assembly import principal, von_mises

    d = {f"{prefix}von_mises_MPa": von_mises(stress) / 1e6,
         f"{prefix}stress_MPa": stress / 1e6}
    p = principal(stress) / 1e6
    d[f"{prefix}principal_max_MPa"] = p[:, 0]
    d[f"{prefix}principal_min_MPa"] = p[:, 2]
    return d


# --------------------------------------------------------------------------
# 3D rendering of the deformed boundary
def set_axes_box(ax, lo, hi):
    """Equal-scale 3D axes tightly around [lo, hi] (thin directions padded to stay visible)."""
    ext = np.asarray(hi, float) - np.asarray(lo, float)
    m = ext.max()
    ext = np.maximum(ext, 0.25 * m)
    c = 0.5 * (np.asarray(lo) + np.asarray(hi))
    ax.set_xlim(c[0] - ext[0] / 2, c[0] + ext[0] / 2)
    ax.set_ylim(c[1] - ext[1] / 2, c[1] + ext[1] / 2)
    ax.set_zlim(c[2] - ext[2] / 2, c[2] + ext[2] / 2)
    ax.set_box_aspect(ext, zoom=0.95)


# --------------------------------------------------------------------------
class ShapeRenderer:
    def __init__(self, mesh, scale, max_tris=60000):
        tris = mesh.boundary_triangles()
        if len(tris) > max_tris:
            tris = tris[np.linspace(0, len(tris) - 1, max_tris).astype(int)]
        self.tris = tris
        self.X = mesh.nodes / scale
        lo, hi = self.X.min(axis=0), self.X.max(axis=0)
        self.lo, self.hi = lo, hi
        self.size = float(np.linalg.norm(hi - lo))

    def auto_factor(self, disp_unit):
        m = np.max(np.linalg.norm(disp_unit.reshape(-1, 3), axis=1)) if disp_unit.size else 0
        return 0.0 if m == 0 else 0.08 * self.size / m

    def draw(self, ax, disp_unit=None, values=None, factor=1.0, cmap="turbo", vmin=None, vmax=None,
             title=None, undeformed=True):
        X = self.X if disp_unit is None else self.X + factor * disp_unit.reshape(-1, 3)
        tri_xyz = X[self.tris]
        if undeformed and disp_unit is not None and factor:
            ax.add_collection3d(Poly3DCollection(self.X[self.tris], facecolors=(0, 0, 0, 0),
                                                 edgecolors=(0.5, 0.5, 0.5, 0.08), linewidths=0.2))
        if values is not None:
            v = values[self.tris].mean(axis=1)
            norm = colors.Normalize(vmin=np.min(values) if vmin is None else vmin,
                                    vmax=np.max(values) if vmax is None else vmax)
            fc = matplotlib.colormaps[cmap](norm(v))
        else:
            norm = None
            fc = np.tile([0.70, 0.75, 0.85, 1.0], (len(self.tris), 1))
        # simple Lambert shading for depth perception
        n = np.cross(tri_xyz[:, 1] - tri_xyz[:, 0], tri_xyz[:, 2] - tri_xyz[:, 0])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-30
        light = np.array([0.3, -0.5, 0.8])
        light /= np.linalg.norm(light)
        shade = 0.55 + 0.45 * np.abs(n @ light)
        fc = fc.copy()
        fc[:, :3] *= shade[:, None]
        pc = Poly3DCollection(tri_xyz, facecolors=fc, edgecolors=(0, 0, 0, 0.06), linewidths=0.15)
        ax.add_collection3d(pc)
        pad = 0.12 * np.max(self.hi - self.lo)
        set_axes_box(ax, self.lo - pad, self.hi + pad)
        ax.set_xlabel("x")
        ax.set_ylabel("y")
        ax.set_zlabel("z")
        ax.view_init(elev=22, azim=-58)
        if title:
            ax.set_title(title, fontsize=10)
        return norm

    def figure(self, path, disp_unit=None, values=None, factor=1.0, label="", title="", vmin=None, vmax=None):
        fig = plt.figure(figsize=(8, 6.5))
        ax = fig.add_subplot(111, projection="3d")
        norm = self.draw(ax, disp_unit, values, factor, vmin=vmin, vmax=vmax, title=title)
        if norm is not None:
            fig.colorbar(cm.ScalarMappable(norm=norm, cmap="turbo"), ax=ax, shrink=0.6, label=label)
        fig.tight_layout()
        fig.savefig(path, dpi=130)
        plt.close(fig)


def setup_figure(path, mesh, scale, groups, loads):
    """Boundary faces: grey; constrained faces: blue; loaded faces: red/orange; with a legend."""
    from matplotlib.patches import Patch

    vi = mesh.face_element.vertex_indices()
    X = mesh.nodes / scale
    lo, hi = X.min(axis=0), X.max(axis=0)
    face_color = {}
    legend = [Patch(color=(0.8, 0.8, 0.82), label="free surface")]
    for g in groups:
        for t in g["surfaces"]:
            face_color[t] = (0.15, 0.35, 0.85)
    if groups:
        legend.append(Patch(color=(0.15, 0.35, 0.85), label="constraint: " + ", ".join(g["name"] for g in groups)))
    lc = [(0.85, 0.1, 0.1), (0.95, 0.55, 0.0), (0.6, 0.1, 0.6), (0.1, 0.6, 0.3)]
    body = []
    k = 0
    for ld in loads:
        tags = ld.info.get("surfaces")
        if tags:
            c = lc[k % len(lc)]
            k += 1
            for t in tags:
                face_color[t] = c
            legend.append(Patch(color=c, label=f"load '{ld.name}' ({ld.kind})"))
        else:
            body.append(f"{ld.name} ({ld.kind})")
    fig = plt.figure(figsize=(9, 7))
    ax = fig.add_subplot(111, projection="3d")
    light = np.array([0.3, -0.5, 0.8]) / np.linalg.norm([0.3, -0.5, 0.8])
    polys, fcs = [], []
    for tag, tris in mesh.surf_tris.items():
        if not len(tris):
            continue
        P = X[tris[:, vi]]
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-30
        base = np.array(face_color.get(tag, (0.8, 0.8, 0.82)))
        polys.append(P)
        fcs.append(np.clip(base[None, :] * (0.55 + 0.45 * np.abs(n @ light))[:, None], 0, 1))
    # one collection so matplotlib depth-sorts all faces together
    ax.add_collection3d(Poly3DCollection(np.vstack(polys), facecolors=np.vstack(fcs),
                                         edgecolors=(0, 0, 0, 0.05), linewidths=0.15))
    pad = 0.12 * np.max(hi - lo)
    set_axes_box(ax, lo - pad, hi + pad)
    ax.view_init(elev=22, azim=-58)
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    ax.set_zlabel("z")
    title = "Boundary conditions & loads"
    if body:
        title += "\nbody loads: " + ", ".join(body)
    ax.set_title(title, fontsize=10)
    ax.legend(handles=legend, loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def mode_grid(renderer, path, Phi, freqs, scale, n_show=6):
    n_show = min(n_show, Phi.shape[1])
    cols = 3 if n_show > 2 else n_show
    rows = int(np.ceil(n_show / cols))
    fig = plt.figure(figsize=(4.2 * cols, 3.8 * rows))
    for i in range(n_show):
        ax = fig.add_subplot(rows, cols, i + 1, projection="3d")
        d = Phi[:, i] / scale
        mag = np.linalg.norm(d.reshape(-1, 3), axis=1)
        renderer.draw(ax, d, mag, renderer.auto_factor(d), title=f"Mode {i + 1}: {freqs[i]:.2f} Hz")
        ax.set_xticklabels([])
        ax.set_yticklabels([])
        ax.set_zticklabels([])
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def animate(renderer, path, frames, times, factor, values_list, vmax, label, fps=12):
    from matplotlib.animation import FuncAnimation, PillowWriter

    fig = plt.figure(figsize=(7, 6))
    ax = fig.add_subplot(111, projection="3d")
    norm = colors.Normalize(0, vmax if vmax > 0 else 1)
    fig.colorbar(cm.ScalarMappable(norm=norm, cmap="turbo"), ax=ax, shrink=0.6, label=label)

    def update(k):
        ax.cla()
        renderer.draw(ax, frames[k], values_list[k], factor, vmin=0, vmax=vmax,
                      title=f"t = {times[k] * 1e3:.3f} ms  (deformation x{factor:.3g})")
        return []

    anim = FuncAnimation(fig, update, frames=len(frames), blit=False)
    anim.save(path, writer=PillowWriter(fps=fps), dpi=80)
    plt.close(fig)


# --------------------------------------------------------------------------
# 2D plots
# --------------------------------------------------------------------------
def plot_lines(path, x, series, xlabel, ylabel, title="", logy=False, logx=False, vlines=None):
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for lab, y in series:
        ax.plot(x, y, lw=1.4, label=lab)
    if vlines is not None:
        for v in vlines:
            ax.axvline(v, color="0.6", lw=0.6, ls=":")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title)
    if logy:
        ax.set_yscale("log")
    if logx:
        ax.set_xscale("log")
    ax.grid(True, alpha=0.3)
    if len(series) > 1:
        ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_stack(path, x, panels, xlabel, title=""):
    """panels: list of (ylabel, [(label, y), ...])."""
    fig, axes = plt.subplots(len(panels), 1, figsize=(8, 2.6 * len(panels)), sharex=True)
    axes = np.atleast_1d(axes)
    for ax, (ylab, series) in zip(axes, panels):
        for item in series:
            lab, xs, y = item if len(item) == 3 else (item[0], x, item[1])
            ax.plot(xs, y, lw=1.3, label=lab)
        ax.set_ylabel(ylab)
        ax.grid(True, alpha=0.3)
        if len(series) > 1:
            ax.legend(fontsize=8, loc="upper right")
    axes[-1].set_xlabel(xlabel)
    if title:
        axes[0].set_title(title)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def write_csv(path, header, columns):
    data = np.column_stack(columns)
    np.savetxt(path, data, delimiter=",", header=",".join(header), comments="", fmt="%.8g")
