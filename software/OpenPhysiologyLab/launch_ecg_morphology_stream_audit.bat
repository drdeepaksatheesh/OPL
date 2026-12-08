@echo off
cd /d "D:\Projects\OPL\software\OpenPhysiologyLab"
echo Using local virtual environment...
".venv\Scripts\python.exe" "research_tools\ecg_morphology_stream_numerical_audit.py"
echo.
pause
