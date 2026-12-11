"""Build an MBSystem from a YAML/JSON input (Adams-like model description)."""
from __future__ import annotations

import os

import numpy as np

from ..config import MATERIAL_LIBRARY
from .constraints import FREE_ROTATION, FREE_TRANSLATION, FixedValue, Joint, Motion
from .forces import Bushing, Contact, SForce, Spring, TorsionSpring, VectorLoad
from .rigid import Part, Units, frame_from_axis, make_marker
from .system import MBSystem


class StepLibrary:
    """Mass properties and display triangles of STEP solids (no FE mesh)."""

    def __init__(self):
        self.cache = {}

    def get(self, path):
        if path in self.cache:
            return self.cache[path]
        from ..geometry import gmsh_session, load_step

        with gmsh_session() as gmsh:
            load_step(gmsh, path, fragment=False)
            vols = {}
            for _, tag in gmsh.model.getEntities(3):
                V = gmsh.model.occ.getMass(3, tag)
                c = np.array(gmsh.model.occ.getCenterOfMass(3, tag))
                I = np.array(gmsh.model.occ.getMatrixOfInertia(3, tag)).reshape(3, 3)   # about CM, unit density
                name = gmsh.model.getEntityName(3, tag) if hasattr(gmsh.model, "getEntityName") else ""
                vols[tag] = {"V": V, "c": c, "I": I, "name": name, "tris": None,
                             "surfaces": [t for _, t in gmsh.model.getBoundary([(3, tag)], oriented=False)]}
            bb = np.array(gmsh.model.getBoundingBox(-1, -1)).reshape(2, 3)
            gmsh.option.setNumber("Mesh.MeshSizeMax", float(np.linalg.norm(bb[1] - bb[0])) / 35)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 10)
            try:
                gmsh.model.mesh.generate(2)
                tags, coords, _ = gmsh.model.mesh.getNodes()
                X = coords.reshape(-1, 3)
                index = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
                index[tags.astype(np.int64)] = np.arange(len(tags))
                surf_tris = {}
                for _, stag in gmsh.model.getEntities(2):
                    et, _, en = gmsh.model.mesh.getElements(2, stag)
                    conn = [index[n.astype(np.int64)].reshape(-1, 3) for e, n in zip(et, en) if e == 2]
                    if conn:
                        surf_tris[stag] = X[np.vstack(conn)]
                for v in vols.values():
                    t = [surf_tris[s] for s in v["surfaces"] if s in surf_tris]
                    v["tris"] = np.vstack(t) if t else None
            except Exception:   # display only
                pass
        self.cache[path] = vols
        return vols


def _density(spec, what):
    if "density" in spec:
        return float(spec["density"])
    mat = spec.get("material")
    if mat is None:
        raise ValueError(f"{what}: density 또는 material 을 지정하세요.")
    lib = MATERIAL_LIBRARY.get(str(mat).lower())
    if lib is None:
        raise ValueError(f"{what}: 알 수 없는 재료 '{mat}' ({', '.join(MATERIAL_LIBRARY)})")
    return lib["density"]


def _vec(v, what, n=3):
    a = np.asarray(v, float).ravel()
    if a.shape != (n,):
        raise ValueError(f"{what}: {n}성분 벡터가 필요합니다 (입력 {v}).")
    return a


def build_model(cfg, log=print):
    base = cfg.get("_base_dir", ".")
    M = cfg.get("model") or {}
    u = M.get("units") or {}
    units = Units(str(u.get("length", "mm")), str(u.get("angle", "deg")))
    L, A = units.L, units.A
    g = _vec(M.get("gravity", [0, 0, -9.80665 / L]), "model.gravity") * L     # model len/s^2 -> m/s^2
    lib = StepLibrary()
    default_step = (cfg.get("geometry") or {}).get("step_file")

    def step_path(p):
        p = p or default_step
        if p is None:
            return None
        return p if os.path.isabs(p) else os.path.join(base, p)

    # ---------------- parts ----------------
    parts = [Part("ground", -1)]
    gspec = cfg.get("ground") or {}
    if gspec.get("geometry") or gspec.get("volumes"):
        geo = gspec.get("geometry") or {}
        vols = lib.get(step_path(geo.get("step_file")))
        tris = [vols[t]["tris"] for t in (geo.get("volumes") or gspec.get("volumes") or vols) if vols[t]["tris"] is not None]
        parts[0].tris = np.vstack(tris) if tris else None

    pspecs = list(cfg.get("parts") or [])
    used = set()
    for ps in pspecs:
        used.update((ps.get("geometry") or {}).get("volumes") or ps.get("volumes") or [])
    used.update((gspec.get("geometry") or {}).get("volumes") or gspec.get("volumes") or [])
    if (cfg.get("geometry") or {}).get("auto_parts") and default_step:
        vols = lib.get(step_path(None))
        for tag in vols:
            if tag not in used:
                nm = vols[tag]["name"].split("/")[-1] if vols[tag]["name"] else f"body{tag}"
                pspecs.append({"name": nm, "volumes": [tag], "material": cfg["geometry"].get("material"),
                               "density": cfg["geometry"].get("density")})
                if pspecs[-1]["density"] is None:
                    pspecs[-1].pop("density")
    if not pspecs:
        raise ValueError("parts 에 부품을 하나 이상 정의하세요.")

    names = {"ground"}
    for k, ps in enumerate(pspecs):
        name = str(ps.get("name", f"part{k + 1}"))
        if name in names:
            raise ValueError(f"부품 이름 중복: {name}")
        names.add(name)
        p = Part(name, len(parts) - 1)
        geo = ps.get("geometry") or {}
        vol_ids = geo.get("volumes") or ps.get("volumes")
        path = step_path(geo.get("step_file"))
        tris = None
        if vol_ids is not None or geo.get("step_file"):
            if path is None:
                raise ValueError(f"부품 '{name}': STEP 파일(geometry.step_file)이 없습니다.")
            vols = lib.get(path)
            ids = list(vol_ids) if vol_ids is not None else list(vols)
            bad = [i for i in ids if i not in vols]
            if bad:
                raise ValueError(f"부품 '{name}': STEP 에 없는 볼륨 번호 {bad} (있는 번호: {list(vols)})")
            rho = _density(ps, f"부품 '{name}'")
            m = sum(rho * vols[i]["V"] for i in ids)
            cm = sum(rho * vols[i]["V"] * vols[i]["c"] for i in ids) / m
            J = np.zeros((3, 3))
            for i in ids:
                d = vols[i]["c"] - cm
                J += rho * (vols[i]["I"] + vols[i]["V"] * ((d @ d) * np.eye(3) - np.outer(d, d)))
            p.mass, p.cm0, p.J0 = m, cm, J
            tl = [vols[i]["tris"] for i in ids if vols[i]["tris"] is not None]
            tris = np.vstack(tl) if tl else None
            p.info["source"] = f"{os.path.basename(path)} volumes {ids}"
        # explicit overrides (model units)
        if "mass" in ps:
            p.mass = float(ps["mass"])
        if "cm" in ps:
            p.cm0 = _vec(ps["cm"], f"부품 '{name}'.cm") * L
        if "inertia" in ps:
            Iv = np.asarray(ps["inertia"], float)
            if Iv.shape == (3,):
                Iv = np.r_[Iv, 0, 0, 0]
            if Iv.shape != (6,):
                raise ValueError(f"부품 '{name}'.inertia: [Ixx, Iyy, Izz] 또는 [Ixx, Iyy, Izz, Ixy, Ixz, Iyz]")
            ixx, iyy, izz, ixy, ixz, iyz = Iv * L * L
            p.J0 = np.array([[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]])
        if p.mass <= 0:
            raise ValueError(f"부품 '{name}': 질량이 0 입니다 (STEP 형상 또는 mass 를 지정하세요).")
        if np.any(np.linalg.eigvalsh(p.J0) <= 0):
            # point-mass style input: give a tiny inertia so the equations stay regular
            p.J0 = p.J0 + np.eye(3) * max(1e-12, 1e-9 * p.mass)
            p.info["note"] = "관성모멘트 미지정 → 매우 작은 값 사용"
        if tris is not None:
            p.tris = tris - p.cm0
        p.v0 = _vec(ps.get("initial_velocity", [0, 0, 0]), f"부품 '{name}'.initial_velocity") * L
        p.w0 = _vec(ps.get("initial_angular_velocity", [0, 0, 0]), f"부품 '{name}'.initial_angular_velocity") * A
        parts.append(p)
    by_name = {p.name: p for p in parts}

    def part(n, what):
        if n not in by_name:
            raise ValueError(f"{what}: 없는 부품 '{n}' (부품: {', '.join(by_name)})")
        return by_name[n]

    def point(v, what):
        return _vec(v, what) * L

    # ---------------- joints ----------------
    joints, ic_disp, ic_vel = [], [], []
    for k, js in enumerate(cfg.get("joints") or []):
        name = str(js.get("name", f"joint{k + 1}"))
        kind = str(js.get("type", "")).lower()
        pi, pj = part(js.get("i"), f"조인트 '{name}'.i"), part(js.get("j", "ground"), f"조인트 '{name}'.j")
        loc = point(js.get("location"), f"조인트 '{name}'.location")
        if kind in ("universal", "perpendicular"):
            # two perpendicular axes: I z (on part i) and J z (on part j)
            if "axis_i" in js or "axis_j" in js:
                ai = _vec(js.get("axis_i"), f"조인트 '{name}'.axis_i")
                aj = _vec(js.get("axis_j"), f"조인트 '{name}'.axis_j")
            else:
                F0 = frame_from_axis(js.get("axis", [0, 0, 1]), js.get("xaxis"))
                ai, aj = F0[:, 2], F0[:, 0]
            if abs(ai @ aj) > 1e-6 * np.linalg.norm(ai) * np.linalg.norm(aj):
                raise ValueError(f"조인트 '{name}': axis_i 와 axis_j 는 서로 수직이어야 합니다.")
            Fi, Fj = frame_from_axis(ai, aj), frame_from_axis(aj, ai)
        else:
            Fi = Fj = frame_from_axis(js.get("axis", [0, 0, 1]), js.get("xaxis"))
        jt = Joint(name, kind, make_marker(pi, loc, Fi.copy(), name + ".I"), make_marker(pj, loc, Fj.copy(), name + ".J"))
        # global axes -> body frames (body frames are global-aligned at assembly)
        joints.append(jt)
        for key, dof, sc in (("initial_angle", "rotation", A), ("initial_displacement", "translation", L)):
            if key in js:
                ic_disp.append(FixedValue(jt, dof, float(js[key]) * sc))
        if "initial_velocity" in js:
            dof = "rotation" if kind in FREE_ROTATION and kind not in FREE_TRANSLATION else \
                js.get("initial_velocity_dof", "translation")
            ic_vel.append((jt, dof, float(js["initial_velocity"]) * (A if dof == "rotation" else L)))
    jmap = {j.name: j for j in joints}

    # ---------------- motions ----------------
    motions = []
    for k, ms in enumerate(cfg.get("motions") or []):
        name = str(ms.get("name", f"motion{k + 1}"))
        if ms.get("joint") not in jmap:
            raise ValueError(f"모션 '{name}': 없는 조인트 '{ms.get('joint')}'")
        jt = jmap[ms["joint"]]
        dof = str(ms.get("type", "rotation" if jt.kind in FREE_ROTATION else "translation")).lower()
        motions.append(Motion(name, jt, dof, ms.get("function", "0"), units))

    # ---------------- forces ----------------
    elements = []
    for k, fs in enumerate(cfg.get("forces") or []):
        name = str(fs.get("name", f"force{k + 1}"))
        kind = str(fs.get("type", "")).lower()
        w = f"힘 '{name}'"
        if kind in ("spring", "sforce"):
            pi, pj = part(fs.get("i"), w + ".i"), part(fs.get("j", "ground"), w + ".j")
            Pi = point(fs.get("i_point"), w + ".i_point")
            Pj = point(fs.get("j_point"), w + ".j_point")
            mi, mj = make_marker(pi, Pi), make_marker(pj, Pj)
            if kind == "spring":
                L0 = float(fs.get("free_length", np.linalg.norm(Pi - Pj) / L))
                elements.append(Spring(name, mi, mj, float(fs.get("k", 0)), float(fs.get("c", 0)), L0,
                                       float(fs.get("preload", 0)), units))
            else:
                elements.append(SForce(name, mi, mj, fs.get("function", "0"), units))
        elif kind in ("torsion_spring", "bushing"):
            pi, pj = part(fs.get("i"), w + ".i"), part(fs.get("j", "ground"), w + ".j")
            loc = point(fs.get("location"), w + ".location")
            F = frame_from_axis(fs.get("axis", [0, 0, 1]), fs.get("xaxis"))
            mi, mj = make_marker(pi, loc, F), make_marker(pj, loc, F)
            if kind == "torsion_spring":
                elements.append(TorsionSpring(name, mi, mj, float(fs.get("kt", 0)), float(fs.get("ct", 0)),
                                              float(fs.get("preload", 0)), float(fs.get("angle0", 0)), units))
            else:
                z3 = [0, 0, 0]
                elements.append(Bushing(name, mi, mj, fs.get("K", z3), fs.get("C", z3), fs.get("KT", z3),
                                        fs.get("CT", z3), units))
        elif kind in ("force", "torque"):
            p = part(fs.get("part"), w + ".part")
            P = point(fs.get("point", (p.cm0 / L).tolist()), w + ".point")
            comps = fs.get("function", fs.get("value", ["0", "0", "0"]))
            if len(comps) != 3:
                raise ValueError(f"{w}: function 은 [fx, fy, fz] 3개 식입니다.")
            elements.append(VectorLoad(name, kind, make_marker(p, P), comps, str(fs.get("frame", "ground")), units))
        elif kind == "contact":
            sp = fs.get("sphere") or {}
            p1 = part(sp.get("part"), w + ".sphere.part")
            m1 = make_marker(p1, point(sp.get("center"), w + ".sphere.center"))
            r1 = float(sp["radius"]) * L
            if "plane" in fs:
                pl = fs["plane"]
                p2 = part(pl.get("part", "ground"), w + ".plane.part")
                m2 = make_marker(p2, point(pl.get("point"), w + ".plane.point"),
                                 frame_from_axis(pl.get("normal", [0, 0, 1])))
                other, r2 = "plane", 0.0
            elif "sphere2" in fs:
                s2 = fs["sphere2"]
                p2 = part(s2.get("part", "ground"), w + ".sphere2.part")
                m2 = make_marker(p2, point(s2.get("center"), w + ".sphere2.center"))
                other, r2 = "sphere", float(s2["radius"]) * L
            else:
                raise ValueError(f"{w}: plane 또는 sphere2 를 지정하세요.")
            elements.append(Contact(name, m1, r1, m2, other, r2, float(fs.get("stiffness", 1e5)),
                                    float(fs.get("exponent", 2.2)), float(fs.get("damping", 10.0)),
                                    float(fs.get("penetration", 0.1)), float(fs.get("mu_static", 0.0)),
                                    float(fs.get("mu_dynamic", 0.0)), float(fs.get("v_static", 0.1)),
                                    float(fs.get("v_dynamic", 1.0)), units))
        else:
            raise ValueError(f"{w}: 알 수 없는 type '{kind}' "
                             "(spring, torsion_spring, bushing, sforce, force, torque, contact)")

    # ---------------- measured points (requests) ----------------
    markers = []
    for k, ms in enumerate(cfg.get("markers") or cfg.get("requests") or []):
        p = part(ms.get("part"), f"마커 {k + 1}")
        markers.append(make_marker(p, point(ms.get("point"), f"마커 {k + 1}.point"), name=ms.get("name", f"marker{k + 1}")))

    sysm = MBSystem(parts, joints, motions, elements, g, units, M.get("name", "model"))
    sysm.markers = markers
    sysm.ic_disp, sysm.ic_vel = ic_disp, ic_vel
    pts = [p.cm0 for p in parts[1:]] + [j.mi.s + (j.mi.part.cm0 if not j.mi.part.is_ground else 0) for j in joints]
    for p in parts:
        if p.tris is not None:
            pts += list((p.tris.reshape(-1, 3) + (p.cm0 if not p.is_ground else 0))[::50])
    pts = np.array(pts)
    sysm.size = float(max(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)), 10 * L)) if len(pts) else 1.0
    return sysm
