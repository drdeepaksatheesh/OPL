@echo off
cd /d "%~dp0"
echo Using local virtual environment...
".venv\Scripts\python.exe" "research_tools\ecg_morphology_stream_numerical_audit.py"
echo.
pause
