@echo off
cd /d "D:\Projects\OPL\software\OpenPhysiologyLab"
echo Using local virtual environment...
if "%~1"=="" (
  echo ERROR: raw.csv path argument required.
  echo Example:
  echo launch_ecg_morphology_stream_audit_v2.bat "D:\path\to\raw.csv"
  pause
  exit /b 2
)
".venv\Scripts\python.exe" "research_tools\ecg_morphology_stream_numerical_audit_v2.py" "%~1"
echo.
pause
