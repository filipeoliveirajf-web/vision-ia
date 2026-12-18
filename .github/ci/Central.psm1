# Funções da CI para entrar na Central como uma pessoa entra: senha + código do aplicativo autenticador (D7).
# No primeiro acesso de cada usuário a verificação em duas etapas é cadastrada e o segredo fica em
# $env:RUNNER_TEMP (só nesta execução da CI). O mesmo código não vale duas vezes: cada login usa um passo de
# 30 s ainda não usado (espera o próximo quando precisa).

function Get-Totp([string]$Segredo, [long]$Passo) {
  $alf = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  $bits = -join ($Segredo.Trim().ToUpper().ToCharArray() | ForEach-Object { [Convert]::ToString($alf.IndexOf([string]$_), 2).PadLeft(5, '0') })
  $chave = [byte[]]@(for ($i = 0; $i + 8 -le $bits.Length; $i += 8) { [Convert]::ToByte($bits.Substring($i, 8), 2) })
  $msg = [BitConverter]::GetBytes([long]$Passo)
  if ([BitConverter]::IsLittleEndian) { [Array]::Reverse($msg) }
  $h = [System.Security.Cryptography.HMACSHA1]::new($chave).ComputeHash($msg)
  $o = $h[$h.Length - 1] -band 15
  $n = ([int]($h[$o] -band 0x7f) -shl 24) -bor ([int]$h[$o + 1] -shl 16) -bor ([int]$h[$o + 2] -shl 8) -bor [int]$h[$o + 3]
  return ($n % 1000000).ToString('000000')
}

function Get-PassoAgora { [long][math]::Floor([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() / 30) }

function Get-ArquivoMfa([string]$Usuario, [string]$Tipo) {
  $pasta = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [IO.Path]::GetTempPath() }
  Join-Path $pasta "mfa-$Usuario.$Tipo"
}

# Código de um passo ainda não usado por este usuário (anota o passo como usado)
function Get-CodigoCentral([string]$Usuario) {
  $seg = Get-Content (Get-ArquivoMfa $Usuario 'segredo') -Raw
  $arqPasso = Get-ArquivoMfa $Usuario 'passo'
  $ult = if (Test-Path $arqPasso) { [long](Get-Content $arqPasso -Raw) } else { 0 }
  $p = [math]::Max((Get-PassoAgora), $ult + 1)
  while ($p -gt (Get-PassoAgora) + 1) { Start-Sleep 2 }
  Set-Content $arqPasso $p
  return Get-Totp $seg $p
}

function Enter-Central([string]$Usuario, [string]$Senha, [string]$Base = 'https://127.0.0.1:37500') {
  $s = New-Object Microsoft.PowerShell.Commands.WebRequestSession
  $codigo = if (Test-Path (Get-ArquivoMfa $Usuario 'segredo')) { Get-CodigoCentral $Usuario } else { '' }
  $r = Invoke-RestMethod "$Base/api/login" -Method Post -WebSession $s -SkipCertificateCheck -ContentType 'application/json' `
    -Body (@{ usuario = $Usuario; senha = $Senha; codigo = $codigo } | ConvertTo-Json)
  if ($r.mfa_codigo) { throw "A Central pediu o código de $Usuario e a CI não tem o segredo dele" }
  if ($r.cadastrar_mfa) {
    $ini = Invoke-RestMethod "$Base/api/eu/mfa/inicio" -Method Post -WebSession $s -SkipCertificateCheck
    Set-Content (Get-ArquivoMfa $Usuario 'segredo') $ini.segredo
    Remove-Item (Get-ArquivoMfa $Usuario 'passo') -ErrorAction SilentlyContinue
    $a = Invoke-RestMethod "$Base/api/eu/mfa/ativar" -Method Post -WebSession $s -SkipCertificateCheck -ContentType 'application/json' `
      -Body (@{ codigo = (Get-CodigoCentral $Usuario) } | ConvertTo-Json)
    if (@($a.codigos_recuperacao).Count -ne 8) { throw "Cadastro da verificação de $Usuario sem os códigos de recuperação" }
    Write-Host "verificação em duas etapas cadastrada para $Usuario"
  }
  return $s
}

Export-ModuleMember -Function Get-Totp, Get-CodigoCentral, Enter-Central
