@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "research_tools\ecg_morphology_audit.py"
) else (
    python "research_tools\ecg_morphology_audit.py"
)
echo.
pause
