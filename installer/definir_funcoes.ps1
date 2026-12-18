# Grava as funções do servidor escolhidas na instalação (D3) em <DataDir>\vision-ia.env:
#   completo  vídeo, gravação e IA neste computador (padrão; o que sempre foi)
#   video     vídeo e gravação; a IA das câmeras vem de outro servidor (-IaRemota, pode ficar para depois)
#   ia        servidor de IA: atende a IA de outros servidores pela rede (-IaPorta), sem câmeras
# O servidor lê esses valores ao iniciar; se mudarem (reinstalação com outro componente), passam a valer de novo.
# Depois podem ser trocadas pelo painel (Manutenção > Funções deste servidor).
param(
    [Parameter(Mandatory = $true)][string]$DataDir,
    [Parameter(Mandatory = $true)][string]$Funcoes,
    [string]$IaRemota = '',
    [int]$IaPorta = 37510
)
$ErrorActionPreference = 'Stop'
$config = Join-Path $DataDir 'vision-ia.env'
$logDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'instalacao.log'
$Latin1 = [System.Text.Encoding]::GetEncoding(28591)   # o instalador grava o arquivo na página de código do Windows

function Log([string]$msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    Write-Host $line
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

$lista = switch ($Funcoes.Trim().ToLowerInvariant()) {
    'completo' { 'video,gravacao,ia' }
    'video' { 'video,gravacao' }
    'ia' { 'ia,ia_rede' }
    default { '' }
}
if (-not $lista) { Log "ERRO: componente desconhecido '$Funcoes' (use completo, video ou ia)"; exit 1 }
if ($IaPorta -lt 1024 -or $IaPorta -gt 65535) { Log "ERRO: porta da IA inválida ($IaPorta)"; exit 1 }
$remota = if ($Funcoes -eq 'video') { $IaRemota.Trim() } else { '' }
if ($remota -and $remota -notmatch '^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:.]+\](:\d{1,5})?$') {
    Log "ERRO: endereço do servidor de IA inválido ('$remota')"; exit 1
}

$valores = [ordered]@{ 'VMS_FUNCOES' = $lista; 'VMS_IA_REMOTA' = $remota; 'VMS_IA_PORTA' = "$IaPorta" }
$linhas = New-Object System.Collections.Generic.List[string]
if (Test-Path -LiteralPath $config) {
    foreach ($l in [System.IO.File]::ReadAllLines($config, $Latin1)) {
        $nome = ($l -split '=', 2)[0]
        if (-not $valores.Contains($nome)) { $linhas.Add($l) }
    }
}
foreach ($k in $valores.Keys) { $linhas.Add("$k=$($valores[$k])") }
[System.IO.File]::WriteAllText($config, (($linhas -join "`r`n") + "`r`n"), $Latin1)
Log "Funções do servidor: $Funcoes ($lista)$(if ($remota) { ", IA remota em $remota" })$(if ($Funcoes -eq 'ia') { ", IA pela rede na porta $IaPorta" })"
exit 0
