"""GUI 와 무관한 부분: 해석 종류 정의, 입력 파일 읽기·쓰기, 실행 명령 만들기, 결과 요약·비교.

각 해석은 이 저장소의 솔버를 **그대로** 명령행으로 실행합니다 (별도 프로세스).

    구조 (정적)        structural_fea/step_fea.py   STEP -c 하중.json -o 결과폴더
    구조 동역학 (FEM)  dynamics_fem: python -m dynfem run 입력.yaml
    다물체 동역학      dynamics_fem: python -m dynfem mbd 입력.yaml
    공력              aero_analysis/run_aero.py 입력.yaml --out 결과폴더
    연동 (단/양방향)   multiphysics/run_coupled.py 입력.yaml --mode one_way|two_way --out 결과폴더

GUI 에서 고친 입력은 결과 폴더의 `_gui_input.yaml` (step_fea 는 `_gui_input.json`) 로 저장되고, 그 파일로 해석합니다.
입력 안의 상대 경로(STEP 등)는 원래 입력 파일 위치 기준의 절대 경로로 바꿔 저장하므로 어디서 실행해도 같습니다.
"""
from __future__ import annotations

import copy
import json
import math
import os
import sys
from dataclasses import dataclass, field

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_RUNS_DIR = os.path.join(REPO, "gui_runs")

# 입력 안에서 파일 경로로 보는 키 (값이 상대 경로이고 그 파일이 있으면 절대 경로로 바꿈)
PATH_KEYS = {"step_file", "step", "file", "input", "stl_file"}
RUN_INPUT_YAML = "_gui_input.yaml"
RUN_INPUT_JSON = "_gui_input.json"


# --------------------------------------------------------------------------- 해석 종류

@dataclass
class Example:
    label: str
    path: str                      # 저장소 기준 상대 경로
    step: str | None = None        # step_fea 처럼 입력에 형상 경로가 없을 때의 STEP


@dataclass
class Solver:
    key: str
    title: str                     # 화면 이름
    group: str                     # "단독" / "연동"
    workdir: str                   # 실행 폴더 (저장소 기준)
    description: str
    examples: list = field(default_factory=list)
    fmt: str = "yaml"              # 입력 파일 형식


SOLVERS = {
    "structure": Solver(
        "structure", "구조 해석 (정적 FEM)", "단독", "structural_fea",
        "STEP 3D 선형 정적 구조 해석 (step_fea, Tet10). 단위 N·mm·MPa. "
        "면 선택: faces(면 번호) / plane([축, 값]) / box([x0,y0,z0,x1,y1,z1]).",
        [Example("L형 브래킷", "structural_fea/example_loads.json", "structural_fea/bracket.step"),
         Example("H형강 캔틸레버 (20 kN)", "structural_fea/hbeam_캔틸레버.json", "structural_fea/hbeam.step"),
         Example("H형강 단순보", "structural_fea/hbeam_단순보.json", "structural_fea/hbeam.step")],
        fmt="json"),
    "fem_dynamics": Solver(
        "fem_dynamics", "구조 동역학 (FEM 정적·고유진동·과도응답)", "단독", "dynamics_fem",
        "STEP 기반 유연체 동역학 (dynfem run): 정적, 고유진동수, 과도응답, 조화응답. 단위는 입력의 geometry.unit.",
        [Example("외팔보 계단하중 (검증)", "dynamics_fem/examples/cantilever/cantilever.yaml"),
         Example("브래킷", "dynamics_fem/examples/bracket/bracket.yaml")]),
    "mbd": Solver(
        "mbd", "다물체 동역학 (MBD)", "단독", "dynamics_fem",
        "강체 다물체 동역학 (dynfem mbd, Adams 방식): 부품·조인트·구동·스프링·힘, 반력·에너지 출력.",
        [Example("슬라이더-크랭크", "dynamics_fem/examples/mbd_slider_crank/slider_crank.yaml"),
         Example("튀는 공", "dynamics_fem/examples/mbd_bouncing_ball/ball.yaml")]),
    "aero": Solver(
        "aero", "공력 해석 (패널법)", "단독", "aero_analysis",
        "STEP/IGES/STL 형상 공력 해석 (소스-더블릿 패널법 + 표면마찰, 극초음속은 수정 Newton). SI 단위.",
        [Example("날개-동체 (M 0.3)", "aero_analysis/examples/wing_body.yaml"),
         Example("세단형 차체 (120 km/h)", "aero_analysis/examples/car.yaml"),
         Example("Ahmed body", "aero_analysis/examples/ahmed_body.yaml"),
         Example("극초음속 구", "aero_analysis/examples/sphere_hypersonic.yaml")]),
    "coupled": Solver(
        "coupled", "연동 해석 (공력 ⇄ 동역학 ⇄ 구조)", "연동", "multiphysics",
        "공력 → 다물체 동역학 → 구조 FEM 연동. 단방향(one_way)은 차례로 하중 전달, "
        "양방향(two_way)은 매 시간 단계 받음각·구조 변형을 되먹임합니다.",
        [Example("피치 힌지 날개 + H형강 기둥, 1-cosine 돌풍", "multiphysics/examples/wing_pylon/wing_pylon.yaml")]),
}


# --------------------------------------------------------------------------- 입력 읽기·쓰기

def load_input(path, solver_key=None):
    """입력 파일 → (dict, base_dir). step_fea 의 'step' 키는 'step_file' 로 통일합니다."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    data = json.loads(text) if path.lower().endswith(".json") else yaml.safe_load(text)
    data = data or {}
    if solver_key == "structure" and "step" in data and "step_file" not in data:
        data["step_file"] = data.pop("step")
    return data, os.path.dirname(os.path.abspath(path))


def load_example(solver_key, example):
    data, base = load_input(os.path.join(REPO, example.path), solver_key)
    if example.step and not data.get("step_file"):
        data["step_file"] = os.path.join(REPO, example.step)
    return absolutize_paths(data, base)


def absolutize_paths(data, base_dir):
    """PATH_KEYS 에 해당하는 상대 경로 값을 base_dir 기준 절대 경로로 (그 파일이 있을 때만). 새 dict 반환."""
    def walk(o):
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                if k in PATH_KEYS and isinstance(v, str) and v and not os.path.isabs(v):
                    cand = os.path.normpath(os.path.join(base_dir, v))
                    out[k] = cand if os.path.exists(cand) else v
                else:
                    out[k] = walk(v)
            return out
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o
    return walk(copy.deepcopy(data))


def dump_yaml(data):
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=None, width=110)


def parse_yaml(text):
    d = yaml.safe_load(text) if text.strip() else {}
    if not isinstance(d, dict):
        raise ValueError("입력은 'key: value' 형태(사전)여야 합니다.")
    return d


def save_input(data, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if path.lower().endswith(".json"):
            json.dump(data, f, ensure_ascii=False, indent=1)
        else:
            f.write(dump_yaml(data))


# --------------------------------------------------------------------------- dict 경로 접근

_MISSING = object()


def get_path(d, path, default=None):
    o = d
    for k in path:
        try:
            o = o[k]
        except (KeyError, IndexError, TypeError):
            return default
    return o


def set_path(d, path, value):
    """path 를 따라 내려가며 없는 dict 는 만들고 값을 넣습니다. value 가 None 이면 그 키를 지웁니다."""
    o = d
    for i, k in enumerate(path[:-1]):
        nxt = path[i + 1]
        if isinstance(o, list):
            if not isinstance(k, int) or k >= len(o):
                return False
            o = o[k]
            continue
        if k not in o or not isinstance(o[k], (dict, list)):
            if value is None:
                return False
            o[k] = [] if isinstance(nxt, int) else {}
        o = o[k]
    last = path[-1]
    if isinstance(o, list):
        if isinstance(last, int) and last < len(o):
            o[last] = value
            return True
        return False
    if value is None:
        o.pop(last, None)
    else:
        o[last] = value
    return True


# --------------------------------------------------------------------------- 실행 명령

def prepare_run(solver_key, data, out_dir, mode=None, no_plots=False):
    """입력을 결과 폴더에 저장하고 (program, args, cwd) 를 돌려줍니다."""
    s = SOLVERS[solver_key]
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    data = copy.deepcopy(data)
    cwd = os.path.join(REPO, s.workdir)
    py = [sys.executable, "-u"]

    if solver_key == "structure":
        step = data.pop("step_file", None) or data.pop("step", None)
        if not step:
            raise ValueError("step_file (STEP 형상 파일)을 지정하세요.")
        if not os.path.exists(step):
            raise FileNotFoundError(f"STEP 파일이 없습니다: {step}")
        cfg_path = os.path.join(out_dir, RUN_INPUT_JSON)
        save_input(data, cfg_path)
        args = py + [os.path.join(cwd, "step_fea.py"), step, "-c", cfg_path, "-o", out_dir]
    elif solver_key in ("fem_dynamics", "mbd"):
        data.setdefault("output", {})
        data["output"] = dict(data["output"] or {}, dir=out_dir)
        cfg_path = os.path.join(out_dir, RUN_INPUT_YAML)
        save_input(data, cfg_path)
        args = py + ["-m", "dynfem", "run" if solver_key == "fem_dynamics" else "mbd", cfg_path]
    elif solver_key == "aero":
        cfg_path = os.path.join(out_dir, RUN_INPUT_YAML)
        save_input(data, cfg_path)
        args = py + [os.path.join(cwd, "run_aero.py"), cfg_path, "--out", out_dir]
    elif solver_key == "coupled":
        cfg_path = os.path.join(out_dir, RUN_INPUT_YAML)
        save_input(data, cfg_path)
        args = py + [os.path.join(cwd, "run_coupled.py"), cfg_path, "--out", out_dir]
        if mode:
            args += ["--mode", mode]
        if no_plots:
            args.append("--no-plots")
    else:
        raise KeyError(solver_key)
    return args[0], args[1:], cwd


def run_env():
    """자식 프로세스 환경: 그림 창 없이, 출력 즉시, UTF-8."""
    env = dict(os.environ)
    env.update(MPLBACKEND="Agg", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    return env


# --------------------------------------------------------------------------- 결과

RESULT_EXT = (".png", ".jpg", ".jpeg", ".gif", ".md", ".json", ".csv", ".txt", ".log", ".yaml")


def list_result_files(out_dir):
    """결과 폴더의 파일 목록 (상대 경로, 폴더 순서 유지)."""
    out = []
    if not out_dir or not os.path.isdir(out_dir):
        return out
    for root, dirs, files in os.walk(out_dir):
        dirs.sort()
        for f in sorted(files):
            if f.lower().endswith(RESULT_EXT):
                out.append(os.path.relpath(os.path.join(root, f), out_dir))
    return out


def find_summary(out_dir):
    for name in ("summary.json", "결과요약.json"):
        p = os.path.join(out_dir, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return None


def load_coupled_summary(run_dir):
    """연동 summary.json. 단방향 결과에는 날개 최대 피치가 없으므로 mbd/results.csv 의 조인트 각도에서 채웁니다."""
    S = find_summary(run_dir)
    if not S:
        return S
    m = S.get("mbd") or {}
    if m.get("pitch_max_deg") is None and m.get("joint"):
        csv = os.path.join(run_dir, "mbd", "results.csv")
        col = f"{m['joint']}.angle_deg"
        try:
            import numpy as np
            with open(csv, encoding="utf-8") as f:
                head = f.readline().strip().split(",")
            if col in head:
                a = np.loadtxt(csv, delimiter=",", skiprows=1, usecols=[head.index(col)], ndmin=1)
                m["pitch_max_deg"] = float(np.abs(a).max())
        except (OSError, ValueError):
            pass
    return S


def _fmt(v):
    if isinstance(v, bool):
        return "예" if v else "아니오"
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, list):
        return "[" + ", ".join(_fmt(x) for x in v) + "]"
    return str(v)


def flatten_scalars(d, prefix="", depth=3, limit=60):
    """요약 JSON 에서 숫자·문자 값과 짧은 숫자 목록만 (키 경로, 값) 으로."""
    rows = []

    def walk(o, p, lvl):
        if len(rows) >= limit:
            return
        if isinstance(o, dict):
            if lvl >= depth:
                return
            for k, v in o.items():
                walk(v, f"{p}.{k}" if p else str(k), lvl + 1)
        elif isinstance(o, list):
            if 0 < len(o) <= 3 and all(isinstance(x, (int, float)) for x in o):
                rows.append((p, _fmt(o)))
        elif o is not None:
            rows.append((p, _fmt(o)))

    walk(d, prefix, 0)
    return rows


def key_rows(solver_key, S):
    """단독 해석 요약 → 핵심 값 표. 공력은 받음각별 계수를 앞에 두고, 나머지는 요약 JSON 의 스칼라 값."""
    rows = []
    if solver_key == "aero":
        fs = S.get("freestream") or {}
        if fs:
            rows.append(("자유류 V [m/s] / M / q [Pa]", f"{_fmt(fs.get('V'))} / {_fmt(fs.get('M'))} / {_fmt(fs.get('q'))}"))
        for c in S.get("cases") or []:
            t = (c.get("coefficients") or {}).get("total") or {}
            if t:
                rows.append((f"α = {_fmt(c.get('alpha'))}°, β = {_fmt(c.get('beta'))}°  (전체)",
                             f"CL {_fmt(t.get('CL'))}   CD {_fmt(t.get('CD'))}   Cm {_fmt(t.get('Cm'))}"))
        S = {k: v for k, v in S.items() if k != "cases"}
    return rows + flatten_scalars(S, limit=60 - len(rows))


def _peak_case(S):
    cases = (S.get("structure") or {}).get("cases") or []
    return max(cases, key=lambda c: c.get("max_von_mises_MPa", 0)) if cases else None


def _sf(case):
    v = list(((case or {}).get("safety_factor") or {}).values())
    return v[0].get("safety_factor") if v and isinstance(v[0], dict) else None


def coupled_metrics(S):
    """연동 해석 summary.json → 핵심 값 [(이름, 값)]."""
    a, m = S.get("aero") or {}, S.get("mbd") or {}
    pk = _peak_case(S) or {}
    rows = [
        ("연동 방식", {"one_way": "단방향", "two_way": "양방향"}.get(S.get("mode"), S.get("mode"))),
        ("CL / CD / Cm", f"{_fmt(a.get('CL'))} / {_fmt(a.get('CD'))} / {_fmt(a.get('Cm'))}"),
        ("자유류 V0 [m/s], 받음각 [deg]", f"{_fmt(a.get('V0_mps'))}, {_fmt(a.get('alpha_deg'))}"),
        ("최대 동압 배율", m.get("max_load_factor")),
        ("날개 최대 피치 [deg]", m.get("pitch_max_deg")),
        ("유효 받음각 범위 [deg]", m.get("alpha_eff_deg")),
        ("구조 최대 힘 [N]", m.get("max_joint_force_N")),
        ("연결 면 최대 모멘트 [N·m]", m.get("max_interface_moment_Nm")),
        ("최대 von Mises [MPa]", pk.get("max_von_mises_MPa")),
        ("임계 시각", f"{pk.get('label')} (t = {_fmt(pk.get('time'))} s)" if pk else None),
        ("안전율", _sf(pk)),
        ("최대 변위 [mm]", pk.get("max_displacement")),
        ("계산 시간 [s]", S.get("elapsed_s")),
    ]
    return [(k, _fmt(v)) for k, v in rows if v is not None]


COMPARE_ROWS = [
    ("날개 최대 피치 [deg]", lambda S: (S.get("mbd") or {}).get("pitch_max_deg")),
    ("유효 받음각 최대 [deg]", lambda S: ((S.get("mbd") or {}).get("alpha_eff_deg") or [None, None])[1]
     if (S.get("mbd") or {}).get("alpha_eff_deg") else (S.get("aero") or {}).get("alpha_deg")),
    ("구조 최대 힘 [N]", lambda S: (S.get("mbd") or {}).get("max_joint_force_N")),
    ("연결 면 최대 모멘트 [N·m]", lambda S: (S.get("mbd") or {}).get("max_interface_moment_Nm")),
    ("최대 von Mises [MPa]", lambda S: (_peak_case(S) or {}).get("max_von_mises_MPa")),
    ("안전율", lambda S: _sf(_peak_case(S))),
    ("최대 변위 [mm]", lambda S: (_peak_case(S) or {}).get("max_displacement")),
    ("계산 시간 [s]", lambda S: S.get("elapsed_s")),
]


def compare_coupled(one, two, title=""):
    """단방향·양방향 summary 두 개 → (표 행 목록, markdown)."""
    rows = []
    for name, fn in COMPARE_ROWS:
        a, b = fn(one), fn(two)
        ratio = b / a if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a else None
        rows.append((name, a, b, ratio))
    L = [f"# 단방향 vs 양방향 연동 비교{(' — ' + title) if title else ''}", "",
         "| 항목 | 단방향 | 양방향 | 비 (양/단) |", "|---|---|---|---|"]
    for name, a, b, r in rows:
        L.append(f"| {name} | {_fmt(a) if a is not None else '-'} | {_fmt(b) if b is not None else '-'} | "
                 f"{f'{r:.3g}' if r is not None and math.isfinite(r) else '-'} |")
    m = two.get("mbd") or {}
    if m.get("alpha_eff_deg") and m.get("alpha_stall_deg") and m["alpha_eff_deg"][1] > m["alpha_stall_deg"]:
        L += ["", f"> 양방향 유효 받음각이 최대 {m['alpha_eff_deg'][1]:.3g}° 로 실속 경고 각 {m['alpha_stall_deg']:g}° 를 "
                  "넘습니다. 패널법은 실속을 모르므로 그 구간의 하중·응력은 상한값으로 보세요."]
    return rows, "\n".join(L) + "\n"
