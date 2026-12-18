# Verificação de requisitos antes de instalar (D3): o mínimo para o Vision IA funcionar com a função escolhida.
# Não mede capacidade (quantas câmeras cabem): isso depende das câmeras e dos analíticos e é medido no próprio
# servidor depois de instalado (Desempenho da IA > Medir capacidade).
#
# Saída: uma linha por aviso. Código 0 = tudo certo; 1 = há avisos (a instalação pode continuar).
param(
    [string]$DataDir = "$env:ProgramData\Vision IA",
    [string]$Funcoes = 'completo'
)
$ErrorActionPreference = 'Continue'
$avisos = New-Object System.Collections.Generic.List[string]
$info = New-Object System.Collections.Generic.List[string]
$gravacao = $Funcoes -ne 'ia'
$ia = $Funcoes -ne 'video'

# Memória
try {
    $ram = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
    $info.Add("Memória: $ram GB")
    $minimo = if ($ia) { 8 } else { 4 }
    if ($ram -lt $minimo) { $avisos.Add("Memória de $ram GB: o mínimo para esta função é $minimo GB.") }
} catch { $info.Add("Memória: não foi possível ler") }

# Processador
try {
    $nucleos = [Environment]::ProcessorCount
    $info.Add("Processador: $nucleos núcleo(s) lógico(s)")
    if ($nucleos -lt 4) { $avisos.Add("Processador com $nucleos núcleo(s): o mínimo é 4 (o vídeo e a IA dividem o processador).") }
} catch { }

# Disco da pasta de dados (gravações)
try {
    $raiz = [System.IO.Path]::GetPathRoot($DataDir)
    $d = New-Object System.IO.DriveInfo($raiz)
    $livre = [math]::Round($d.AvailableFreeSpace / 1GB, 0)
    $info.Add("Disco $raiz livre: $livre GB")
    $minimo = if ($gravacao) { 100 } else { 10 }
    if ($livre -lt $minimo) {
        $avisos.Add("Disco $raiz com $livre GB livres: " + $(if ($gravacao) { "pouco para gravações (mínimo $minimo GB; use um disco dedicado às gravações)." } else { "o mínimo é $minimo GB." }))
    }
} catch { $info.Add("Disco: não foi possível ler") }

# Placa de vídeo (só informa: sem placa a IA roda no processador, mais devagar)
if ($ia) {
    try {
        $placas = @(Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA|AMD|Radeon|Intel.*(Arc|Iris|UHD)' } | ForEach-Object { $_.Name })
        if ($placas.Count) { $info.Add("Placa(s) de vídeo: $($placas -join '; ')") }
        else {
            $info.Add("Placa de vídeo: nenhuma encontrada")
            if ($Funcoes -eq 'ia') { $avisos.Add("Nenhuma placa de vídeo NVIDIA, AMD ou Intel encontrada: o servidor de IA vai rodar a IA no processador, com bem menos câmeras analisadas.") }
        }
    } catch { }
}

foreach ($l in $info) { Write-Output "INFO $l" }
foreach ($a in $avisos) { Write-Output "AVISO $a" }
try {
    $logDir = Join-Path $DataDir 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $stamp = "{0:yyyy-MM-dd HH:mm:ss}" -f (Get-Date)
    $linhas = @("$stamp Requisitos ($Funcoes):") + ($info | ForEach-Object { "$stamp   $_" }) + ($avisos | ForEach-Object { "$stamp   AVISO: $_" })
    Add-Content -Path (Join-Path $logDir 'instalacao.log') -Value $linhas -Encoding UTF8
} catch { }
if ($avisos.Count) { exit 1 }
exit 0
