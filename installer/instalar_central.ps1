# Registra a Central de Infraestrutura do Vision IA como Serviço do Windows ("Vision IA Central", conta SYSTEM,
# início automático), libera as portas no Firewall do Windows e espera a Central responder.
# Chamado pelo instalador da Central. Registra tudo em <DataDir>\logs\instalacao.log.
#
# Na primeira vez a Central cria o próprio banco PostgreSQL (pasta "banco" em <DataDir>), a autoridade
# certificadora dos servidores (pasta "certificados") e o usuário admin (senha em senha-inicial.txt).
#
# -Firewall:
#   todas    (padrão) as regras valem em todos os tipos de rede (o Windows costuma marcar a rede como Pública).
#   privadas só redes privadas e de domínio.
#   nao      não cria regra (e remove as da Central): para quem administra o firewall por outro meio.
# Informado, o valor fica gravado em central.env (VISIONIA_FIREWALL=) e vale nas próximas atualizações.
#
# Códigos de saída:
#   0 = serviço registrado e respondendo
#   2 = serviço registrado, mas ainda não respondeu no tempo de espera
#   3 = a porta da interface já está em uso por outro programa
#   1 = não foi possível registrar o serviço
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$DataDir,
    [string]$Firewall = ''
)
$ErrorActionPreference = 'Stop'
$ServiceName = 'Vision IA Central'
$Rule = 'Vision IA Central'
$logDir = Join-Path $DataDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'instalacao.log'
$config = Join-Path $DataDir 'central.env'
$Latin1 = [System.Text.Encoding]::GetEncoding(28591)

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

function Read-Port([string]$name, [int]$default) {
    $n = 0
    if ([int]::TryParse((Get-EnvValue $name), [ref]$n) -and $n -ge 1 -and $n -le 65535) { return $n }
    return $default
}

function Normalize([string]$v) {
    switch -Regex ($v.Trim().ToLowerInvariant()) {
        '^(todas|todos|any|all)$' { return 'todas' }
        '^(privadas|privada|privado|private)$' { return 'privadas' }
        '^(nao|não|no|0|off)$' { return 'nao' }
    }
    return ''
}

function Remove-Rule([string]$name) {
    try { Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue } catch { }
}

# Cria a regra de entrada; devolve $true se ela existe ao final
function Add-Rule([string]$name, [int[]]$ports, [string[]]$profiles) {
    Remove-Rule $name
    $list = ($ports | ForEach-Object { "$_" }) -join ','
    try {
        New-NetFirewallRule -DisplayName $name -Description 'Vision IA Central: interface (HTTPS) e canal dos servidores (gRPC com TLS)' `
            -Direction Inbound -Protocol TCP -LocalPort $ports -Action Allow -Profile $profiles -Enabled True | Out-Null
    } catch {
        Log "Aviso: New-NetFirewallRule falhou ($($_.Exception.Message)). Tentando netsh..."
        $prof = if ($profiles -contains 'Any') { 'any' } else { 'private,domain' }
        Run 'netsh.exe' @('advfirewall', 'firewall', 'delete', 'rule', "name=$name") | Out-Null
        Run 'netsh.exe' @('advfirewall', 'firewall', 'add', 'rule', "name=$name", 'dir=in', 'action=allow',
            'protocol=TCP', "localport=$list", "profile=$prof") | Out-Null
    }
    $ok = $false
    try { $ok = [bool](Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue) } catch { }
    if (-not $ok) { $ok = (Run 'netsh.exe' @('advfirewall', 'firewall', 'show', 'rule', "name=$name")) -eq 0 }
    return $ok
}

Log "=== Registro do serviço Vision IA Central ==="
Log ("Windows {0} | PowerShell {1} | 64 bits: {2}" -f [Environment]::OSVersion.Version, $PSVersionTable.PSVersion, [Environment]::Is64BitProcess)
$Port = Read-Port 'VISIONIA_CENTRAL_PORTA' 37500
$GrpcPort = Read-Port 'VISIONIA_CENTRAL_PORTA_GRPC' 37501
Log "Instalação: $InstallDir | Dados: $DataDir | Interface: $Port | Servidores (gRPC): $GrpcPort"

$python = Join-Path $InstallDir 'python\python.exe'
$svcExe = Join-Path $InstallDir 'servico\VisionIA-Servico.exe'
foreach ($f in @($python, $svcExe, (Join-Path $InstallDir 'central\__main__.py'), (Join-Path $InstallDir 'pgsql\bin\pg_ctl.exe'), $config)) {
    if (-not (Test-Path $f)) { Log "ERRO: arquivo não encontrado: $f"; exit 1 }
}

# 1) Para a versão anterior (atualização): a Central fecha e desliga o banco antes da troca
try {
    & (Join-Path $PSScriptRoot 'remover_central.ps1') -InstallDir $InstallDir -DataDir $DataDir -KeepFirewall
} catch { Log "Aviso ao parar a versão anterior: $($_.Exception.Message)" }

# 2) Portas livres?
foreach ($p in @($Port, $GrpcPort)) {
    try {
        $busy = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($busy) {
            $proc = Get-Process -Id $busy.OwningProcess -ErrorAction SilentlyContinue
            Log "ERRO: a porta $p já está em uso por '$($proc.ProcessName)' (PID $($busy.OwningProcess)). Troque a porta em $config."
            exit 3
        }
    } catch { Log "Aviso: não foi possível verificar a porta ${p}: $($_.Exception.Message)" }
}

# 3) Serviço do Windows (conta SYSTEM, início automático, recuperação pelo Windows)
try {
    $bin = "`"$svcExe`" --central --dados `"$DataDir`""
    New-Service -Name $ServiceName -BinaryPathName $bin -DisplayName $ServiceName -StartupType Automatic `
        -Description 'Central de Infraestrutura do Vision IA (servidores, saúde, alertas e banco PostgreSQL próprio)' -ErrorAction Stop | Out-Null
    Run 'sc.exe' @('failure', $ServiceName, 'reset=', '86400', 'actions=', 'restart/5000/restart/15000/restart/60000') | Out-Null
    Run 'sc.exe' @('failureflag', $ServiceName, '1') | Out-Null
    Log "Serviço do Windows registrado ($bin)."
} catch {
    Log "ERRO: não foi possível registrar o Serviço do Windows: $($_.Exception.Message)"
    exit 1
}

# 4) Firewall do Windows: interface (HTTPS) e canal dos servidores (gRPC). Falha aqui não impede o
#    funcionamento neste computador; fica registrada para o suporte.
try {
    $mode = Normalize $Firewall
    if ($Firewall -ne '' -and $mode -eq '') { Log "Aviso: opção de firewall desconhecida ('$Firewall'); usando a gravada ou 'todas'." }
    if ($mode -ne '') { Set-EnvValue 'VISIONIA_FIREWALL' $mode }
    else { $mode = Normalize (Get-EnvValue 'VISIONIA_FIREWALL'); if ($mode -eq '') { $mode = 'todas' } }
    if ($mode -eq 'nao') {
        Remove-Rule $Rule
        Log "Firewall do Windows: nenhuma regra criada (opção 'nao'). Libere as portas TCP $Port e $GrpcPort por conta própria."
    } else {
        $profiles = if ($mode -eq 'privadas') { @('Domain', 'Private') } else { @('Any') }
        if (Add-Rule $Rule @($Port, $GrpcPort) $profiles) { Log "Firewall do Windows: portas TCP $Port e $GrpcPort liberadas ($mode)." }
        else { Log "AVISO: não foi possível liberar as portas TCP $Port e $GrpcPort no Firewall do Windows. Libere-as manualmente." }
    }
} catch { Log "AVISO: o Firewall do Windows não foi liberado: $($_.Exception.Message)" }

# 5) Inicia e espera responder (na primeira vez cria o banco: pode levar alguns minutos)
try { Start-Service -Name $ServiceName -ErrorAction Stop } catch { Log "Aviso ao iniciar o serviço: $($_.Exception.Message)" }
Log "Serviço iniciado; aguardando a Central responder..."
# Certificado da própria Central (autoridade dela, ainda não confiada pelo Windows): só para esta verificação local
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
# (callback em C#: um bloco de script do PowerShell pode ser chamado fora do runspace e falhar)
try {
    Add-Type -TypeDefinition @"
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
public static class VisionIACentralVerificacao {
    static bool Aceitar(object s, X509Certificate c, X509Chain ch, SslPolicyErrors e) { return true; }
    public static void Ligar() { ServicePointManager.ServerCertificateValidationCallback = Aceitar; }
}
"@
    [VisionIACentralVerificacao]::Ligar()
} catch { Log "Aviso: verificação local do certificado: $($_.Exception.Message)"; [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true } }
$deadline = (Get-Date).AddSeconds(300)
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "https://127.0.0.1:$Port/api/saude"
        if ($r.StatusCode -eq 200 -and $r.Content -match '"ok"\s*:\s*true') {
            Log "OK: Central respondendo em https://localhost:$Port ($($r.Content))"
            $senha = Join-Path $DataDir 'senha-inicial.txt'
            if (Test-Path $senha) { Log "Senha inicial do usuário admin em $senha" }
            exit 0
        }
    } catch { }
    Start-Sleep -Seconds 2
}
Log "AVISO: o serviço foi registrado, mas a Central não respondeu em 5 minutos. Últimas linhas dos logs:"
foreach ($name in 'servico.log', 'central.log', 'pg_ctl.log', 'postgresql.log') {
    $f = Join-Path $logDir $name
    if (Test-Path $f) { Get-Content $f -Tail 25 | ForEach-Object { Log "  [$name] $_" } }
}
exit 2
