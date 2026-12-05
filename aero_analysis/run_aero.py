#!/usr/bin/env python3
"""STEP 형상 공력 해석 실행기.

  python run_aero.py examples/wing_body.yaml
  python run_aero.py examples/wing_body.yaml --alpha 6 --mach 0.4 --out results_a6
  python run_aero.py examples/wing_body.yaml --list-faces      # ROI 지정용 STEP 면 번호 확인
  python run_aero.py --gui [설정 파일]                            # GUI 로 열기 (= python aero_gui.py)
"""
import argparse
import sys

import numpy as np

from aero.config import load_config


def main(argv=None):
    ap = argparse.ArgumentParser(description="STEP 형상 공력 해석 (패널법 / 수정 Newton법)")
    if argv is None:
        argv = sys.argv[1:]
    if "--gui" in argv:
        from aero.gui import main as gui_main
        rest = [x for x in argv if x != "--gui"]
        return gui_main([sys.argv[0]] + rest)
    ap.add_argument("config", help="설정 파일 (.yaml / .yml / .json)")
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
    cfg_raw = load_config(a.config)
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
