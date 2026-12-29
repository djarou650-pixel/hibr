@echo off
chcp 65001 >nul
title Hibr
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [!] Python environment not found: .venv\Scripts\python.exe
  echo     Create it once with:
  echo       py -m venv .venv
  echo       .venv\Scripts\python.exe -m pip install -r requirements.txt
  echo       .venv\Scripts\python.exe -m argostranslate.package install ^&^& ...
  pause
  exit /b 1
)

".venv\Scripts\python.exe" run.py %*
if errorlevel 1 pause
