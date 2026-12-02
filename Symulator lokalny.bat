@echo off
setlocal
cd /d "%~dp0"
set "CODEX_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%CODEX_PY%" (
  "%CODEX_PY%" "Aplikacja\symulator_lokalny.py"
  if errorlevel 1 pause
  exit /b
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "Aplikacja\symulator_lokalny.py"
  if errorlevel 1 pause
  exit /b
)
where python >nul 2>&1
if not errorlevel 1 (
  python "Aplikacja\symulator_lokalny.py"
  if errorlevel 1 pause
  exit /b
)
echo Nie znaleziono Pythona 3.10 lub nowszego z obsluga Tkinter.
pause
