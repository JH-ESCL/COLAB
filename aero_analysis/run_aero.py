#!/usr/bin/env python3
"""STEP 형상 공력 해석 실행기.

  python run_aero.py examples/wing_body.yaml
  python run_aero.py examples/wing_body.yaml --alpha 6 --mach 0.4 --out results_a6
  python run_aero.py examples/wing_body.yaml --list-faces      # ROI 지정용 STEP 면 번호 확인
  python run_aero.py --gui [설정 파일]                            # GUI 로 열기 (= python aero_gui.py)

설정 파일 없이 형상 파일만으로 (모든 값 자동):
  python run_aero.py my_car.step --velocity 30 --type ground_vehicle
  python run_aero.py model.stl --velocity 20 --up +y --forward -z      # STL, y 가 위인 파일
  python run_aero.py rocket.igs --mach 0.6 --sweep 0:8:2
"""
import argparse
import sys

import numpy as np

from aero.config import BODY_TYPES, load_config

UNIT = {"m": 1.0, "mm": 0.001, "cm": 0.01, "inch": 0.0254, "in": 0.0254, "ft": 0.3048}


def main(argv=None):
    ap = argparse.ArgumentParser(description="STEP 형상 공력 해석 (패널법 / 수정 Newton법)")
    if argv is None:
        argv = sys.argv[1:]
    if "--gui" in argv:
        from aero.gui import main as gui_main
        rest = [x for x in argv if x != "--gui"]
        return gui_main([sys.argv[0]] + rest)
    ap.add_argument("config", help="설정 파일 (.yaml / .yml / .json) 또는 형상 파일 (.step .iges .brep .stl)")
    ap.add_argument("--type", choices=list(BODY_TYPES), help="형상 종류 (기본 auto)")
    ap.add_argument("--forward", help="파일에서 앞→뒤(하류) 축: +x -x +y -y +z -z")
    ap.add_argument("--up", help="파일에서 위쪽 축")
    ap.add_argument("--unit", help="auto | m | mm | cm | inch | ft | 숫자(배율)")
    ap.add_argument("--step", help="STEP 파일 경로 (설정 파일 값 대신)")
    ap.add_argument("--alpha", type=float, help="받음각 [deg]")
    ap.add_argument("--beta", type=float, help="옆미끄럼각 [deg]")
    ap.add_argument("--mach", type=float, help="마하수")
    ap.add_argument("--velocity", type=float, help="속도 [m/s]")
    ap.add_argument("--altitude", type=float, help="고도 [m]")
    ap.add_argument("--sweep", type=str, help="받음각 스윕, 예: -4:12:2 또는 0,2,4")
    ap.add_argument("--method", choices=["auto", "panel", "newtonian"])
    ap.add_argument("--max-panels", type=int)
    ap.add_argument("--out", help="출력 폴더")
    ap.add_argument("--show", action="store_true", help="그림 창 띄우기")
    ap.add_argument("--list-faces", action="store_true", help="STEP 면 번호 표와 그림만 출력")
    a = ap.parse_args(argv)

    import os
    if a.config.lower().endswith((".yaml", ".yml", ".json")):
        cfg_raw = load_config(a.config)
    else:                                     # 형상 파일만: 모든 값 자동
        if a.mach is None and a.velocity is None:
            ap.error("형상 파일로 바로 실행할 때는 --mach 또는 --velocity 가 필요합니다.")
        stem = os.path.splitext(os.path.basename(a.config))[0]
        cfg_raw = load_config({"geometry": {"step_file": os.path.abspath(a.config)},
                               "flow": {"mach": a.mach} if a.mach is not None else {"velocity": a.velocity},
                               "analysis": {"body_type": a.type or "auto"},
                               "output": {"dir": os.path.abspath(a.out or os.path.join("results", stem)),
                                          "plots": ["surface", "loads", "sweep", "cf"]}})
    if a.type and a.config.lower().endswith((".yaml", ".yml", ".json")):
        from aero.config import PRESETS, _merge          # 명령행 --type 은 설정 파일 값보다 우선
        cfg_raw = _merge(cfg_raw, PRESETS[a.type])
        cfg_raw["analysis"]["body_type"] = a.type
    o = cfg_raw["geometry"]["orientation"]
    if a.forward:
        o["forward"] = a.forward
    if a.up:
        o["up"] = a.up
    if a.unit:
        cfg_raw["geometry"]["unit_scale"] = "auto" if a.unit == "auto" else UNIT.get(a.unit.lower()) or float(a.unit)
    if a.step:
        cfg_raw["geometry"]["step_file"] = os.path.abspath(a.step)
    f = cfg_raw["flow"]
    if a.mach is not None:
        f["mach"], f["velocity"] = a.mach, None
    if a.velocity is not None:
        f["velocity"], f["mach"] = a.velocity, None
    for k in ("alpha", "beta", "altitude"):
        if getattr(a, k) is not None:
            f[k] = getattr(a, k)
    if a.sweep:
        if ":" in a.sweep:
            s0, s1, ds = (float(x) for x in a.sweep.split(":"))
            f["alpha_sweep"] = np.arange(s0, s1 + 1e-9, ds).tolist()
        else:
            f["alpha_sweep"] = [float(x) for x in a.sweep.split(",")]
    if a.method:
        cfg_raw["analysis"]["method"] = a.method
    if a.max_panels:
        cfg_raw["geometry"]["mesh"]["max_panels"] = a.max_panels
    if a.out:
        cfg_raw["output"]["dir"] = os.path.abspath(a.out)
    if a.show:
        cfg_raw["output"]["show"] = True

    if a.list_faces:
        from aero.facelist import list_faces
        list_faces(cfg_raw)
        return 0
    from aero.solver import run_analysis
    run_analysis(cfg_raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
