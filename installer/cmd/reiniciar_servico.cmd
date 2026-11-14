@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA - reiniciar serviço
echo Parando o Vision IA...
schtasks /End /TN "Vision IA" >nul 2>&1
timeout /t 3 /nobreak >nul
echo Iniciando o Vision IA...
schtasks /Run /TN "Vision IA"
if errorlevel 1 (
  echo.
  echo Não foi possível iniciar o serviço. Use o atalho "Diagnóstico do Vision IA".
) else (
  echo.
  echo Pronto. Aguarde alguns segundos e abra o Vision IA no navegador.
)
echo.
pause
