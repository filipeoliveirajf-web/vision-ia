# Para e remove o serviço do Vision IA. Chamado pelo instalador (atualização) e pelo desinstalador.
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [switch]$KeepFirewall
)
$ErrorActionPreference = 'SilentlyContinue'
$TaskName = 'Vision IA'

# Serviço do Windows (versões novas): parada controlada (o servidor fecha gravações e banco) e remoção
$svc = Get-Service -Name $TaskName
if ($svc) {
    if ($svc.Status -ne 'Stopped') {
        Stop-Service -Name $TaskName -Force
        $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(70))
    }
    & sc.exe delete $TaskName 2>&1 | Out-Null
    # Espera o Windows terminar a remoção (senão o registro da versão nova falha)
    foreach ($i in 1..20) { if (-not (Get-Service -Name $TaskName)) { break }; Start-Sleep -Seconds 1 }
}

# Tarefa agendada (versões anteriores ou alternativa). Funciona mesmo sem o módulo ScheduledTasks
& schtasks.exe /End /TN $TaskName 2>&1 | Out-Null
& schtasks.exe /Delete /F /TN $TaskName 2>&1 | Out-Null

# Encerra processos que tenham sobrado desta instalação (Python, FFmpeg e janelas do programa)
# (com a barra no fim: sem ela, "Vision IA" pegaria também "Vision IA Central" e "Vision IA Cliente")
$prefix = (Resolve-Path $InstallDir).Path
if ($prefix) {
    $prefix = $prefix.TrimEnd('\') + '\'
    Get-Process python, pythonw, ffmpeg, ffprobe, VisionIA-Servico, VisionIA-Cliente |
        Where-Object { $_.Path -and $_.Path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) } |
        Stop-Process -Force
}
Start-Sleep -Seconds 2

if (-not $KeepFirewall) {
    Get-NetFirewallRule -DisplayName $TaskName | Remove-NetFirewallRule
    & netsh.exe advfirewall firewall delete rule name="$TaskName" 2>&1 | Out-Null
    Get-NetFirewallRule -DisplayName "$TaskName (busca na rede)" | Remove-NetFirewallRule
    & netsh.exe advfirewall firewall delete rule name="$TaskName (busca na rede)" 2>&1 | Out-Null
    Get-NetFirewallRule -DisplayName "$TaskName (IA pela rede)" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    & netsh.exe advfirewall firewall delete rule name="$TaskName (IA pela rede)" 2>&1 | Out-Null
}
exit 0
