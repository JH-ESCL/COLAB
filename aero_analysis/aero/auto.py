"""'auto' 설정값을 형상(메시)에 맞게 정하기 — 어떤 형상이든 같은 설정으로 해석할 수 있게.

  analysis.lifting = auto              → 하류를 향한 날카로운 뒷전이 충분히 있으면 양력 해석(Kutta + 후류)
  analysis.base_pressure.enabled = auto → 뒤를 향한 뭉툭한 면(박리 후류)이 정면 면적의 5 % 이상이면 켬
  reference.area = None / auto          → 양력 해석이면 위 투영(planform), 아니면 정면 투영(frontal)
  analysis.ground.z = auto              → 형상 최저점에서 국부 패널 크기만큼 아래
"""
import copy

import numpy as np

BASE_MIN_FRACTION = 0.05      # 후면 모델을 켜는 뒤 향한 면적 / 정면 면적
TE_MIN_FRACTION = 0.05        # 양력 해석을 켜는 뒷전 총길이 / 형상 길이


def is_auto(v):
    return isinstance(v, str) and v.lower() == "auto"


def is_contact(v):
    return isinstance(v, str) and v.lower() == "contact"


def remove_ground_contact(mesh, log=print):
    """지면에 붙은 바닥면(최저점 높이의 아래 향한 패널)을 뺀 메시와 지면 z.

    바닥면을 빼면 형상 + 거울상이 하나의 닫힌 물체가 되므로 영상법이 그대로 성립합니다.
    """
    z0 = float(mesh.nodes[:, 2].min())
    tol = 1e-4 * mesh.length
    on = (mesh.verts[:, :, 2].max(1) < z0 + tol) & (mesh.normal[:, 2] < -0.99)
    if not on.any():
        log("  [주의] 지면에 붙은 바닥면을 찾지 못했습니다 (바닥이 평평하지 않음). 지면을 최저점 바로 아래에 둡니다.")
        return mesh, auto_ground_z(mesh)
    log(f"  지면 접촉: 바닥면 패널 {on.sum()}개 (면적 {mesh.area[on].sum():.4g} m²) 제거, 지면 z = {z0:.4g} m")
    return mesh.subset(~on), z0


def trailing_edge_length(mesh, cfg):
    from .panel import find_trailing_edges
    c = copy.deepcopy(cfg)
    c["analysis"]["lifting"] = True
    te, _ = find_trailing_edges(mesh, c)
    if len(te) == 0:
        return 0, 0.0
    d = mesh.nodes[te[:, 1]] - mesh.nodes[te[:, 0]]
    return len(te), float(np.linalg.norm(d, axis=1).sum())


def rear_fraction(mesh, max_angle_deg):
    """(뒤를 향한 면적, 정면 투영 면적). 자유류 = +x."""
    nx = mesh.normal[:, 0]
    rear = mesh.area[nx > np.cos(np.radians(max_angle_deg))].sum()
    frontal = (mesh.area * np.clip(-nx, 0, None)).sum()
    return float(rear), float(frontal)


def auto_ground_z(mesh):
    """최저점 아래로 바닥 근처 패널 크기만큼 띄운 지면 높이."""
    z = mesh.centroid[:, 2]
    low = np.argsort(z)[: max(10, mesh.n // 200)]
    h = float(np.sqrt(mesh.area[low].mean()))
    return float(mesh.nodes[:, 2].min()) - h


def resolve(cfg, mesh, method, log=print):
    """auto 값을 정한 설정 사본을 돌려줍니다 (원본은 그대로)."""
    cfg = copy.deepcopy(cfg)
    a, ref = cfg["analysis"], cfg["reference"]
    notes = []
    if is_auto(a.get("lifting")):
        if method != "panel":
            a["lifting"] = False
        else:
            n, L = trailing_edge_length(mesh, cfg)
            a["lifting"] = bool(n and L >= TE_MIN_FRACTION * mesh.length)
            notes.append(f"양력 해석 {'켬' if a['lifting'] else '끔'} "
                         f"(날카로운 뒷전 {n}개, 길이 {L:.3g} m / 형상 길이 {mesh.length:.3g} m)")
    bp = a.setdefault("base_pressure", {})
    if is_auto(bp.get("enabled")):
        rear, frontal = rear_fraction(mesh, bp.get("max_angle_deg", 30.0))
        frac = rear / frontal if frontal > 0 else 0.0
        bp["enabled"] = bool(method == "panel" and frac >= BASE_MIN_FRACTION)
        if method == "panel":
            notes.append(f"후면(박리) 압력 모델 {'켬' if bp['enabled'] else '끔'} "
                         f"(뒤 향한 면 {rear:.3g} m² = 정면 면적의 {100 * frac:.0f} %)")
    if ref.get("area") is None or is_auto(ref.get("area")):
        ref["area"] = "planform" if a.get("lifting") else "frontal"
        notes.append(f"기준 면적 {'위 투영(planform)' if ref['area'] == 'planform' else '정면 투영(frontal)'}")
    g = a.setdefault("ground", {})
    if g.get("enabled") and is_auto(g.get("z")):
        g["z"] = auto_ground_z(mesh)
        notes.append(f"지면 z = {g['z']:.4g} m (형상 최저점 바로 아래)")
    elif g.get("enabled") and is_contact(g.get("z")):
        notes.append(f"지면 z = {float(mesh.nodes[:, 2].min()):.4g} m (형상 최저점, 땅에 붙은 바닥면 제거)")
    for s in notes:
        log("  [자동] " + s)
    return cfg


def detect_body_type(mesh, cfg):
    """형상 종류 추정 (GUI 안내용): aircraft | bluff | streamlined."""
    n, L = trailing_edge_length(mesh, cfg)
    if n and L >= TE_MIN_FRACTION * mesh.length:
        return "aircraft"
    rear, frontal = rear_fraction(mesh, 30.0)
    return "bluff" if frontal > 0 and rear / frontal >= BASE_MIN_FRACTION else "streamlined"
