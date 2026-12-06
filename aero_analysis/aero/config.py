"""입력 파일(YAML/JSON) 읽기, 기본값 채우기, 유동 상태 계산."""
import copy
import json
import os

import numpy as np

from . import atmosphere as atm

DEFAULTS = {
    "geometry": {
        "step_file": None,
        "unit_scale": 1.0,          # STEP 좌표 × unit_scale = [m]  (mm 파일이면 0.001)
        "fuse": True,               # 여러 솔리드를 하나로 합침(날개+동체 등)
        "heal": False,              # OCC 형상 치유(열린 면/틈이 있을 때 True)
        "mesh": {
            "size_min": None,       # [m] 미지정 시 형상 중간 치수의 0.4 %
            "size_max": None,       # [m] 미지정 시 형상 중간 치수의 5 %
            "curvature_points": 20, # 곡률 기반 세분화(원 한 바퀴당 요소 수, 0 = 끔)
            "max_panels": 8000,     # 패널 수 상한(초과 시 자동으로 굵게 다시 생성). 메모리 ≈ 16·N² byte
            "refine": [],           # 국부 세분화 영역 (roi 와 같은 형식 + mesh_size)
        },
    },
    "flow": {
        "mach": None,               # mach 또는 velocity 중 하나
        "velocity": None,           # [m/s]
        "altitude": 0.0,            # [m] ISA
        "temperature": None,        # [K]  (지정 시 ISA 값을 덮어씀)
        "pressure": None,           # [Pa]
        "density": None,            # [kg/m^3]
        "viscosity": None,          # [Pa s]
        "alpha": 0.0,               # [deg] 받음각
        "beta": 0.0,                # [deg] 옆미끄럼각
        "alpha_sweep": None,        # [deg] 리스트 → 받음각 스윕
    },
    "reference": {
        "area": None,               # [m^2] 숫자 | planform(위 투영, 미지정 기본) | frontal(정면 투영)
        "chord": None,              # [m]   미지정 시 x 방향 길이
        "span": None,               # [m]   미지정 시 y 방향 폭
        "moment_center": None,      # [m]   미지정 시 형상 중심
    },
    "analysis": {
        "method": "auto",           # auto | panel | newtonian
        "lifting": True,            # 패널법: 뒷전 Kutta 조건 + 후류
        "te_max_wedge_deg": 60.0,   # 이 각도보다 뾰족한 모서리 → 뒷전 후보
        "te_region": None,          # 뒷전을 찾을 상자 리스트 [{min:[..], max:[..]}]
        "wake_length": 30.0,        # 후류 길이 (형상 크기의 배수)
        "junction": "trim",         # trim: 동체에 닿은 뒷전 모서리의 후류 제외 | none
        "junction_trim_edges": 1,   # 접합부에서 제외할 뒷전 모서리 수(안쪽부터)
        "wake_direction": "body",   # body(+x축, 받음각 스윕에서 LU 재사용) | freestream
        "compressibility": "karman-tsien",   # karman-tsien | prandtl-glauert | none
        "newtonian_shadow": "zero", # zero | vacuum(-1/M^2)
        "viscous": True,            # 평판 마찰 상관식으로 표면마찰 추가
        "transition_re": 5.0e5,     # 천이 Re_x (0 → 완전 난류)
        "gradient_max_angle_deg": 75.0,
        # 지면 효과 (자동차 등): 영상법, 움직이는 지면. α = 0 에서만
        "ground": {"enabled": False, "z": 0.0},
        # 경험적 후면(base) 압력: 뒤를 향한 면에 박리 후류 압력을 지정 (퍼텐셜 유동은 박리를 못 봄)
        "base_pressure": {"enabled": False, "cp": -0.2, "max_angle_deg": 30.0},
    },
    "roi": [],
    "output": {
        "dir": "results",
        "dpi": 150,
        "show": False,
        "plots": ["surface", "roi", "sections", "loads", "distribution", "sweep", "cf"],
        "sections": [],
        "distribution": [],
        "save_panels_csv": True,
        "save_figures": True,       # 그림을 PNG 로 저장
    },
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path_or_dict):
    """YAML/JSON 경로 또는 dict → 기본값이 채워진 설정 dict."""
    if isinstance(path_or_dict, dict):
        raw, base_dir = path_or_dict, os.getcwd()
    else:
        base_dir = os.path.dirname(os.path.abspath(path_or_dict))
        with open(path_or_dict, encoding="utf-8") as f:
            text = f.read()
        if path_or_dict.lower().endswith((".yaml", ".yml")):
            import yaml
            raw = yaml.safe_load(text)
        else:
            raw = json.loads(text)
    cfg = _merge(DEFAULTS, raw)
    # 상대 경로는 설정 파일 위치 기준
    step = cfg["geometry"]["step_file"]
    if step is None:
        raise ValueError("geometry.step_file 을 지정하세요.")
    if not os.path.isabs(step):
        cfg["geometry"]["step_file"] = os.path.normpath(os.path.join(base_dir, step))
    if not os.path.isabs(cfg["output"]["dir"]):
        cfg["output"]["dir"] = os.path.normpath(os.path.join(base_dir, cfg["output"]["dir"]))
    f = cfg["flow"]
    if (f["mach"] is None) == (f["velocity"] is None):
        raise ValueError("flow.mach 와 flow.velocity 중 정확히 하나를 지정하세요.")
    if cfg["analysis"]["method"] not in ("auto", "panel", "newtonian"):
        raise ValueError("analysis.method 는 auto | panel | newtonian")
    names = [r.get("name") for r in cfg["roi"]]
    if len(set(names)) != len(names) or None in names:
        raise ValueError("roi 항목마다 서로 다른 name 이 필요합니다.")
    return cfg


def flow_state(flow):
    """유동 입력 → 자유류 상태 dict (SI)."""
    T, p, rho = atm.isa(float(flow["altitude"]))
    if flow["temperature"] is not None:
        T = float(flow["temperature"])
    if flow["pressure"] is not None:
        p = float(flow["pressure"])
    rho = float(flow["density"]) if flow["density"] is not None else p / (atm.R_AIR * T)
    if flow["density"] is not None and flow["pressure"] is None:
        p = rho * atm.R_AIR * T
    mu = float(flow["viscosity"]) if flow["viscosity"] is not None else atm.sutherland_mu(T)
    a = atm.speed_of_sound(T)
    if flow["mach"] is not None:
        M = float(flow["mach"])
        V = M * a
    else:
        V = float(flow["velocity"])
        M = V / a
    return {"T": T, "p": p, "rho": rho, "mu": mu, "a": a, "V": V, "M": M,
            "q": 0.5 * rho * V * V, "gamma": atm.GAMMA}


def freestream_dir(alpha_deg, beta_deg):
    """기체 좌표계(x: 기수→꼬리, y: 오른쪽, z: 위)에서 자유류 방향 단위벡터."""
    a, b = np.radians(alpha_deg), np.radians(beta_deg)
    return np.array([np.cos(a) * np.cos(b), -np.sin(b), np.sin(a) * np.cos(b)])
