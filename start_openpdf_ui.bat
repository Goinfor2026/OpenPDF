@echo off
setlocal

cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" openpdf_tk.py
) else (
    python openpdf_tk.py
)

endlocal
