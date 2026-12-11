@echo off
cd /d "%~dp0"
python fea_gui.py
if errorlevel 1 (
  echo.
  echo 실행 오류. 먼저 설치: pip install -r requirements.txt
  pause
)
