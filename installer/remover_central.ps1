# Para e remove o serviço "Vision IA Central". Chamado pelo instalador (atualização) e pelo desinstalador.
# A parada é controlada: a Central fecha o canal dos servidores e desliga o próprio PostgreSQL (pg_ctl stop).
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [string]$DataDir = '',
    [switch]$KeepFirewall
)
$ErrorActionPreference = 'SilentlyContinue'
$ServiceName = 'Vision IA Central'
if (-not $DataDir) { $DataDir = Join-Path $env:ProgramData 'Vision IA Central' }
$logDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'instalacao.log'

function Log([string]$msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    Write-Host $line
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

$svc = Get-Service -Name $ServiceName
if ($svc) {
    if ($svc.Status -ne 'Stopped') {
        Log "Parando o serviço $ServiceName..."
        Stop-Service -Name $ServiceName -Force
        $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(120))
        Log "Serviço: $((Get-Service -Name $ServiceName).Status)"
    }
    & sc.exe delete $ServiceName 2>&1 | Out-Null
    # Espera o Windows terminar a remoção (senão o registro da versão nova falha)
    foreach ($i in 1..20) { if (-not (Get-Service -Name $ServiceName)) { break }; Start-Sleep -Seconds 1 }
    Log "Serviço $ServiceName removido."
}

# O banco não pode ficar rodando com os arquivos da instalação (a atualização troca a pasta pgsql)
$pgCtl = Join-Path $InstallDir 'pgsql\bin\pg_ctl.exe'
$banco = Join-Path $DataDir 'banco'
$pg = @(Get-Process -Name postgres | Where-Object { $_.Path -like (Join-Path $InstallDir 'pgsql\*') })
if ($pg.Count -gt 0) {
    Log "O banco da Central ainda estava rodando ($($pg.Count) processos); parando..."
    if ((Test-Path $pgCtl) -and (Test-Path (Join-Path $banco 'PG_VERSION'))) {
        & $pgCtl stop -D $banco -m fast -w -t 60 2>&1 | ForEach-Object { Log "  pg_ctl: $_" }
    }
    Start-Sleep -Seconds 1
    Get-Process -Name postgres | Where-Object { $_.Path -like (Join-Path $InstallDir 'pgsql\*') } | Stop-Process -Force
}

if (-not $KeepFirewall) {
    try { Get-NetFirewallRule -DisplayName 'Vision IA Central' | Remove-NetFirewallRule } catch { }
    & netsh.exe advfirewall firewall delete rule 'name=Vision IA Central' 2>&1 | Out-Null
    Log "Regras do Firewall do Windows da Central removidas."
}
exit 0
