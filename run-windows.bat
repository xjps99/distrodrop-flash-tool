@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py distroflash.py %*) || (python distroflash.py %*)
