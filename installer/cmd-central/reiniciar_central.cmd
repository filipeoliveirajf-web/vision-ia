@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA Central - reiniciar serviço
echo Parando a Central (fecha o canal dos servidores e o banco)...
net stop "Vision IA Central" >nul 2>&1
timeout /t 3 /nobreak >nul
echo Iniciando a Central...
net start "Vision IA Central" >nul 2>&1
if errorlevel 1 (
  echo.
  echo Não foi possível iniciar o serviço. Use o atalho "Diagnóstico da Vision IA Central".
) else (
  echo.
  echo Pronto. Aguarde alguns segundos e abra a Central no navegador.
)
echo.
pause
