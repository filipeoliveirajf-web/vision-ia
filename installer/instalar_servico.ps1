# Registra o Vision IA para iniciar junto com o Windows (conta SYSTEM, sem janela),
# reiniciando automaticamente em caso de falha. Chamado pelo instalador.
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$DataDir,
    [Parameter(Mandatory = $true)][int]$Port
)
$ErrorActionPreference = 'Stop'
$TaskName = 'Vision IA'

# Remove registro anterior (atualização)
& "$PSScriptRoot\remover_servico.ps1" -InstallDir $InstallDir -KeepFirewall

$python = Join-Path $InstallDir 'python\python.exe'
$launcher = Join-Path $InstallDir 'vision_ia.py'
$config = Join-Path $DataDir 'vision-ia.env'

$action = New-ScheduledTaskAction -Execute $python -Argument "`"$launcher`" --config `"$config`"" -WorkingDirectory $InstallDir
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
# Sem limite de tempo, prioridade normal (o padrão das tarefas é "abaixo do normal") e reinício em falhas
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 4 `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'Servidor do Vision IA (monitoramento de câmeras)' | Out-Null

# Libera a porta na rede local (perfis Domínio e Privado; redes públicas continuam bloqueadas)
Get-NetFirewallRule -DisplayName $TaskName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $TaskName -Direction Inbound -Protocol TCP -LocalPort $Port `
    -Action Allow -Profile Domain, Private | Out-Null

Start-ScheduledTask -TaskName $TaskName
