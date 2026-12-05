"""Generate the example STEP files (requires gmsh). Run: python examples/make_examples.py"""
import os

import gmsh

HERE = os.path.dirname(os.path.abspath(__file__))


def cantilever(path):
    """100 x 10 x 10 mm square bar (x = length)."""
    gmsh.model.add("cantilever")
    gmsh.model.occ.addBox(0, 0, 0, 100, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.write(path)


def bracket(path):
    """L-shaped mounting bracket with two bolt holes in the base and a loading hole in the arm (mm)."""
    gmsh.model.add("bracket")
    occ = gmsh.model.occ
    base = occ.addBox(0, 0, 0, 80, 60, 8)
    arm = occ.addBox(0, 0, 0, 8, 60, 70)
    body, _ = occ.fuse([(3, base)], [(3, arm)])
    # triangular stiffening rib in the x-z plane, 10 mm thick (y = 25..35)
    pts = [occ.addPoint(7, 25, 7), occ.addPoint(48, 25, 7), occ.addPoint(7, 25, 48)]
    lines = [occ.addLine(pts[i], pts[(i + 1) % 3]) for i in range(3)]
    tri = occ.addPlaneSurface([occ.addCurveLoop(lines)])
    rib = [e for e in occ.extrude([(2, tri)], 0, 10, 0) if e[0] == 3]
    body, _ = occ.fuse(body, rib)
    holes = [occ.addCylinder(60, 15, -1, 0, 0, 10, 5), occ.addCylinder(60, 45, -1, 0, 0, 10, 5),
             occ.addCylinder(-1, 30, 55, 10, 0, 0, 6)]
    occ.cut(body, [(3, h) for h in holes])
    occ.synchronize()
    gmsh.write(path)


if __name__ == "__main__":
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    cantilever(os.path.join(HERE, "cantilever", "cantilever.step"))
    bracket(os.path.join(HERE, "bracket", "bracket.step"))
    gmsh.finalize()
    print("written")
