@echo off
chcp 65001 >nul
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
title Vision IA Central - diagnóstico
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d = Join-Path $env:ProgramData 'Vision IA Central'; $out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'diagnostico-vision-ia-central.txt';" ^
  "& { 'Diagnóstico da Vision IA Central - ' + (Get-Date);" ^
  "  'Windows: ' + [Environment]::OSVersion.VersionString;" ^
  "  '--- Versão instalada'; $i = (Resolve-Path (Join-Path '%~dp0' '..')).Path; Get-Content (Join-Path $i 'MANIFESTO.txt') -TotalCount 4 -ErrorAction SilentlyContinue;" ^
  "  '--- Arquivos do programa (conferidos pelo arquivos.sha256; leva alguns segundos)'; $lst = Join-Path $i 'arquivos.sha256';" ^
  "  if (Test-Path $lst) { $n = 0; $bad = @(); foreach ($l in Get-Content $lst) { $h, $p = $l -split ' \*', 2; $n++; $f = Join-Path $i $p;" ^
  "    if (-not (Test-Path -LiteralPath $f)) { $bad += 'faltando: ' + $p } elseif ((Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash -ne $h) { $bad += 'alterado: ' + $p } };" ^
  "    ('{0} arquivos conferidos, {1} com diferença' -f $n, $bad.Count); $bad | Select-Object -First 30 };" ^
  "  '--- Serviço do Windows'; (sc.exe query 'Vision IA Central' 2>&1 | Out-String).Trim(); (sc.exe qfailure 'Vision IA Central' 2>&1 | Out-String).Trim();" ^
  "  Get-Content (Join-Path $d 'servico-estado.json') -ErrorAction SilentlyContinue;" ^
  "  '--- Configuração'; Get-Content (Join-Path $d 'central.env') -ErrorAction SilentlyContinue | Where-Object { $_ -notmatch 'SENHA|BANCO=' };" ^
  "  '--- Banco PostgreSQL'; Get-Process postgres -ErrorAction SilentlyContinue | Select-Object -First 1 | ForEach-Object { 'rodando: ' + $_.Path }; Get-Content (Join-Path $d 'banco\PG_VERSION') -ErrorAction SilentlyContinue;" ^
  "  '--- Firewall do Windows'; Get-NetFirewallRule -DisplayName 'Vision IA Central' -ErrorAction SilentlyContinue | ForEach-Object { $pf = $_ | Get-NetFirewallPortFilter; ('{0}: {1} {2}, redes {3}, ativa {4}, {5}' -f $_.DisplayName, $pf.Protocol, ($pf.LocalPort -join ','), $_.Profile, $_.Enabled, $_.Action) };" ^
  "  Get-NetConnectionProfile -ErrorAction SilentlyContinue | ForEach-Object { 'rede ' + $_.InterfaceAlias + ': ' + $_.NetworkCategory };" ^
  "  '--- Portas em escuta (Python e PostgreSQL)'; Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { @('python','postgres') -contains (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName } | ForEach-Object { $_.LocalAddress + ':' + $_.LocalPort };" ^
  "  foreach ($f in 'instalacao.log','servico.log','central.log','pg_ctl.log','postgresql.log') { '--- ' + $f; Get-Content (Join-Path $d ('logs\' + $f)) -Tail 60 -ErrorAction SilentlyContinue }" ^
  "} | Tee-Object -FilePath $out"
echo.
echo O diagnóstico foi salvo na Área de Trabalho: diagnostico-vision-ia-central.txt
echo Envie esse arquivo (ou uma foto desta janela) ao suporte.
pause
