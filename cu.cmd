@echo off
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
"%~dp0.venv\Scripts\python.exe" "%~dp0cu.py" %*
exit /b %ERRORLEVEL%
