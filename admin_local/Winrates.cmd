@echo off
wsl.exe -d Debian --cd /home/ernesto/git/ybot -- /home/ernesto/.venvs/ybot-admin/bin/python -B admin_local/balance.py
if errorlevel 1 (
  echo No se pudo generar el informe. Comprueba WSL y la conexion a MongoDB.
  pause
  exit /b 1
)
start "" "%~dp0winrates.html"
