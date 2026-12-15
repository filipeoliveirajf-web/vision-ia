@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA - reiniciar serviço
echo Parando o Vision IA...
set "SVC="
sc query "Vision IA" >nul 2>&1 && set "SVC=1"
if defined SVC (net stop "Vision IA" >nul 2>&1) else (schtasks /End /TN "Vision IA" >nul 2>&1)
timeout /t 3 /nobreak >nul
echo Iniciando o Vision IA...
if defined SVC (net start "Vision IA" >nul 2>&1) else (schtasks /Run /TN "Vision IA" >nul 2>&1)
if errorlevel 1 (
  echo.
  echo Não foi possível iniciar o serviço. Use o atalho "Diagnóstico do Vision IA".
) else (
  echo.
  echo Pronto. Aguarde alguns segundos e abra o Vision IA no navegador.
)
echo.
pause
