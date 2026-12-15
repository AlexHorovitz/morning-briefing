@echo off
cd /d "%~dp0\..\.."
where brief >nul 2>&1 && (
  brief setup
  goto :eof
)
if exist .venv\Scripts\brief.exe (
  .venv\Scripts\brief.exe setup
  goto :eof
)
py -3 -m morning_brief setup
if errorlevel 1 python -m morning_brief setup
