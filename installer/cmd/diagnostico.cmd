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
  "  '--- Versão instalada'; $i = (Resolve-Path (Join-Path '%~dp0' '..')).Path; Get-Content (Join-Path $i 'MANIFESTO.txt') -TotalCount 4 -ErrorAction SilentlyContinue;" ^
  "  '--- Arquivos do programa (conferidos pelo arquivos.sha256; leva alguns segundos)'; $lst = Join-Path $i 'arquivos.sha256';" ^
  "  if (Test-Path $lst) { $n = 0; $bad = @(); foreach ($l in Get-Content $lst) { $h, $p = $l -split ' \*', 2; $n++; $f = Join-Path $i $p;" ^
  "    if (-not (Test-Path -LiteralPath $f)) { $bad += 'faltando: ' + $p } elseif ((Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash -ne $h) { $bad += 'alterado: ' + $p } };" ^
  "    ('{0} arquivos conferidos, {1} com diferença' -f $n, $bad.Count); $bad | Select-Object -First 30;" ^
  "    if ($bad) { 'Arquivos trocados por uma atualização offline aparecem como alterados (ver Manutenção > Atualização).' } } else { 'sem arquivos.sha256 (instalado por uma versão anterior)' };" ^
  "  '--- Serviço do Windows'; (sc.exe query 'Vision IA' 2>&1 | Out-String).Trim(); (sc.exe qfailure 'Vision IA' 2>&1 | Out-String).Trim();" ^
  "  Get-Content (Join-Path $d 'servico-estado.json') -ErrorAction SilentlyContinue;" ^
  "  '--- Tarefa agendada (versões anteriores)'; (schtasks /Query /TN 'Vision IA' /V /FO LIST 2>&1 | Out-String).Trim();" ^
  "  '--- Configuração (sem senha)'; Get-Content (Join-Path $d 'vision-ia.env') -ErrorAction SilentlyContinue | Where-Object { $_ -notmatch 'PASSWORD' };" ^
  "  '--- Firewall do Windows'; Get-NetFirewallRule -DisplayName 'Vision IA*' -ErrorAction SilentlyContinue | ForEach-Object { $pf = $_ | Get-NetFirewallPortFilter; ('{0}: {1} {2}, redes {3}, ativa {4}, {5}' -f $_.DisplayName, $pf.Protocol, ($pf.LocalPort -join ','), $_.Profile, $_.Enabled, $_.Action) };" ^
  "  Get-NetConnectionProfile -ErrorAction SilentlyContinue | ForEach-Object { 'rede ' + $_.InterfaceAlias + ': ' + $_.NetworkCategory }; Get-NetFirewallProfile -ErrorAction SilentlyContinue | ForEach-Object { 'perfil ' + $_.Name + ': firewall ligado = ' + $_.Enabled };" ^
  "  '--- Portas em uso pelo Python'; Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName -eq 'python' } | ForEach-Object { 'porta ' + $_.LocalPort };" ^
  "  foreach ($f in 'instalacao.log','erro-inicializacao.log','servico.log','supervisor.log','servidor-console.log','vision-ia.log','vision-ia-ia.log','vision-ia-ia-console.log') { '--- ' + $f; Get-Content (Join-Path $d ('logs\' + $f)) -Tail 40 -ErrorAction SilentlyContinue }" ^
  "} | Tee-Object -FilePath $out"
echo.
echo O diagnóstico foi salvo na Área de Trabalho: diagnostico-vision-ia.txt
echo Envie esse arquivo (ou uma foto desta janela) ao suporte.
pause
