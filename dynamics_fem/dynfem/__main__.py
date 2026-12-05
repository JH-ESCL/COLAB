"""Command line interface.

  python -m dynfem inspect model.step [--unit mm] [--png faces.png]
  python -m dynfem template [input.yaml]
  python -m dynfem run input.yaml
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np


def cmd_inspect(a):
    from .config import LENGTH_UNITS
    from .geometry import inspect_step

    sc = LENGTH_UNITS[a.unit]
    surfs, vols, tri = inspect_step(a.step, with_surface_mesh=bool(a.png))
    u = a.unit
    print(f"\n볼륨 {len(vols)}개")
    print(f"{'ID':>4} {'체적[' + u + '^3]':>14}  {'중심':>30}  bbox min ~ max")
    for v in vols:
        print(f"{v.tag:>4} {v.volume / sc ** 3:>14.6g}  {_p(v.centroid / sc):>30}  {_p(v.bbox[0] / sc)} ~ {_p(v.bbox[1] / sc)}")
    print(f"\n면 {len(surfs)}개")
    print(f"{'ID':>4} {'종류':<12} {'면적[' + u + '^2]':>14}  {'중심':>30}  {'법선(평면)':>22}  bbox min ~ max")
    for s in surfs:
        n = _p(s.normal, 3) if s.normal is not None else "-"
        print(f"{s.tag:>4} {s.kind:<12} {s.area / sc ** 2:>14.6g}  {_p(s.centroid / sc):>30}  {n:>22}  "
              f"{_p(s.bbox[0] / sc)} ~ {_p(s.bbox[1] / sc)}")
    print("\n입력 파일의 where: {surfaces: [ID, ...]} 에 위 면 번호를 사용하세요.")
    if a.png:
        _faces_png(a.png, surfs, tri, sc, u)
        print(f"면 번호 그림: {a.png}")


def _faces_png(path, surfs, tri, sc, unit):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    from .output import set_axes_box

    X = tri["nodes"] / sc
    lo, hi = X.min(axis=0), X.max(axis=0)
    cmap = matplotlib.colormaps["tab20"]
    fig = plt.figure(figsize=(14, 6.5))
    for k, (elev, azim) in enumerate([(22, -58), (22, 122)]):
        ax = fig.add_subplot(1, 2, k + 1, projection="3d")
        ax.computed_zorder = False
        polys, fcs = [], []
        for i, s in enumerate(surfs):
            f = tri["faces"].get(s.tag)
            if f is not None:
                polys.append(X[f])
                fcs.append(np.tile(cmap(i % 20), (len(f), 1)))
        ax.add_collection3d(Poly3DCollection(np.vstack(polys), facecolors=np.vstack(fcs), edgecolors=(0, 0, 0, 0.15),
                                             linewidths=0.2, alpha=0.6, zorder=1))
        for s in surfs:
            ax.text(*(s.centroid / sc), str(s.tag), fontsize=8, fontweight="bold", ha="center",
                    zorder=10, bbox=dict(boxstyle="round,pad=0.15", fc="white", alpha=0.8, lw=0))
        set_axes_box(ax, lo, hi)
        ax.set_xlabel(f"x [{unit}]")
        ax.set_ylabel(f"y [{unit}]")
        ax.set_zlabel(f"z [{unit}]")
        ax.view_init(elev=elev, azim=azim)
        ax.set_title("front view" if k == 0 else "back view")
    fig.suptitle("Surface IDs")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def _p(v, d=4):
    return "(" + ", ".join(f"{x + 0.0:.{d}g}" for x in np.round(v, 9)) + ")"


def cmd_template(a):
    from .config import TEMPLATE

    if a.output:
        if os.path.exists(a.output) and not a.force:
            sys.exit(f"{a.output} 이(가) 이미 있습니다. 덮어쓰려면 --force")
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(TEMPLATE)
        print(f"입력 파일 템플릿 생성: {a.output}")
    else:
        print(TEMPLATE)


def cmd_run(a):
    from .run import run

    run(a.input, quiet=a.quiet)


def main(argv=None):
    p = argparse.ArgumentParser(prog="dynfem", description="STEP 기반 3D 구조 동역학 해석")
    sub = p.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("inspect", help="STEP 형상의 면/볼륨 번호와 위치 출력")
    pi.add_argument("step")
    pi.add_argument("--unit", default="mm", help="표시 길이 단위 (기본 mm)")
    pi.add_argument("--png", help="면 번호가 표시된 그림 저장 경로")
    pi.set_defaults(func=cmd_inspect)
    pt = sub.add_parser("template", help="입력 파일 템플릿 생성")
    pt.add_argument("output", nargs="?")
    pt.add_argument("--force", action="store_true")
    pt.set_defaults(func=cmd_template)
    pr = sub.add_parser("run", help="해석 실행")
    pr.add_argument("input", help="입력 파일 (.yaml / .json)")
    pr.add_argument("--quiet", action="store_true")
    pr.set_defaults(func=cmd_run)
    a = p.parse_args(argv)
    try:
        a.func(a)
    except (ValueError, FileNotFoundError) as e:
        sys.exit(f"오류: {e}")


if __name__ == "__main__":
    main()
