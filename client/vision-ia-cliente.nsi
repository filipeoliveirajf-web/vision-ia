; Instalador do Vision IA Cliente (Windows 10/11)
; Gerado por installer/build_client.sh. Defina VERSION, STAGE e OUTFILE ao chamar o makensis.
;
; Instalação silenciosa (vários computadores):
;   VisionIA-Cliente-Setup.exe /S /SERVIDOR=192.168.0.10:37080 /AUTOABRIR=1 /TELACHEIA=1
;   (sem a porta, vale a 37080; o Cliente tenta sozinho a 8080 dos servidores instalados antes da 1.3.2)

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!ifndef STAGE
  !error "Defina STAGE (pasta com os arquivos do cliente)"
!endif
!ifndef OUTFILE
  !define OUTFILE "VisionIA-Cliente-Setup-${VERSION}.exe"
!endif

!define APP "Vision IA Cliente"
!define EXE "VisionIA-Cliente.exe"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\VisionIACliente"

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"
!include "WordFunc.nsh"

Name "${APP}"
OutFile "${OUTFILE}"

; Assinatura do desinstalador (installer/assinar.sh, só com o certificado da empresa: -DASSINAR=...)
!ifdef ASSINAR
  !uninstfinalize '"${ASSINAR}" "%1"' = 0
!endif
InstallDir "$PROGRAMFILES64\${APP}"
InstallDirRegKey HKLM "${UNINST_KEY}" "InstallLocation"
RequestExecutionLevel admin
BrandingText "${APP} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "Instalador do ${APP}"
VIAddVersionKey "LegalCopyright" "Vision IA"

!define MUI_ICON "${STAGE}\vision-ia.ico"
!define MUI_UNICON "${STAGE}\vision-ia.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalação do ${APP}"
!define MUI_WELCOMEPAGE_TEXT "Este assistente vai instalar o ${APP} ${VERSION}.$\r$\n$\r$\nO Cliente é para os computadores dos operadores: ele se conecta a um ou mais computadores com o Vision IA Servidor (que grava e analisa as câmeras) e abre o monitoramento numa janela própria.$\r$\n$\r$\nEste computador não grava nem processa vídeo: tudo fica no servidor.$\r$\n$\r$\nClique em Avançar para continuar."
!define MUI_FINISHPAGE_TITLE "${APP} instalado"
!define MUI_FINISHPAGE_TEXT "Abra o ${APP} e clique em $\"Procurar na rede$\" para encontrar os servidores, ou em $\"Adicionar$\" para informar o IP e a porta mostrados no servidor (Configurações → Servidor e estações)."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o ${APP} agora"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApp

Var Server
Var AutoOpen
Var FullScreen

!insertmacro MUI_PAGE_WELCOME
Page custom JaInstaladoPage JaInstaladoPageLeave
!insertmacro MUI_PAGE_LICENSE "${STAGE}\LICENCAS.txt"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "PortugueseBR"

!define PRODUTO_PAGINA "${APP}"
!define JA_MANTEM "Mantém a lista de servidores e as preferências."
!include /CHARSET=UTF8 "${COMUM}/ja_instalado.nsh"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "O ${APP} requer Windows de 64 bits."
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin8}
    MessageBox MB_ICONSTOP "O ${APP} requer Windows 8, 8.1, 10 ou 11, ou Windows Server 2012 ou mais novo (64 bits)." /SD IDOK
    Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  ${GetParameters} $R0
  StrCpy $Server ""
  ClearErrors
  ${GetOptions} $R0 "/SERVIDOR=" $R1
  ${IfNot} ${Errors}
    StrCpy $Server $R1
  ${EndIf}
  StrCpy $AutoOpen "0"
  ClearErrors
  ${GetOptions} $R0 "/AUTOABRIR=" $R1
  ${IfNot} ${Errors}
    StrCpy $AutoOpen $R1
  ${EndIf}
  StrCpy $FullScreen "0"
  ClearErrors
  ${GetOptions} $R0 "/TELACHEIA=" $R1
  ${IfNot} ${Errors}
    StrCpy $FullScreen $R1
  ${EndIf}
FunctionEnd

Section "Vision IA Cliente" SecMain
  SectionIn RO
  SetRegView 64
  SetShellVarContext all

  ; Fecha o programa se estiver aberto (atualização)
  nsExec::Exec 'taskkill /F /IM ${EXE}'
  Pop $0

  SetOutPath "$INSTDIR"
  File "${STAGE}\${EXE}"
  File "${STAGE}\vision-ia.ico"
  File "${STAGE}\LICENCAS.txt"
  File "${STAGE}\MANIFESTO.txt"
  File "${STAGE}\arquivos.sha256"
  ; Janela própria do programa (Microsoft WebView2)
  File "${STAGE}\Microsoft.Web.WebView2.Core.dll"
  File "${STAGE}\Microsoft.Web.WebView2.WinForms.dll"
  File "${STAGE}\WebView2Loader.dll"
!ifdef WV2BOOT
  ; WebView2 Runtime: o Windows 11 já tem; nos outros sem ele, instala (precisa de internet). No Windows 8, 8.1 e
  ; Server 2012 a Microsoft entrega a versão 109, a última para eles.
  ; Sem ele o programa continua funcionando, abrindo no Edge/Chrome.
  ReadRegStr $0 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    ReadRegStr $0 HKCU "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
  ${EndIf}
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    DetailPrint "Instalando o Microsoft WebView2 Runtime…"
    InitPluginsDir
    File "/oname=$PLUGINSDIR\MicrosoftEdgeWebview2Setup.exe" "${STAGE}\MicrosoftEdgeWebview2Setup.exe"
    nsExec::Exec '"$PLUGINSDIR\MicrosoftEdgeWebview2Setup.exe" /silent /install'
    Pop $0
  ${EndIf}
!endif

  ; Servidor informado na instalação silenciosa: lista inicial para todos os usuários deste computador
  ${If} $Server != ""
    ClearErrors
    ${WordFind} "$Server" ":" "E+1" $1
    ${If} ${Errors}
      StrCpy $1 $Server
      StrCpy $2 "37080"
    ${Else}
      ${WordFind} "$Server" ":" "+2" $2
    ${EndIf}
    FileOpen $0 "$INSTDIR\servidores-padrao.txt" w
    FileWrite $0 "# nome$\tendereco$\tporta$\tabrir ao iniciar$\tcodigo$\r$\n"
    FileWrite $0 "$\t$1$\t$2$\t$AutoOpen$\t$\r$\n"
    FileClose $0
  ${EndIf}

  CreateDirectory "$SMPROGRAMS\${APP}"
  CreateShortcut "$SMPROGRAMS\${APP}\${APP}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\vision-ia.ico" 0 SW_SHOWNORMAL "" "Conectar aos servidores Vision IA"
  ; Lista de servidores (adicionar, editar, remover): com a estação configurada, o atalho principal abre direto o monitoramento
  CreateShortcut "$SMPROGRAMS\${APP}\Servidores do ${APP}.lnk" "$INSTDIR\${EXE}" "--servidores" "$INSTDIR\vision-ia.ico" 0 SW_SHOWNORMAL "" "Adicionar, editar e remover servidores Vision IA"
  CreateShortcut "$SMPROGRAMS\${APP}\Desinstalar ${APP}.lnk" "$INSTDIR\Desinstalar.exe"
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\vision-ia.ico" 0 SW_SHOWNORMAL "" "Conectar aos servidores Vision IA"

  ; Abrir ao entrar no Windows (todos os usuários) quando pedido na instalação silenciosa
  ${If} $AutoOpen == "1"
    CreateShortcut "$SMSTARTUP\${APP}.lnk" "$INSTDIR\${EXE}" "--auto" "$INSTDIR\vision-ia.ico"
  ${EndIf}
  ${If} $FullScreen == "1"
    FileOpen $0 "$INSTDIR\tela-cheia-padrao.txt" w
    FileWrite $0 "telacheia=1$\r$\n"
    FileClose $0
  ${EndIf}

  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "Publisher" "Vision IA"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\vision-ia.ico"
  WriteRegStr HKLM "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegStr HKLM "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Desinstalar.exe" /S'
  WriteRegDWORD HKLM "${UNINST_KEY}" "EstimatedSize" 200
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Function OpenApp
  ; Abre pelo Explorer para o programa não rodar como administrador
  Exec '"$WINDIR\explorer.exe" "$INSTDIR\${EXE}"'
FunctionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext all
  nsExec::Exec 'taskkill /F /IM ${EXE}'
  Pop $0
  RMDir /r "$SMPROGRAMS\${APP}"
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMSTARTUP\${APP}.lnk"
  ; Remove o "abrir ao entrar no Windows" do usuário atual
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP}"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "${UNINST_KEY}"

  ; Dados de quem está desinstalando (os de outros usuários do Windows ficam)
  SetShellVarContext current
  ${If} ${FileExists} "$APPDATA\${APP}\*.*"
  ${OrIf} ${FileExists} "$LOCALAPPDATA\${APP}\*.*"
    MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Apagar também a lista de servidores, as preferências e o acesso salvo deste usuário do Windows?$\r$\n$\r$\nEscolha Não para manter e reaproveitar numa nova instalação." /SD IDNO IDNO keep
      RMDir /r "$APPDATA\${APP}"
      RMDir /r "$LOCALAPPDATA\${APP}"
    keep:
  ${EndIf}
SectionEnd
