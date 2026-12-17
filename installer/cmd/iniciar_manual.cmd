@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA - modo manual
cd /d "%~dp0.."
set "SVC="
sc query "Vision IA" >nul 2>&1 && set "SVC=1"
if defined SVC (net stop "Vision IA" >nul 2>&1) else (schtasks /End /TN "Vision IA" >nul 2>&1)
echo ===================================================================
echo  Vision IA rodando nesta janela (modo manual).
echo  Abra o navegador em http://localhost:PORTA  (a porta está em VMS_PORT, no arquivo vision-ia.env)
echo  Para parar, feche esta janela ou pressione Ctrl+C.
echo ===================================================================
echo.
"%~dp0..\python\python.exe" "%~dp0..\vision_ia.py" --config "%ProgramData%\Vision IA\vision-ia.env" --worker
echo.
echo O Vision IA parou. Se apareceu um erro acima, envie uma foto desta janela ao suporte.
pause
