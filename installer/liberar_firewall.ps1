# Libera o Vision IA no Firewall do Windows: as portas do servidor (TCP), a busca pelos clientes (UDP 37020) e, num
# servidor de IA (VMS_FUNCOES com ia_rede), a porta da IA pela rede (VMS_IA_PORTA, TCP 37510 por padrão).
# Chamado pelo instalador (instalar_servico.ps1) e pelo atalho "Liberar o Vision IA no Firewall do Windows".
#
# As portas vêm de <DataDir>\vision-ia.env (VMS_PORT e VMS_HTTPS_PORT) quando não são informadas: rodar este
# script de novo depois de trocar a porta no arquivo refaz as regras com as portas certas.
#
# -Firewall:
#   todas    (padrão) vale em todos os tipos de rede. O Windows costuma marcar a rede como "Pública" sozinho, e
#            uma regra só para redes privadas deixaria as estações sem conseguir conectar.
#   privadas só redes privadas e de domínio (como nas versões até a 1.3.1).
#   nao      não cria regra (e remove as do Vision IA): para quem administra o firewall por outro meio.
# Informado, o valor fica gravado em vision-ia.env (VISIONIA_FIREWALL=) e vale nas próximas atualizações.
#
# Códigos de saída: 0 = regras criadas (ou dispensadas com "nao"); 1 = não foi possível criar as regras.
param(
    [Parameter(Mandatory = $true)][string]$DataDir,
    [int]$Port = 0,
    [int]$HttpsPort = 0,
    [string]$Firewall = ''
)
$ErrorActionPreference = 'Stop'
$Rule = 'Vision IA'
$DiscoveryRule = "$Rule (busca na rede)"
$IaRule = "$Rule (IA pela rede)"        # servidor de IA (D3): porta que os servidores de vídeo usam
$DiscoveryPort = 37020
$config = Join-Path $DataDir 'vision-ia.env'
$logDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'instalacao.log'
# O arquivo de configuração é gravado pelo instalador na página de código do Windows: ler e gravar em Latin-1
# devolve cada byte como estava
$Latin1 = [System.Text.Encoding]::GetEncoding(28591)

function Log([string]$msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    Write-Host $line
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

function Get-EnvValue([string]$name) {
    if (-not (Test-Path -LiteralPath $config)) { return '' }
    foreach ($l in [System.IO.File]::ReadAllLines($config, $Latin1)) {
        if ($l.StartsWith("$name=")) { return $l.Substring($name.Length + 1).Trim() }
    }
    return ''
}

function Set-EnvValue([string]$name, [string]$value) {
    if (-not (Test-Path -LiteralPath $config)) { return }
    $lines = New-Object System.Collections.Generic.List[string]
    $found = $false
    foreach ($l in [System.IO.File]::ReadAllLines($config, $Latin1)) {
        if ($l.StartsWith("$name=")) {
            if (-not $found) { $lines.Add("$name=$value") }
            $found = $true
        } else { $lines.Add($l) }
    }
    if (-not $found) { $lines.Add("$name=$value") }
    [System.IO.File]::WriteAllText($config, (($lines -join "`r`n") + "`r`n"), $Latin1)
}

function Normalize([string]$v) {
    switch -Regex ($v.Trim().ToLowerInvariant()) {
        '^(todas|todos|any|all)$' { return 'todas' }
        '^(privadas|privada|privado|private)$' { return 'privadas' }
        '^(nao|não|no|0|off)$' { return 'nao' }
    }
    return ''
}

function Read-Port([int]$given, [string]$name, [int]$default) {
    if ($given -ge 1 -and $given -le 65535) { return $given }
    $n = 0
    if ([int]::TryParse((Get-EnvValue $name), [ref]$n) -and $n -ge 1 -and $n -le 65535) { return $n }
    return $default
}

# Programas externos não podem interromper o script com as mensagens de erro deles (PowerShell 5.1)
function Netsh([string[]]$params) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = (& netsh.exe @params 2>&1 | Out-String).Trim()
        $code = $LASTEXITCODE
    } catch {
        $out = $_.Exception.Message
        $code = -1
    } finally { $ErrorActionPreference = $old }
    Log "netsh $($params -join ' ') -> código $code $out"
    return $code
}

function Remove-Rule([string]$name) {
    try { Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue } catch { }
}

# Cria a regra de entrada; devolve $true se ela existe ao final
function Add-Rule([string]$name, [string]$protocol, [int[]]$ports, [string[]]$profiles, [string]$what) {
    Remove-Rule $name
    $list = ($ports | ForEach-Object { "$_" }) -join ','
    try {
        New-NetFirewallRule -DisplayName $name -Description "Vision IA: $what" -Direction Inbound -Protocol $protocol `
            -LocalPort $ports -Action Allow -Profile $profiles -Enabled True | Out-Null
    } catch {
        Log "Aviso: New-NetFirewallRule falhou ($($_.Exception.Message)). Tentando netsh..."
        $prof = if ($profiles -contains 'Any') { 'any' } else { 'private,domain' }
        Netsh @('advfirewall', 'firewall', 'delete', 'rule', "name=$name") | Out-Null
        Netsh @('advfirewall', 'firewall', 'add', 'rule', "name=$name", 'dir=in', 'action=allow',
            "protocol=$protocol", "localport=$list", "profile=$prof") | Out-Null
    }
    $ok = $false
    try { $ok = [bool](Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue) } catch { }
    if (-not $ok) {
        # Sem os cmdlets (módulo NetSecurity ausente), confere pelo netsh
        $old = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { & netsh.exe advfirewall firewall show rule "name=$name" 2>&1 | Out-Null; $ok = ($LASTEXITCODE -eq 0) } catch { } finally { $ErrorActionPreference = $old }
    }
    return $ok
}

# ------------------------------------------------------------------ o que liberar
$mode = Normalize $Firewall
if ($Firewall -ne '' -and $mode -eq '') { Log "Aviso: opção de firewall desconhecida ('$Firewall'); usando a gravada ou 'todas'." }
if ($mode -ne '') {
    try { Set-EnvValue 'VISIONIA_FIREWALL' $mode } catch { Log "Aviso: não foi possível gravar a opção do firewall: $($_.Exception.Message)" }
} else {
    $mode = Normalize (Get-EnvValue 'VISIONIA_FIREWALL')
    if ($mode -eq '') { $mode = 'todas' }
}
$Port = Read-Port $Port 'VMS_PORT' 8080
$HttpsPort = Read-Port $HttpsPort 'VMS_HTTPS_PORT' 8443
$ports = @($Port)
if ($HttpsPort -ne $Port) { $ports += $HttpsPort }

# Servidor de IA: a porta da IA pela rede (VMS_FUNCOES com ia_rede; VMS_IA_PORTA, padrão 37510)
$funcoes = (Get-EnvValue 'VMS_FUNCOES').ToLowerInvariant()
$iaPorta = Read-Port 0 'VMS_IA_PORTA' 37510
$serveIa = ($funcoes -split '[,; ]+') -contains 'ia_rede'

if ($mode -eq 'nao') {
    Remove-Rule $Rule
    Remove-Rule $DiscoveryRule
    Remove-Rule $IaRule
    Log "Firewall do Windows: nenhuma regra criada (opção 'nao'). Libere as portas TCP $($ports -join ' e ') e a UDP $DiscoveryPort por conta própria."
    exit 0
}

$profiles = if ($mode -eq 'privadas') { @('Domain', 'Private') } else { @('Any') }
$where = if ($mode -eq 'privadas') { 'redes privadas e de domínio' } else { 'todos os tipos de rede' }

$ok = Add-Rule $Rule 'TCP' $ports $profiles 'acesso das estações e do navegador ao servidor'
if ($ok) { Log "Firewall do Windows: portas TCP $($ports -join ' e ') liberadas ($where)." }
else { Log "ERRO: não foi possível liberar as portas TCP $($ports -join ' e ') no Firewall do Windows. Libere-as manualmente." }

$okBusca = Add-Rule $DiscoveryRule 'UDP' @($DiscoveryPort) $profiles 'busca do servidor pelo Vision IA Cliente'
if ($okBusca) { Log "Firewall do Windows: busca pelos clientes liberada (UDP $DiscoveryPort, $where)." }
else { Log "Aviso: a busca pelos clientes (UDP $DiscoveryPort) não foi liberada; as estações precisam informar o IP e a porta." }

if ($serveIa) {
    $okIa = Add-Rule $IaRule 'TCP' @($iaPorta) $profiles 'IA pela rede para outros servidores Vision IA (TLS com certificado)'
    if ($okIa) { Log "Firewall do Windows: IA pela rede liberada (TCP $iaPorta, $where)." }
    else { Log "ERRO: a porta da IA pela rede (TCP $iaPorta) não foi liberada; os servidores de vídeo não vão conseguir usar este servidor de IA." }
} else {
    Remove-Rule $IaRule   # não atende mais a IA de outros: a porta volta a ficar fechada
}

# Situação das redes deste computador (ajuda o suporte quando uma estação não conecta)
try {
    Get-NetConnectionProfile -ErrorAction SilentlyContinue | ForEach-Object {
        Log "Rede '$($_.InterfaceAlias)' ($($_.Name)): o Windows a trata como $($_.NetworkCategory)."
        if ($mode -eq 'privadas' -and "$($_.NetworkCategory)" -eq 'Public') {
            Log "AVISO: essa rede está como Pública e a liberação vale só para redes privadas: as estações não vão conectar por ela."
        }
    }
    Get-NetFirewallProfile -ErrorAction SilentlyContinue | Where-Object { -not $_.Enabled } | ForEach-Object {
        Log "Firewall do Windows desligado no perfil $($_.Name)."
    }
} catch { }

if ($ok) { exit 0 }
exit 1
