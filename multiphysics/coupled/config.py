"""연동 해석 입력(YAML) 읽기·검증, 단위, 공력 하중 시간이력(동압 배율)."""
from __future__ import annotations

import copy
import os

import numpy as np

LENGTH = {"m": 1.0, "mm": 1e-3, "cm": 1e-2, "in": 0.0254, "ft": 0.3048}
STRUCT_SOLVERS = ("step_fea", "dynfem")     # step_fea: structural_fea/ (mm·N·MPa), dynfem: dynamics_fem/ dynfem run


def _read(path):
    import json

    import yaml

    with open(path, encoding="utf-8") as f:
        return json.load(f) if path.lower().endswith(".json") else yaml.safe_load(f)


def _sub_input(block, base, what):
    """`input:` 이 파일 경로면 읽고 (그 파일 위치를 기준 폴더로), dict 면 그대로 (연동 입력 파일 위치 기준)."""
    src = block.get("input")
    if src is None:
        raise ValueError(f"{what}.input 에 해석 입력(파일 경로 또는 내용)을 지정하세요.")
    if isinstance(src, str):
        p = src if os.path.isabs(src) else os.path.join(base, src)
        return _read(p), os.path.dirname(os.path.abspath(p))
    return copy.deepcopy(src), base


def _abs(path, base):
    return path if os.path.isabs(path) else os.path.normpath(os.path.join(base, path))


def load_coupled_config(path_or_dict, mode=None):
    """연동 입력 → 정리된 dict. 각 솔버 입력의 상대 경로는 절대 경로로 바꿉니다."""
    if isinstance(path_or_dict, dict) and path_or_dict.get("_loaded"):
        cfg = path_or_dict                       # 이미 정리된 설정 (run_coupled 에 그대로 넘긴 경우)
        if mode:
            cfg["coupling"]["mode"] = mode
        return cfg
    if isinstance(path_or_dict, dict):
        raw = copy.deepcopy(path_or_dict)
        base = raw.pop("_base_dir", os.getcwd())
    else:
        raw = _read(path_or_dict)
        base = os.path.dirname(os.path.abspath(path_or_dict))
    for key in ("aero", "mbd", "structure", "coupling"):
        if key not in raw:
            raise ValueError(f"연동 입력에 '{key}' 구역이 없습니다.")
    cfg = {"name": str(raw.get("name", "coupled")), "_base_dir": base, "_loaded": True}

    aero, abase = _sub_input(raw["aero"], base, "aero")
    g = aero.setdefault("geometry", {})
    if g.get("file") and not g.get("step_file"):
        g["step_file"] = g.pop("file")
    if not g.get("step_file"):
        raise ValueError("aero.input.geometry.step_file 을 지정하세요.")
    g["step_file"] = _abs(g["step_file"], abase)
    cfg["aero"] = {"input": aero, "roi": str(raw["aero"].get("roi", "total"))}

    mbd, mbase = _sub_input(raw["mbd"], base, "mbd")
    mbd["_base_dir"] = mbase
    cfg["mbd"] = {"input": mbd}

    st, sbase = _sub_input(raw["structure"], base, "structure")
    st["_base_dir"] = sbase
    solver = str(raw["structure"].get("solver", "step_fea")).lower()
    if solver not in STRUCT_SOLVERS:
        raise ValueError(f"structure.solver '{solver}' 미지원 ({' / '.join(STRUCT_SOLVERS)})")
    if solver == "step_fea":
        if not st.get("step_file"):
            raise ValueError("structure.input.step_file 을 지정하세요 (step_fea).")
        st["step_file"] = _abs(st["step_file"], sbase)
        if not st.get("supports"):
            raise ValueError("structure.input.supports 에 지지 조건을 지정하세요 (step_fea).")
    cfg["structure"] = {"input": st, "solver": solver, "beam_check": raw["structure"].get("beam_check")}

    c = raw["coupling"]
    a2m = c.get("aero_to_mbd") or {}
    m2s = c.get("mbd_to_structure") or {}
    for k in ("part", "point"):
        if k not in a2m:
            raise ValueError(f"coupling.aero_to_mbd.{k} 를 지정하세요.")
    for k in ("joint", "where"):
        if k not in m2s:
            raise ValueError(f"coupling.mbd_to_structure.{k} 를 지정하세요.")
    a2m.setdefault("frame", "part")
    if a2m["frame"] not in ("part", "ground"):
        raise ValueError("coupling.aero_to_mbd.frame 은 part 또는 ground 입니다.")
    a2m["rotation"] = np.asarray(a2m.get("rotation", np.eye(3)), float).reshape(3, 3)
    a2m["history"] = a2m.get("history") or {"type": "constant"}
    m2s.setdefault("structure_side", "j")
    if m2s["structure_side"] not in ("i", "j"):
        raise ValueError("coupling.mbd_to_structure.structure_side 는 i 또는 j 입니다.")
    m2s.setdefault("instants", ["max_force", "max_moment"])
    m2s["translate"] = np.asarray(m2s.get("translate", [0, 0, 0]), float)
    mode = str(mode or c.get("mode", "one_way")).lower().replace("-", "_")
    if mode not in ("one_way", "two_way"):
        raise ValueError("coupling.mode 는 one_way 또는 two_way 입니다.")
    if mode == "two_way" and solver != "step_fea":
        raise ValueError("양방향(two_way) 연동은 structure.solver: step_fea 에서 지원합니다.")
    at = a2m.get("alpha_table") or {}
    a2m["alpha_table"] = [float(at.get("min", -6.0)), float(at.get("max", 20.0)), float(at.get("step", 2.0))]
    cfg["coupling"] = {"mode": mode, "aero_to_mbd": a2m, "mbd_to_structure": m2s}

    out = raw.get("output") or {}
    cfg["output"] = {"dir": _abs(out.get("dir", "results"), base), "dpi": int(out.get("dpi", 130)),
                     "plots": bool(out.get("plots", True))}
    return cfg


def mbd_length_unit(mbd_input):
    u = ((mbd_input.get("model") or {}).get("units") or {}).get("length", "mm")
    if u not in LENGTH:
        raise ValueError(f"mbd model.units.length '{u}' 미지원")
    return u


def struct_length_unit(st_input, solver="dynfem"):
    if solver == "step_fea":
        return "mm"                           # step_fea 는 항상 mm
    u = str((st_input.get("geometry") or {}).get("unit", "mm")).lower()
    if u not in LENGTH:
        raise ValueError(f"structure geometry.unit '{u}' 미지원")
    return u


# ------------------------------------------------------------------ 동압 배율 시간이력
class LoadHistory:
    """공력 하중 배율 s(t) = q(t)/q0 = (V(t)/V0)^2.

    준정상(quasi-steady) 가정: 비압축성 패널법에서 Cp 는 속도에 무관하므로 하중은 동압에 비례.
      constant  : s = 1
      gust_1cos : V = V0 + dV·(1 − cos(2π(t − t0)/T))/2,  t0 ≤ t ≤ t0 + T  (1-cosine 돌풍)
      table     : time 과 velocity [m/s] 또는 factor 리스트 (선형 보간, 범위 밖은 끝값)
    """

    def __init__(self, spec, V0):
        self.spec, self.V0 = dict(spec), float(V0)
        k = self.kind = str(self.spec.get("type", "constant")).lower()
        if k not in ("constant", "gust_1cos", "table"):
            raise ValueError(f"history.type '{k}' 미지원 (constant / gust_1cos / table)")
        if k == "gust_1cos":
            for key in ("t0", "duration", "dV"):
                if key not in self.spec:
                    raise ValueError(f"history(gust_1cos) 에 '{key}' 가 필요합니다.")
        if k == "table":
            t = np.asarray(self.spec.get("time"), float)
            if "velocity" in self.spec:
                f = (np.asarray(self.spec["velocity"], float) / self.V0) ** 2
            elif "factor" in self.spec:
                f = np.asarray(self.spec["factor"], float)
            else:
                raise ValueError("history(table) 에 velocity 또는 factor 리스트가 필요합니다.")
            if t.ndim != 1 or len(t) != len(f) or len(t) < 2 or np.any(np.diff(t) <= 0):
                raise ValueError("history(table): time 은 증가하는 2개 이상의 값, velocity/factor 와 같은 길이")
            self.t, self.f = t, f

    def velocity(self, t):
        t = np.asarray(t, float)
        if self.kind == "constant":
            return np.full_like(t, self.V0)
        if self.kind == "gust_1cos":
            t0, T, dV = (float(self.spec[k]) for k in ("t0", "duration", "dV"))
            x = np.clip((t - t0) / T, 0.0, 1.0)
            return self.V0 + dV * 0.5 * (1 - np.cos(2 * np.pi * x))
        return self.V0 * np.sqrt(np.maximum(self.factor(t), 0.0))

    def factor(self, t):
        t = np.asarray(t, float)
        if self.kind == "table":
            return np.interp(t, self.t, self.f)
        return (self.velocity(t) / self.V0) ** 2

    def expression(self, end_time, n=None):
        """dynfem mbd 식 문자열 (INTERP 표). constant 는 '1'."""
        if self.kind == "constant":
            return "1"
        if self.kind == "table":
            t = self.t
        else:
            t0, T = float(self.spec["t0"]), float(self.spec["duration"])
            n = n or int(self.spec.get("samples", 81))
            t = np.unique(np.concatenate([[0.0], np.linspace(t0, t0 + T, n), [max(end_time, t0 + T)]]))
            t = t[t >= 0]
        f = self.factor(t)
        return "INTERP(time, " + ", ".join(f"{a:.9g}, {b:.9g}" for a, b in zip(t, f)) + ")"
