"""STEP import, geometry inspection and tetrahedral meshing with gmsh (OpenCASCADE).

Internally everything is in SI (metres). gmsh converts the STEP file to metres
whatever unit the file was written in (Geometry.OCCTargetUnit = "M").
"""
from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass, field

import numpy as np

from .elements import SimplexElement


@contextlib.contextmanager
def gmsh_session(verbose: bool = False):
    import gmsh

    gmsh.initialize(readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 1 if verbose else 0)
    gmsh.option.setNumber("General.Verbosity", 5 if verbose else 1)
    try:
        yield gmsh
    finally:
        gmsh.finalize()


def load_step(gmsh, step_path: str, fragment: bool = True):
    """Import a STEP file; with `fragment`, multi-body models are made conformal (bonded interfaces)."""
    if not os.path.isfile(step_path):
        raise FileNotFoundError(f"STEP 파일을 찾을 수 없습니다: {step_path}")
    gmsh.option.setString("Geometry.OCCTargetUnit", "M")
    gmsh.model.add("model")
    gmsh.model.occ.importShapes(step_path)
    gmsh.model.occ.synchronize()
    vols = gmsh.model.getEntities(3)
    if not vols:
        raise ValueError("STEP 파일에 솔리드(볼륨)가 없습니다. 닫힌 솔리드 형상이 필요합니다.")
    if len(vols) > 1 and fragment:
        # glue touching bodies together so they share nodes on contact faces
        gmsh.model.occ.fragment(vols[:1], vols[1:])
        gmsh.model.occ.removeAllDuplicates()
        gmsh.model.occ.synchronize()


@dataclass
class SurfaceInfo:
    tag: int
    kind: str
    area: float          # m^2
    centroid: np.ndarray  # m
    bbox: np.ndarray      # (2,3) m
    normal: np.ndarray | None  # for planes


@dataclass
class VolumeInfo:
    tag: int
    volume: float
    centroid: np.ndarray
    bbox: np.ndarray


def geometry_info(gmsh):
    surfs, vols = [], []
    for _, tag in gmsh.model.getEntities(2):
        kind = gmsh.model.getType(2, tag)
        area = gmsh.model.occ.getMass(2, tag)
        c = np.array(gmsh.model.occ.getCenterOfMass(2, tag))
        bb = np.array(gmsh.model.getBoundingBox(2, tag)).reshape(2, 3)
        normal = None
        if kind == "Plane":
            lo, hi = gmsh.model.getParametrizationBounds(2, tag)
            mid = 0.5 * (np.array(lo) + np.array(hi))
            normal = np.array(gmsh.model.getNormal(tag, mid))
        surfs.append(SurfaceInfo(tag, kind, area, c, bb, normal))
    for _, tag in gmsh.model.getEntities(3):
        v = gmsh.model.occ.getMass(3, tag)
        c = np.array(gmsh.model.occ.getCenterOfMass(3, tag))
        bb = np.array(gmsh.model.getBoundingBox(3, tag)).reshape(2, 3)
        vols.append(VolumeInfo(tag, v, c, bb))
    return surfs, vols


@dataclass
class Mesh:
    nodes: np.ndarray                 # (n_nodes, 3) metres
    elems: np.ndarray                 # (n_elem, nen) node indices
    elem_volume: np.ndarray           # (n_elem,) volume entity tag of each element
    element: SimplexElement           # volume element
    face_element: SimplexElement      # boundary triangle element
    surf_tris: dict = field(default_factory=dict)   # surface tag -> (n_tri, nen_face) node idx
    surfaces: list = field(default_factory=list)    # SurfaceInfo
    volumes: list = field(default_factory=list)     # VolumeInfo

    @property
    def n_nodes(self):
        return self.nodes.shape[0]

    @property
    def n_dof(self):
        return 3 * self.nodes.shape[0]

    def surface(self, tag):
        for s in self.surfaces:
            if s.tag == tag:
                return s
        raise KeyError(tag)

    def boundary_triangles(self):
        """All boundary triangles (corner nodes only), for plotting."""
        vi = self.face_element.vertex_indices()
        tris = [t[:, vi] for t in self.surf_tris.values() if len(t)]
        return np.vstack(tris) if tris else np.zeros((0, 3), int)


def build_mesh(step_path: str, size: float | None, order: int = 2, min_size: float | None = None,
               curvature_points: int = 12, optimize: bool = True, verbose: bool = False) -> Mesh:
    """Mesh the STEP solid(s) with tetrahedra. `size` and `min_size` are in metres."""
    if order not in (1, 2):
        raise ValueError("mesh.order 는 1 또는 2 이어야 합니다.")
    with gmsh_session(verbose) as gmsh:
        load_step(gmsh, step_path)
        surfaces, volumes = geometry_info(gmsh)
        if not size:
            bb = np.array(gmsh.model.getBoundingBox(-1, -1)).reshape(2, 3)
            size = float(np.linalg.norm(bb[1] - bb[0])) / 20.0
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min_size if min_size else size / 5.0)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", curvature_points)
        gmsh.option.setNumber("Mesh.ElementOrder", order)
        gmsh.option.setNumber("Mesh.SecondOrderLinear", 0)  # midside nodes on the CAD surface
        gmsh.option.setNumber("Mesh.Optimize", 1 if optimize else 0)
        gmsh.option.setNumber("Mesh.HighOrderOptimize", 1 if (optimize and order == 2) else 0)
        gmsh.model.mesh.generate(3)

        tags, coords, _ = gmsh.model.mesh.getNodes()
        nodes = coords.reshape(-1, 3)
        index = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
        index[tags.astype(np.int64)] = np.arange(len(tags))

        vol_type = 4 if order == 1 else 11
        tri_type = 2 if order == 1 else 9
        _, _, _, nen, loc, _ = gmsh.model.mesh.getElementProperties(vol_type)
        element = SimplexElement(3, loc)
        _, _, _, nenf, locf, _ = gmsh.model.mesh.getElementProperties(tri_type)
        face_element = SimplexElement(2, locf)

        elems, elem_vol = [], []
        for _, vtag in gmsh.model.getEntities(3):
            etypes, _, enodes = gmsh.model.mesh.getElements(3, vtag)
            for et, en in zip(etypes, enodes):
                if et != vol_type:
                    raise RuntimeError(f"예상하지 못한 3D 요소 타입 {et} (볼륨 {vtag})")
                conn = index[en.astype(np.int64)].reshape(-1, nen)
                elems.append(conn)
                elem_vol.append(np.full(len(conn), vtag))
        elems = np.vstack(elems)
        elem_vol = np.concatenate(elem_vol)

        surf_tris = {}
        for _, stag in gmsh.model.getEntities(2):
            etypes, _, enodes = gmsh.model.mesh.getElements(2, stag)
            conn = [index[en.astype(np.int64)].reshape(-1, nenf) for et, en in zip(etypes, enodes) if et == tri_type]
            surf_tris[stag] = np.vstack(conn) if conn else np.zeros((0, nenf), int)

    # drop nodes not used by volume elements (e.g. orphan geometry points)
    used = np.zeros(len(nodes), bool)
    used[elems.ravel()] = True
    if not used.all():
        remap = np.full(len(nodes), -1, dtype=np.int64)
        remap[used] = np.arange(used.sum())
        nodes = nodes[used]
        elems = remap[elems]
        surf_tris = {k: remap[v] for k, v in surf_tris.items()}
    # surfaces internal to multi-body fragments are kept but simply not loaded
    mesh = Mesh(nodes, elems, elem_vol, element, face_element, surf_tris, surfaces, volumes)
    mesh.size = size
    return mesh


def inspect_step(step_path: str, verbose: bool = False, with_surface_mesh: bool = False, fragment: bool = True):
    """Geometry info; optionally a coarse surface triangulation per face for plotting."""
    with gmsh_session(verbose) as gmsh:
        load_step(gmsh, step_path, fragment=fragment)
        surfs, vols = geometry_info(gmsh)
        tri = None
        if with_surface_mesh:
            bb = np.array(gmsh.model.getBoundingBox(-1, -1)).reshape(2, 3)
            gmsh.option.setNumber("Mesh.MeshSizeMax", float(np.linalg.norm(bb[1] - bb[0])) / 40)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)
            gmsh.model.mesh.generate(2)
            tags, coords, _ = gmsh.model.mesh.getNodes()
            index = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
            index[tags.astype(np.int64)] = np.arange(len(tags))
            tri = {"nodes": coords.reshape(-1, 3), "faces": {}}
            for _, stag in gmsh.model.getEntities(2):
                etypes, _, enodes = gmsh.model.mesh.getElements(2, stag)
                conn = [index[en.astype(np.int64)].reshape(-1, 3) for et, en in zip(etypes, enodes) if et == 2]
                if conn:
                    tri["faces"][stag] = np.vstack(conn)
        return surfs, vols, tri
