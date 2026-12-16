"""구조-동역학-공력 연동 해석 실행기 (단방향 / 양방향).

    python run_coupled.py examples/wing_pylon/wing_pylon.yaml
    python run_coupled.py my.yaml --out results/case2 --no-plots
    python run_coupled.py examples/wing_pylon/wing_pylon.yaml --mode two_way --out examples/wing_pylon/results_two_way
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from coupled import load_coupled_config, run_coupled  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="공력 → 다물체 동역학 → 구조 FEM 연동 해석")
    ap.add_argument("config", help="연동 입력 파일 (YAML/JSON)")
    ap.add_argument("--out", help="결과 폴더 (입력의 output.dir 대신)")
    ap.add_argument("--mode", choices=["one_way", "two_way"], help="연동 방식 (입력의 coupling.mode 대신)")
    ap.add_argument("--no-plots", action="store_true", help="그림 생략 (빠름)")
    ap.add_argument("--quiet", action="store_true", help="진행 기록 출력 안 함 (log.txt 에는 저장)")
    a = ap.parse_args(argv)
    cfg = load_coupled_config(a.config, mode=a.mode)
    if a.out:
        cfg["output"]["dir"] = os.path.abspath(a.out)
    S = run_coupled(cfg, quiet=a.quiet, make_plots=not a.no_plots)
    print(f"결과: {os.path.join(cfg['output']['dir'], 'report.md')}")
    return S


if __name__ == "__main__":
    main()
