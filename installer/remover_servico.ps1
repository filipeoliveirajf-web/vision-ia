# Para e remove o serviço do Vision IA. Chamado pelo instalador (atualização) e pelo desinstalador.
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [switch]$KeepFirewall
)
$ErrorActionPreference = 'SilentlyContinue'
$TaskName = 'Vision IA'

Stop-ScheduledTask -TaskName $TaskName
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false

# Encerra processos que tenham sobrado desta instalação (Python e FFmpeg)
$prefix = (Resolve-Path $InstallDir -ErrorAction SilentlyContinue).Path
if ($prefix) {
    Get-Process python, pythonw, ffmpeg, ffprobe -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) } |
        Stop-Process -Force
}
Start-Sleep -Seconds 2

if (-not $KeepFirewall) {
    Get-NetFirewallRule -DisplayName $TaskName | Remove-NetFirewallRule
}
