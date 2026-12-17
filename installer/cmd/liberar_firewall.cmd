@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA - Firewall do Windows
echo ===================================================================
echo  Liberando o Vision IA no Firewall do Windows
echo  (portas do servidor e busca pelos computadores dos operadores)
echo ===================================================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0liberar_firewall.ps1" -DataDir "%ProgramData%\Vision IA" %*
if errorlevel 1 (
  echo.
  echo Não foi possível liberar. Envie uma foto desta janela ao suporte.
) else (
  echo.
  echo Pronto. Se uma estação ainda não conectar, confira o antivírus ou outro firewall instalado neste computador.
)
pause
