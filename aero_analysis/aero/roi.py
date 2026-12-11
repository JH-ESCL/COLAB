"""관심 영역(ROI) 선택. 패널 중심이 영역 안이면 포함.

지원 형식 (설정 파일 roi 리스트의 각 항목):
  {name, type: box,      min: [x,y,z], max: [x,y,z]}
  {name, type: sphere,   center: [x,y,z], radius: r}
  {name, type: cylinder, p0: [x,y,z], p1: [x,y,z], radius: r}
  {name, type: faces,    faces: [STEP 면 번호, ...]}     (python run_aero.py cfg --list-faces 로 확인)
  {name, type: all}
선택적으로 normal: [nx,ny,nz], normal_min_dot: 0.0  → 법선이 그 방향을 향한 패널만 (예: 윗면만)
"""
import numpy as np


def select(mesh, roi):
    c = mesh.centroid
    t = roi.get("type", "box")
    if t == "box":
        lo, hi = np.asarray(roi["min"], float), np.asarray(roi["max"], float)
        m = np.all((c >= lo) & (c <= hi), axis=1)
    elif t == "sphere":
        m = np.linalg.norm(c - np.asarray(roi["center"], float), axis=1) <= roi["radius"]
    elif t == "cylinder":
        p0, p1 = np.asarray(roi["p0"], float), np.asarray(roi["p1"], float)
        ax = p1 - p0
        L = np.linalg.norm(ax)
        ax /= L
        s = (c - p0) @ ax
        r = np.linalg.norm((c - p0) - np.outer(s, ax), axis=1)
        m = (s >= 0) & (s <= L) & (r <= roi["radius"])
    elif t == "faces":
        m = np.isin(mesh.face, np.asarray(roi["faces"], np.int64))
    elif t == "all":
        m = np.ones(mesh.n, bool)
    else:
        raise ValueError(f"알 수 없는 ROI 형식: {t}")
    if roi.get("normal") is not None:
        nd = np.asarray(roi["normal"], float)
        m &= mesh.normal @ (nd / np.linalg.norm(nd)) >= roi.get("normal_min_dot", 0.0)
    return m


def select_all(mesh, rois, log=print):
    out = {}
    for r in rois:
        m = select(mesh, r)
        if not m.any():
            log(f"  [경고] ROI '{r['name']}' 에 포함된 패널이 없습니다.")
        out[r["name"]] = m
    return out
