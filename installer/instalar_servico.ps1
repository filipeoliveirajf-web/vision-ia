# Registra o Vision IA para iniciar junto com o Windows (conta SYSTEM, sem janela) e o inicia.
# Chamado pelo instalador. Registra tudo em <DataDir>\logs\instalacao.log.
#
# Códigos de saída:
#   0 = serviço registrado e respondendo
#   2 = serviço registrado, mas ainda não respondeu no tempo de espera
#   3 = a porta escolhida já está em uso por outro programa
#   1 = não foi possível registrar o serviço
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$DataDir,
    [Parameter(Mandatory = $true)][int]$Port
)
$ErrorActionPreference = 'Stop'
$TaskName = 'Vision IA'
$logDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'instalacao.log'

function Log([string]$msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    Write-Host $line
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

# Executa um programa externo sem que mensagens de erro dele interrompam o script (PowerShell 5.1)
function Run([string]$exe, [string[]]$params) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = (& $exe @params 2>&1 | Out-String).Trim()
        $code = $LASTEXITCODE
    } catch {
        $out = $_.Exception.Message
        $code = -1
    } finally {
        $ErrorActionPreference = $old
    }
    Log "$exe $($params -join ' ') -> código $code $out"
    return $code
}

Log "=== Registro do serviço Vision IA ==="
Log ("Windows {0} | PowerShell {1} | 64 bits: {2}" -f [Environment]::OSVersion.Version, $PSVersionTable.PSVersion, [Environment]::Is64BitProcess)
Log "Instalação: $InstallDir | Dados: $DataDir | Porta: $Port"

$python = Join-Path $InstallDir 'python\python.exe'
$launcher = Join-Path $InstallDir 'vision_ia.py'
$config = Join-Path $DataDir 'vision-ia.env'
foreach ($f in @($python, $launcher, $config)) {
    if (-not (Test-Path $f)) { Log "ERRO: arquivo não encontrado: $f"; exit 1 }
}

# 1) Para a versão anterior (atualização)
try {
    & (Join-Path $PSScriptRoot 'remover_servico.ps1') -InstallDir $InstallDir -KeepFirewall
} catch { Log "Aviso ao parar a versão anterior: $($_.Exception.Message)" }

# 2) Porta livre?
try {
    $busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($busy) {
        $proc = Get-Process -Id $busy.OwningProcess -ErrorAction SilentlyContinue
        Log "ERRO: a porta $Port já está em uso por '$($proc.ProcessName)' (PID $($busy.OwningProcess))."
        exit 3
    }
} catch { Log "Aviso: não foi possível verificar a porta: $($_.Exception.Message)" }

# 3) Tarefa agendada (definição em XML: funciona igual pelo PowerShell ou pelo schtasks.exe)
function X([string]$s) { [System.Security.SecurityElement]::Escape($s) }
$arguments = "`"$launcher`" --config `"$config`""
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Servidor do Vision IA (monitoramento de cameras)</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger><Enabled>true</Enabled></BootTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>99</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$(X $python)</Command>
      <Arguments>$(X $arguments)</Arguments>
      <WorkingDirectory>$(X $InstallDir)</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

$registered = $false
try {
    Register-ScheduledTask -TaskName $TaskName -Xml $xml -Force | Out-Null
    $registered = $true
    Log "Tarefa registrada (Register-ScheduledTask)."
} catch {
    Log "Register-ScheduledTask falhou: $($_.Exception.Message). Tentando schtasks.exe..."
}
if (-not $registered) {
    $xmlFile = Join-Path $env:TEMP 'vision-ia-tarefa.xml'
    $xml | Out-File -FilePath $xmlFile -Encoding Unicode
    $code = Run 'schtasks.exe' @('/Create', '/F', '/TN', $TaskName, '/XML', $xmlFile)
    Remove-Item $xmlFile -ErrorAction SilentlyContinue
    if ($code -eq 0) { $registered = $true }
}
if (-not $registered) {
    Log "ERRO: não foi possível registrar a tarefa do serviço."
    exit 1
}

# 4) Firewall: libera a porta na rede local (falha aqui não impede o funcionamento)
try {
    Get-NetFirewallRule -DisplayName $TaskName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $TaskName -Direction Inbound -Protocol TCP -LocalPort $Port `
        -Action Allow -Profile Domain, Private | Out-Null
    Log "Regra de firewall criada (porta $Port, redes privadas e de domínio)."
} catch {
    Log "Aviso: regra de firewall não criada ($($_.Exception.Message)). Tentando netsh..."
    Run 'netsh.exe' @('advfirewall', 'firewall', 'add', 'rule', "name=$TaskName", 'dir=in', 'action=allow',
        'protocol=TCP', "localport=$Port", 'profile=private,domain') | Out-Null
}
# Busca automática pelo Vision IA Cliente (UDP 37020)
$DiscoveryRule = "$TaskName (busca na rede)"
try {
    Get-NetFirewallRule -DisplayName $DiscoveryRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $DiscoveryRule -Direction Inbound -Protocol UDP -LocalPort 37020 `
        -Action Allow -Profile Domain, Private | Out-Null
    Log "Regra de firewall criada (busca pelos clientes, UDP 37020)."
} catch {
    Run 'netsh.exe' @('advfirewall', 'firewall', 'add', 'rule', "name=$DiscoveryRule", 'dir=in', 'action=allow',
        'protocol=UDP', 'localport=37020', 'profile=private,domain') | Out-Null
}

# 5) Inicia e espera responder
try {
    Start-ScheduledTask -TaskName $TaskName
} catch {
    Run 'schtasks.exe' @('/Run', '/TN', $TaskName) | Out-Null
}
Log "Serviço iniciado; aguardando o Vision IA responder..."
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "http://127.0.0.1:$Port/api/info"
        if ($r.StatusCode -eq 200) { Log "OK: Vision IA respondendo em http://localhost:$Port"; exit 0 }
    } catch { Start-Sleep -Seconds 2 }
}
Log "AVISO: o serviço foi registrado, mas não respondeu em 2 minutos. Últimas linhas do log:"
foreach ($name in 'erro-inicializacao.log', 'supervisor.log', 'servidor-console.log', 'vision-ia.log') {
    $f = Join-Path $logDir $name
    if (Test-Path $f) { Get-Content $f -Tail 15 | ForEach-Object { Log "  [$name] $_" } }
}
exit 2
