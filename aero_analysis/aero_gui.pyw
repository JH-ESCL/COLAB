#!/usr/bin/env python3
"""STEP 공력 해석 GUI 실행기.

  python aero_gui.py                        # 예제 설정이 열린 상태로 시작
  python aero_gui.py my_config.yaml         # 설정 파일을 열어서 시작

Windows 에서는 aero_gui.pyw 를 더블클릭해도 됩니다 (콘솔 창 없음).
필요: pip install PySide6   (PyQt6 도 가능)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from aero.gui import main
except ImportError as e:            # Qt 가 없을 때 안내
    if "Qt binding" in str(e) or "PySide" in str(e) or "PyQt" in str(e):
        sys.exit("GUI 에는 Qt 가 필요합니다:  pip install PySide6\n(" + str(e) + ")")
    raise

if __name__ == "__main__":
    sys.exit(main())
