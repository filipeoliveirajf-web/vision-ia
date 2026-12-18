@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA Central - restaurar backup
echo Restaura um backup cifrado da Central (arquivo .vcbk): o banco e os certificados atuais são SUBSTITUÍDOS.
echo A pasta de certificados atual fica guardada ao lado (certificados.antes-...). A senha do backup é pedida.
echo.
set "ARQ=%~1"
if "%ARQ%"=="" set /p "ARQ=Arraste o arquivo do backup para esta janela e tecle Enter: "
if "%ARQ%"=="" exit /b
choice /c SN /m "Parar a Central e restaurar"
if errorlevel 2 exit /b
net stop "Vision IA Central"
cd /d "%~dp0.."
"%~dp0..\python\python.exe" -m central --restaurar-backup "%ARQ%"
set R=%errorlevel%
echo.
net start "Vision IA Central"
pause
exit /b %R%
