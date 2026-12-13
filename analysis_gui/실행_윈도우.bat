@echo off
cd /d "%~dp0.."
python -m analysis_gui
if errorlevel 1 pause
