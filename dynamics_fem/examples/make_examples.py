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


def _link(occ, p1, p2, width, thick, z0):
    """Bar with rounded ends between p1 and p2 (in the xy-plane, z0..z0+thick)."""
    import math
    L = math.dist(p1, p2)
    box = occ.addBox(0, -width / 2, z0, L, width, thick)
    c1 = occ.addCylinder(0, 0, z0, 0, 0, thick, width / 2)
    c2 = occ.addCylinder(L, 0, z0, 0, 0, thick, width / 2)
    body, _ = occ.fuse([(3, box)], [(3, c1), (3, c2)])
    occ.rotate(body, 0, 0, 0, 0, 0, 1, math.atan2(p2[1] - p1[1], p2[0] - p1[0]))
    occ.translate(body, p1[0], p1[1], 0)
    return body


def slider_crank(path):
    """Assembly STEP: 1 ground rail, 2 crank (r=50), 3 connecting rod (l=150), 4 slider (mm).
    Crank at 90 deg: crank pin (0, 50), slider pin (141.42, 0)."""
    import math
    gmsh.model.add("slider_crank")
    occ = gmsh.model.occ
    xs = math.sqrt(150 ** 2 - 50 ** 2)
    occ.addBox(-40, -60, -12, 300, 120, 4)                       # 1: base plate (ground)
    _link(occ, (0, 0), (0, 50), 16, 8, 0)                         # 2: crank
    _link(occ, (0, 50), (xs, 0), 14, 6, 8)                        # 3: connecting rod
    occ.addBox(xs - 20, -15, 14, 40, 30, 20)                      # 4: slider block
    occ.synchronize()
    gmsh.write(path)


def ball(path):
    """Steel ball, radius 20 mm, centre (0, 0, 200)."""
    gmsh.model.add("ball")
    gmsh.model.occ.addSphere(0, 0, 200, 20)
    gmsh.model.occ.addBox(-100, -100, -10, 200, 200, 10)     # ground slab (display)
    gmsh.model.occ.synchronize()
    gmsh.write(path)


if __name__ == "__main__":
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    cantilever(os.path.join(HERE, "cantilever", "cantilever.step"))
    bracket(os.path.join(HERE, "bracket", "bracket.step"))
    slider_crank(os.path.join(HERE, "mbd_slider_crank", "slider_crank.step"))
    ball(os.path.join(HERE, "mbd_bouncing_ball", "ball.step"))
    gmsh.finalize()
    print("written")
