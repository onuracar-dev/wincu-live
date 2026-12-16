@echo off
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
"%~dp0.venv\Scripts\python.exe" "%~dp0skydive.py" %*
exit /b %ERRORLEVEL%
