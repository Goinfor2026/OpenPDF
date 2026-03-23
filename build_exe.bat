@echo off
setlocal

cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)

"%PYTHON_EXE%" -m PyInstaller --noconfirm --clean OpenPDF.spec
if errorlevel 1 exit /b %errorlevel%

echo.
echo Build finished.
echo EXE folder: %cd%\dist\OpenPDF

endlocal
