"""Input file (YAML / JSON) loading and validation."""
from __future__ import annotations

import json
import os

LENGTH_UNITS = {"m": 1.0, "mm": 1e-3, "cm": 1e-2, "um": 1e-6, "in": 0.0254, "ft": 0.3048}

MATERIAL_LIBRARY = {
    # E [Pa], nu, density [kg/m^3], yield_strength [Pa] (typical values; check your material spec)
    "steel": {"E": 210e9, "nu": 0.30, "density": 7850.0},
    "s275": {"E": 210e9, "nu": 0.30, "density": 7850.0, "yield_strength": 275e6},
    "s355": {"E": 210e9, "nu": 0.30, "density": 7850.0, "yield_strength": 355e6},
    "stainless_steel": {"E": 193e9, "nu": 0.29, "density": 8000.0, "yield_strength": 215e6},
    "aluminum": {"E": 70e9, "nu": 0.33, "density": 2700.0},
    "al6061": {"E": 68.9e9, "nu": 0.33, "density": 2700.0, "yield_strength": 276e6},
    "al7075": {"E": 71.7e9, "nu": 0.33, "density": 2810.0, "yield_strength": 503e6},
    "titanium": {"E": 113.8e9, "nu": 0.342, "density": 4430.0, "yield_strength": 880e6},
    "cast_iron": {"E": 110e9, "nu": 0.26, "density": 7200.0},
    "copper": {"E": 117e9, "nu": 0.34, "density": 8960.0, "yield_strength": 70e6},
    "abs": {"E": 2.2e9, "nu": 0.35, "density": 1050.0, "yield_strength": 40e6},
}


def load_config(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.lower().endswith(".json"):
        cfg = json.loads(text)
    else:
        import yaml
        cfg = yaml.safe_load(text)
    if not isinstance(cfg, dict):
        raise ValueError("입력 파일 형식이 올바르지 않습니다.")
    cfg["_base_dir"] = os.path.dirname(os.path.abspath(path))
    return normalize(cfg)


def _num(v, what):
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what}: 숫자가 필요합니다 (입력값: {v!r})") from None


def normalize(cfg):
    base = cfg.get("_base_dir", ".")
    g = cfg.get("geometry") or {}
    if "step_file" not in g:
        raise ValueError("geometry.step_file 에 STEP 파일 경로를 지정하세요.")
    step = g["step_file"]
    g["step_file"] = step if os.path.isabs(step) else os.path.join(base, step)
    unit = str(g.get("unit", "mm")).lower()
    if unit not in LENGTH_UNITS:
        raise ValueError(f"geometry.unit '{unit}' 는 지원하지 않습니다. {list(LENGTH_UNITS)}")
    g["unit"] = unit
    g["scale"] = LENGTH_UNITS[unit]
    cfg["geometry"] = g

    m = cfg.get("mesh") or {}
    m["order"] = int(m.get("order", 2))
    if "size" in m:
        m["size"] = _num(m["size"], "mesh.size")
    cfg["mesh"] = m

    mats = cfg.get("materials") or cfg.get("material")
    if mats is None:
        raise ValueError("materials 에 재료 물성을 지정하세요 (예: - {name: steel}).")
    if isinstance(mats, dict):
        mats = [mats]
    out = []
    for i, mt in enumerate(mats):
        mt = dict(mt)
        lib = MATERIAL_LIBRARY.get(str(mt.get("library", mt.get("name", ""))).lower())
        for k in ("E", "nu", "density"):
            if k not in mt:
                if lib is None:
                    raise ValueError(f"재료 {i + 1}: '{k}' 가 없습니다 (또는 라이브러리 이름 {list(MATERIAL_LIBRARY)} 사용).")
                mt[k] = lib[k]
            mt[k] = _num(mt[k], f"재료 {i + 1}.{k}")
        if "yield_strength" not in mt and lib is not None and "yield_strength" in lib:
            mt["yield_strength"] = lib["yield_strength"]
        if "yield_strength" in mt:
            mt["yield_strength"] = _num(mt["yield_strength"], f"재료 {i + 1}.yield_strength")
        if not (0 <= mt["nu"] < 0.5):
            raise ValueError(f"재료 {i + 1}: 포아송비 nu 는 0 ~ 0.5 미만이어야 합니다.")
        mt.setdefault("name", f"material_{i + 1}")
        out.append(mt)
    cfg["materials"] = out

    cfg["constraints"] = cfg.get("constraints") or []
    cfg["loads"] = cfg.get("loads") or []
    cfg["probes"] = cfg.get("probes") or []

    d = cfg.get("damping") or {"type": "modal", "ratio": 0.02}
    d["type"] = str(d.get("type", "modal")).lower()
    if d["type"] not in ("modal", "rayleigh", "none"):
        raise ValueError("damping.type 은 modal / rayleigh / none 중 하나입니다.")
    cfg["damping"] = d

    a = cfg.get("analysis") or {}
    if not any(k in a for k in ("static", "modal", "transient", "harmonic")):
        raise ValueError("analysis 에 static / modal / transient / harmonic 중 하나 이상을 지정하세요.")
    for k in ("static", "modal", "transient", "harmonic"):
        if a.get(k) is True:
            a[k] = {}
        elif a.get(k) is False:
            a.pop(k)
    if "transient" in a:
        tr = a["transient"]
        if "end_time" not in tr:
            raise ValueError("analysis.transient.end_time (해석 종료 시간 [s]) 이 필요합니다.")
        tr["end_time"] = _num(tr["end_time"], "end_time")
        tr["method"] = str(tr.get("method", "direct")).lower()
        if tr["method"] not in ("direct", "modal"):
            raise ValueError("analysis.transient.method 는 direct 또는 modal 입니다.")
    if "harmonic" in a:
        h = a["harmonic"]
        if "freq_range" not in h and "frequencies" not in h:
            raise ValueError("analysis.harmonic.freq_range: [f_min, f_max] 가 필요합니다.")
        h["method"] = str(h.get("method", "modal")).lower()
    cfg["analysis"] = a

    o = cfg.get("output") or {}
    od = o.get("dir", "results")
    o["dir"] = od if os.path.isabs(od) else os.path.join(base, od)
    o.setdefault("vtk", True)
    o.setdefault("plots", True)
    o.setdefault("animation", True)
    cfg["output"] = o
    return cfg


TEMPLATE = """\
# =====================================================================
#  동역학 해석 입력 파일 (dynfem)
#  - 좌표/길이는 geometry.unit 단위, 그 외 물리량은 SI (N, Pa, kg/m^3, s)
#  - 면 번호(surfaces)는 `python -m dynfem inspect <STEP>` 로 확인
# =====================================================================
geometry:
  step_file: model.step      # 해석할 3D STEP 파일 (이 파일 기준 상대경로 가능)
  unit: mm                   # 입력 좌표·메시 크기·결과 변위의 길이 단위

mesh:
  size: 5.0                  # 최대 요소 크기 [unit]. 생략 시 모델 크기의 1/20
  order: 2                   # 1: 4절점 사면체, 2: 10절점 사면체 (권장)

materials:
  - name: steel              # 라이브러리 이름(steel, aluminum, al6061, titanium ...) 또는 직접 입력
    # E: 210e9               # 탄성계수 [Pa]
    # nu: 0.3                # 포아송비
    # density: 7850          # 밀도 [kg/m^3]
    # yield_strength: 250e6  # 항복강도 [Pa] (지정 시 안전계수 = 항복강도 / 최대 von Mises 출력)
    # volumes: [1]           # 다물체 모델에서 적용할 볼륨 번호 (생략 시 전체)

constraints:                 # 구속조건 (type: fixed / displacement / symmetry)
  - name: base
    type: fixed
    where: {plane: {axis: x, value: min}}     # x 최소 위치의 평면 = 고정면
  # - name: roller
  #   type: displacement
  #   components: [z]                          # z 방향만 구속
  #   where: {surfaces: [5]}

loads:                       # 하중 (여러 개 가능, 각각 시간함수 time 을 가짐)
  - name: tip_force
    type: force              # 면에 합력[N]을 면적 균등 분포
    where: {plane: {axis: x, value: max}}
    vector: [0, 0, -1000]
    time: {type: half_sine, duration: 0.002}   # 2 ms 반정현 충격
  # - name: pressure
  #   type: pressure         # 압력 [Pa], +는 면을 누르는 방향
  #   value: 1.0e6
  #   where: {surfaces: [7]}
  #   time: {type: ramp, t0: 0, t1: 0.01}
  # - name: torque
  #   type: moment           # 면에 순수 모멘트 [N·m]
  #   vector: [50, 0, 0]
  #   where: {surfaces: [3]}
  #   time: {type: sine, freq: 100}
  # - name: gravity
  #   type: acceleration     # 체적력 (중력 등) [m/s^2]
  #   vector: [0, 0, -9.81]
  # - name: shake
  #   type: base_acceleration  # 구속면 지반 가진 [m/s^2] (결과는 상대응답)
  #   vector: [0, 0, 9.81]
  #   time: {type: csv, file: accel.csv}       # 2열 CSV: 시간, 배율

# 시간함수 종류: constant, step, ramp(t0,t1), pulse(t0,duration), half_sine(duration),
#               triangle(duration), sine/cosine(freq, phase_deg, duration), sweep(f0,f1,duration),
#               table(t:[..], values:[..]), csv(file)

damping:
  type: modal                # modal: 모든 모드 감쇠비 / rayleigh: alpha, beta / none
  ratio: 0.02
  # alpha: 10.0
  # beta: 1.0e-5

analysis:
  static: true               # 하중 크기 그대로 정적해석 (동적 증폭률 비교용)
  modal:
    n_modes: 10              # 고유모드 개수
  transient:
    method: direct           # direct: Newmark 직접적분 / modal: 모드중첩
    end_time: 0.02           # [s]
    # time_step: 1.0e-5      # 생략 시 최고 모드 주기의 1/20 이하로 자동 선정
    # gamma: 0.6             # Newmark 계수. 기본 0.5/0.25(평균가속도, 수치감쇠 없음)
    # beta: 0.3025           # gamma=0.5+a, beta=(1+a)^2/4 로 두면 고주파 수치잡음 감쇠
    output_frames: 100       # VTU 저장 프레임 수
  # harmonic:                # 정상상태 조화가진: 각 하중 크기를 진폭으로 사용 (하중별 phase_deg 지정 가능)
  #   freq_range: [10, 3000] # [Hz]
  #   n_points: 300
  #   method: modal          # modal / direct
  #   loads: [tip_force]     # 가진에 사용할 하중 이름 (생략 시 전체)
  #   load_scale: 1.0        # 진폭 배율
  #   output_frequencies: [500]  # 응력 분포를 추가로 저장할 주파수

probes:                      # 시간이력을 저장할 점 (가장 가까운 절점)
  - name: tip
    point: [100, 5, 5]

output:
  dir: results
  vtk: true                  # ParaView 용 .vtu/.pvd
  plots: true                # PNG 그래프/형상 그림
  animation: true            # 과도응답 GIF 애니메이션
"""
