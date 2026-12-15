@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '\"%~1\"' -Verb RunAs"
  exit /b
)
title Vision IA - restaurar backup
set "ARQ=%~1"
if "%ARQ%"=="" (
  echo Backups em "%ProgramData%\Vision IA\backups":
  dir /b /o-d "%ProgramData%\Vision IA\backups\*.zip" 2>nul
  echo.
  set /p "ARQ=Arraste aqui o arquivo .zip do backup (ou digite o caminho) e tecle Enter: "
)
if not exist "%ARQ%" (
  echo Arquivo não encontrado: %ARQ%
  pause
  exit /b 1
)
echo Parando o Vision IA...
set "SVC="
sc query "Vision IA" >nul 2>&1 && set "SVC=1"
if defined SVC (net stop "Vision IA" >nul 2>&1) else (schtasks /End /TN "Vision IA" >nul 2>&1)
timeout /t 5 /nobreak >nul
"%~dp0..\python\python.exe" "%~dp0..\vision_ia.py" --config "%ProgramData%\Vision IA\vision-ia.env" --restaurar "%ARQ%"
echo.
echo Iniciando o Vision IA...
if defined SVC (net start "Vision IA" >nul 2>&1) else (schtasks /Run /TN "Vision IA" >nul 2>&1)
pause
