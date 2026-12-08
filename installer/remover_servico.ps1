# Para e remove o serviço do Vision IA. Chamado pelo instalador (atualização) e pelo desinstalador.
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [switch]$KeepFirewall
)
$ErrorActionPreference = 'SilentlyContinue'
$TaskName = 'Vision IA'

# Funciona mesmo se o módulo ScheduledTasks não estiver disponível
& schtasks.exe /End /TN $TaskName 2>&1 | Out-Null
& schtasks.exe /Delete /F /TN $TaskName 2>&1 | Out-Null

# Encerra processos que tenham sobrado desta instalação (Python e FFmpeg)
$prefix = (Resolve-Path $InstallDir).Path
if ($prefix) {
    Get-Process python, pythonw, ffmpeg, ffprobe |
        Where-Object { $_.Path -and $_.Path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) } |
        Stop-Process -Force
}
Start-Sleep -Seconds 2

if (-not $KeepFirewall) {
    Get-NetFirewallRule -DisplayName $TaskName | Remove-NetFirewallRule
    & netsh.exe advfirewall firewall delete rule name="$TaskName" 2>&1 | Out-Null
    Get-NetFirewallRule -DisplayName "$TaskName (busca na rede)" | Remove-NetFirewallRule
    & netsh.exe advfirewall firewall delete rule name="$TaskName (busca na rede)" 2>&1 | Out-Null
}
exit 0
