@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA - diagnóstico
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d = Join-Path $env:ProgramData 'Vision IA'; $out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'diagnostico-vision-ia.txt';" ^
  "& { 'Diagnóstico do Vision IA - ' + (Get-Date);" ^
  "  'Windows: ' + [Environment]::OSVersion.VersionString;" ^
  "  '--- Tarefa do serviço'; (schtasks /Query /TN 'Vision IA' /V /FO LIST 2>&1 | Out-String).Trim();" ^
  "  '--- Configuração (sem senha)'; Get-Content (Join-Path $d 'vision-ia.env') -ErrorAction SilentlyContinue | Where-Object { $_ -notmatch 'PASSWORD' };" ^
  "  '--- Portas em uso pelo Python'; Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName -eq 'python' } | ForEach-Object { 'porta ' + $_.LocalPort };" ^
  "  foreach ($f in 'instalacao.log','erro-inicializacao.log','supervisor.log','servidor-console.log','vision-ia.log') { '--- ' + $f; Get-Content (Join-Path $d ('logs\' + $f)) -Tail 40 -ErrorAction SilentlyContinue }" ^
  "} | Tee-Object -FilePath $out"
echo.
echo O diagnóstico foi salvo na Área de Trabalho: diagnostico-vision-ia.txt
echo Envie esse arquivo (ou uma foto desta janela) ao suporte.
pause
