@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA - redefinir senha
set "USUARIO=admin"
set /p "USUARIO=Usuário (Enter = admin): "
"%~dp0..\python\python.exe" "%~dp0..\vision_ia.py" --config "%ProgramData%\Vision IA\vision-ia.env" --redefinir-senha "%USUARIO%"
echo.
pause
