@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py distrodrop.py %*) || (python distrodrop.py %*)
