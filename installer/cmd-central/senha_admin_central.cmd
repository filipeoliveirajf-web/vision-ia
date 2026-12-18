@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA Central - nova senha do admin
echo Gera uma senha nova para o usuário admin da Central (reativa o usuário se estiver desativado)
echo e zera a verificação em duas etapas dele (o celular é cadastrado de novo no próximo acesso).
echo A senha deve ser trocada no próximo acesso.
echo.
choice /c SN /m "Continuar"
if errorlevel 2 exit /b
rem O banco é o da Central em execução: garante o serviço no ar antes
net start "Vision IA Central" >nul 2>&1
powershell -NoProfile -Command "$p = 37500; $l = Get-Content (Join-Path $env:ProgramData 'Vision IA Central\central.env') -ErrorAction SilentlyContinue | Where-Object { $_ -match '^VISIONIA_CENTRAL_PORTA=\s*(\d+)' } | Select-Object -First 1; if ($l -match '(\d+)') { $p = [int]$Matches[1] }; foreach ($i in 1..90) { if (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) { exit 0 }; Start-Sleep 2 }; exit 1"
if errorlevel 1 (
  echo.
  echo A Central não está respondendo. Use o atalho "Diagnóstico da Vision IA Central".
  pause
  exit /b 1
)
cd /d "%~dp0.."
"%~dp0..\python\python.exe" -m central --senha-admin
echo.
pause
