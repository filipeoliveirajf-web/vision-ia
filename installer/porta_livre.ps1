# Devolve, como código de saída, a primeira porta TCP livre a partir de -Inicio (0 = nenhuma encontrada).
# Usado pelo instalador para escolher a porta do Vision IA numa instalação nova: a porta própria do produto
# (37080; 37443 no HTTPS) ou a seguinte que estiver livre, se outro programa já usa aquela neste computador.
# O teste é abrir a porta de verdade, que também pega as faixas que o Windows reserva (Hyper-V, WSL, Docker).
param(
    [int]$Inicio = 37080,
    [int]$Evitar = 0,
    [int]$Tentativas = 200
)
$porta = $Inicio
$n = 0
while ($n -lt $Tentativas -and $porta -ge 1 -and $porta -le 65535) {
    if ($porta -ne $Evitar) {
        $livre = $false
        try {
            $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Any, $porta)
            $l.ExclusiveAddressUse = $true
            $l.Start()
            $l.Stop()
            $livre = $true
        } catch { $livre = $false }
        if ($livre) { exit $porta }
    }
    $porta++
    $n++
}
exit 0
