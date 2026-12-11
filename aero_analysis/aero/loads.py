"""하중 적분, 무차원 계수, 단면 Cp, 축방향 하중 분포.

좌표계(기체/형상 좌표): x 기수→꼬리(하류), y 오른쪽 날개, z 위.
바람 축: 항력 D = 자유류 방향, 양력 L = 자유류에 수직(x-z 면, 위쪽 +), 옆힘 Y = L × D (오른쪽 +).
모멘트(일반적인 비행역학 부호):
  Cl (롤)  = -Mx/(q S b)   오른쪽 날개 내려가면 +
  Cm (피치) = +My/(q S c)   기수 들면 +
  Cn (요)  = -Mz/(q S b)   기수 오른쪽이면 +
"""
import numpy as np

AXES = {"x": 0, "y": 1, "z": 2}


def wind_axes(alpha_deg, vhat):
    a = np.radians(alpha_deg)
    eD = vhat
    eL = np.array([-np.sin(a), 0.0, np.cos(a)])
    eY = np.cross(eL, eD)
    return eD, eL, eY


def panel_forces(mesh, cp, tau, q):
    """패널별 압력 힘, 마찰 힘 [N]."""
    Fp = -(q * cp * mesh.area)[:, None] * mesh.normal
    Ff = tau * mesh.area[:, None] if tau is not None else np.zeros_like(Fp)
    return Fp, Ff


def coefficients(mesh, mask, Fp, Ff, ref, q, alpha, vhat):
    S, c, b = ref["area"], ref["chord"], ref["span"]
    r = mesh.centroid[mask] - np.asarray(ref["moment_center"])
    eD, eL, eY = wind_axes(alpha, vhat)
    out = {"panels": int(mask.sum()), "area": float(mesh.area[mask].sum())}
    for tag, F in (("p", Fp[mask]), ("f", Ff[mask]), ("", Fp[mask] + Ff[mask])):
        Ft = F.sum(0)
        Mt = np.cross(r, F).sum(0)
        k = "_" + tag if tag else ""
        out["CL" + k] = float(Ft @ eL / (q * S))
        out["CD" + k] = float(Ft @ eD / (q * S))
        out["CY" + k] = float(Ft @ eY / (q * S))
        if not tag:
            out["CX"], out["CYb"], out["CZ"] = (Ft / (q * S)).tolist()
            out["Cl"] = float(-Mt[0] / (q * S * b))
            out["Cm"] = float(Mt[1] / (q * S * c))
            out["Cn"] = float(-Mt[2] / (q * S * b))
            out["F"] = Ft.tolist()
            out["M"] = Mt.tolist()
            out["L"], out["D"], out["Y"] = float(Ft @ eL), float(Ft @ eD), float(Ft @ eY)
    out["L/D"] = out["CL"] / out["CD"] if abs(out["CD"]) > 1e-12 else float("nan")
    return out


def default_reference(mesh, ref):
    lo, hi = mesh.bbox
    ref = dict(ref)
    if ref["area"] is None or ref["area"] == "planform":
        # 위에서 본 투영 면적 (z-법선 성분이 + 인 패널)
        nz = mesh.normal[:, 2]
        ref["area"] = float((mesh.area * np.clip(nz, 0, None)).sum())
    elif ref["area"] == "frontal":
        # 정면(자유류 쪽 -x 방향)에서 본 투영 면적 — 자동차 항력계수 기준
        ref["area"] = float((mesh.area * np.clip(-mesh.normal[:, 0], 0, None)).sum())
    else:
        ref["area"] = float(ref["area"])
    if ref["chord"] is None:
        ref["chord"] = float(hi[0] - lo[0])
    if ref["span"] is None:
        ref["span"] = float(hi[1] - lo[1])
    if ref["moment_center"] is None:
        ref["moment_center"] = ((lo + hi) / 2).tolist()
    return ref


# ------------------------------------------------------------ 단면 Cp
def cut(mesh, mask, axis, pos):
    """평면 (axis = pos)과 ROI 삼각형의 교선 중점, 패널 번호."""
    k = AXES[axis]
    v = mesh.verts[mask]
    idx = np.where(mask)[0]
    d = v[:, :, k] - pos
    s = np.sign(d)
    hit = ~((s > 0).all(1) | (s < 0).all(1))
    pts = []
    for tv, td in zip(v[hit], d[hit]):
        p = []
        for a, b in ((0, 1), (1, 2), (2, 0)):
            if td[a] == td[b]:
                continue
            t = td[a] / (td[a] - td[b])
            if 0.0 <= t <= 1.0:
                p.append(tv[a] + t * (tv[b] - tv[a]))
        pts.append(np.mean(p, 0) if p else tv.mean(0))
    return (np.array(pts) if pts else np.zeros((0, 3))), idx[hit]


def section_curve(mesh, mask, cp, axis, pos):
    """단면 결과 dict. y/z 단면은 x/c 대 Cp (윗면/아랫면), x 단면은 둘레 각 대 Cp."""
    P, ids = cut(mesh, mask, axis, pos)
    if len(ids) == 0:
        return None
    if axis in ("y", "z"):
        tk = 2 if axis == "y" else 1                      # 두께 방향
        x = P[:, 0]
        c0, c1 = x.min(), x.max()
        xc = (x - c0) / max(c1 - c0, 1e-12)
        upper = mesh.normal[ids, tk] >= 0
        o = np.argsort(xc)
        return {"kind": "chord", "xc": xc[o], "cp": cp[ids][o], "upper": upper[o],
                "chord": c1 - c0, "x_le": c0, "pos": pos, "axis": axis, "points": P[o]}
    cen = P.mean(0)
    ang = np.degrees(np.arctan2(P[:, 2] - cen[2], P[:, 1] - cen[1]))
    o = np.argsort(ang)
    return {"kind": "around", "angle": ang[o], "cp": cp[ids][o], "pos": pos, "axis": axis,
            "points": P[o]}


# ------------------------------------------------------------ 축 방향 하중 분포
def distribution(mesh, mask, Fp, Ff, axis, bins, alpha, vhat, q):
    k = AXES[axis]
    c = mesh.centroid[mask, k]
    if len(c) == 0:
        return None
    edges = np.linspace(c.min(), c.max(), bins + 1)
    w = np.diff(edges)
    i = np.clip(np.digitize(c, edges) - 1, 0, bins - 1)
    F = (Fp + Ff)[mask]
    eD, eL, eY = wind_axes(alpha, vhat)
    out = {"axis": axis, "s": 0.5 * (edges[1:] + edges[:-1])}
    for name, e in (("lift", eL), ("drag", eD), ("side", eY)):
        out[name] = np.bincount(i, weights=F @ e, minlength=bins) / w     # [N/m]
    out["ccl"] = out["lift"] / q                                          # c·cl [m]
    return out
