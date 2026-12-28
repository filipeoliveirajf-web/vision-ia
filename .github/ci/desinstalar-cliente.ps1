# Abre o instalador do Cliente num Windows que já o tem, escolhe "Desinstalar" na tela, confirma e pede para apagar
# os dados do usuário: os mesmos cliques de uma pessoa. Confere que nada sobrou.
param([Parameter(Mandatory = $true)][string]$Setup)
$ErrorActionPreference = 'Stop'
Add-Type @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
public static class Tela {
  delegate bool CB(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(CB cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, CB cb, IntPtr l);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
  [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  static string Texto(IntPtr h) { var s = new StringBuilder(500); GetWindowText(h, s, 500); return s.ToString(); }
  static string Classe(IntPtr h) { var s = new StringBuilder(99); GetClassName(h, s, 99); return s.ToString(); }
  public static List<string> Botoes() {   // "janela | id | texto" dos botões visíveis dos diálogos do Vision IA
    var r = new List<string>();
    Cada((d, b) => { r.Add(Texto(d) + " | " + GetDlgCtrlID(b) + " | " + Texto(b)); return false; });
    return r;
  }
  static bool Cada(Func<IntPtr, IntPtr, bool> f) {
    bool feito = false;
    EnumWindows((d, l) => {
      if (!IsWindowVisible(d) || Classe(d) != "#32770" || !Texto(d).Contains("Vision IA")) return true;
      EnumChildWindows(d, (b, l2) => {
        if (Classe(b) == "Button" && IsWindowVisible(b) && IsWindowEnabled(b) && f(d, b)) { feito = true; return false; }
        return true;
      }, IntPtr.Zero);
      return !feito;
    }, IntPtr.Zero);
    return feito;
  }
  // Clica no botão com este id e/ou texto (sem o "&" do atalho)
  public static bool Clicar(int id, string texto) {
    return Cada((d, b) => {
      if (id > 0 && GetDlgCtrlID(b) != id) return false;
      if (texto != null && Texto(b).Replace("&", "") != texto) return false;
      return PostMessage(b, 0x00F5, IntPtr.Zero, IntPtr.Zero);
    });
  }
}
'@
function Clicar([int]$id, [string]$texto, [string]$passo) {
  foreach ($i in 1..60) {
    if ([Tela]::Clicar($id, $(if ($texto) { $texto } else { [NullString]::Value }))) { Write-Host "ok: $passo"; Start-Sleep -Milliseconds 1500; return }
    Start-Sleep -Milliseconds 500
  }
  [Tela]::Botoes() | Out-Host
  throw "Não achei o botão: $passo"
}
$pasta = 'C:\Program Files\Vision IA Cliente'
$chave = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\VisionIACliente'
if ((Get-ItemProperty $chave).QuietUninstallString -ne "`"$pasta\Desinstalar.exe`" /S") { throw 'Sem a desinstalação silenciosa no registro' }
if (-not (Test-Path (Join-Path $env:APPDATA 'Vision IA Cliente'))) { throw 'O teste esperava os dados do usuário' }
Start-Process -FilePath $Setup
Clicar 1 '' 'boas-vindas: avançar'
Clicar 0 'Desinstalar' 'já instalado: opção Desinstalar'
Clicar 1 '' 'já instalado: avançar'
# O instalador fecha e abre o desinstalador (o botão dele se chama Desinstalar)
Start-Sleep -Seconds 3
Clicar 1 '' 'desinstalador: confirmar'
Clicar 6 '' 'apagar os dados do usuário: sim'
Start-Sleep -Seconds 2
Clicar 1 '' 'desinstalador: fechar'
Start-Sleep -Seconds 2
foreach ($c in $pasta, $chave, (Join-Path $env:APPDATA 'Vision IA Cliente'), (Join-Path $env:LOCALAPPDATA 'Vision IA Cliente'),
    "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Vision IA Cliente", "$env:PUBLIC\Desktop\Vision IA Cliente.lnk") {
  if (Test-Path $c) { Get-ChildItem $c -Recurse -ErrorAction SilentlyContinue | Out-Host; throw "Sobrou: $c" }
}
Write-Host 'OK: o instalador do Cliente ofereceu desinstalar e não sobrou nada'
