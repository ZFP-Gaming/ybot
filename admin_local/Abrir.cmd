@echo off
set "PANEL=http://127.0.0.1:8787/"
curl.exe -fsS --max-time 2 -o NUL "%PANEL%" 2>NUL
if not errorlevel 1 goto open
start "Ybot Admin" wsl.exe -d Debian --cd /home/ernesto/git/ybot -- /home/ernesto/.venvs/ybot-admin/bin/python admin_local/server.py
for /L %%i in (1,1,12) do (
  timeout /t 1 /nobreak >NUL
  curl.exe -fsS --max-time 2 -o NUL "%PANEL%" 2>NUL && goto open
)
echo No se pudo iniciar el panel. Revisa admin_local/README.md
pause
exit /b 1
:open
start "" "%PANEL%"
