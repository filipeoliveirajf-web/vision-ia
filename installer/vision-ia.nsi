; Instalador do Vision IA Servidor para Windows 10/11 (64 bits)
; (mesma pasta, serviço e registro das versões anteriores: atualiza sem perder câmeras e gravações)
; Gerado por installer/build_windows.sh. Defina VERSION e STAGE ao chamar o makensis.

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 64

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!ifndef STAGE
  !error "Defina STAGE (pasta com os arquivos montados)"
!endif
!ifndef OUTFILE
  !define OUTFILE "VisionIA-Servidor-Setup-${VERSION}.exe"
!endif

!define APP "Vision IA"
!define PRODUCT "Vision IA Servidor"
!define PS '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass'
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\VisionIA"

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"

Name "${PRODUCT}"
OutFile "${OUTFILE}"

; Assinatura do desinstalador (installer/assinar.sh, só com o certificado da empresa: -DASSINAR=...)
!ifdef ASSINAR
  !uninstfinalize '"${ASSINAR}" "%1"' = 0
!endif
InstallDir "$PROGRAMFILES64\${APP}"
InstallDirRegKey HKLM "${UNINST_KEY}" "InstallLocation"
RequestExecutionLevel admin
BrandingText "${PRODUCT} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "Instalador do ${PRODUCT}"
VIAddVersionKey "LegalCopyright" "${APP}"

!define MUI_ICON "${STAGE}\vision-ia.ico"
!define MUI_UNICON "${STAGE}\vision-ia.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalação do ${PRODUCT}"
!define MUI_WELCOMEPAGE_TEXT "Este assistente vai instalar o ${PRODUCT} ${VERSION} no computador que vai gravar e analisar as câmeras (cerca virtual, contagem, placas e reconhecimento facial).$\r$\n$\r$\nO servidor roda como serviço: inicia junto com o Windows, mesmo sem ninguém conectado. Nos computadores dos operadores, instale o Vision IA Cliente.$\r$\n$\r$\nSe já houver uma versão do Vision IA neste computador, ela será atualizada mantendo câmeras, usuários e gravações.$\r$\n$\r$\nClique em Avançar para continuar."
!define MUI_FINISHPAGE_TITLE "${PRODUCT} instalado"
!define MUI_FINISHPAGE_TEXT "O serviço já está em execução.$\r$\n$\r$\nNeste computador, use o atalho Vision IA na Área de Trabalho.$\r$\n$\r$\nNos computadores dos operadores, instale o Vision IA Cliente e clique em $\"Procurar na rede$\" (ou informe o IP deste computador e a porta $Port).$\r$\n$\r$\nUsuário: admin"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o ${APP} agora"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApp

Var Port
Var Password
Var DataDir
Var Upgrade
Var hPort
Var hPass
Var hPass2
Var AutoOpen   ; "" = não abrir; "normal"; "telacheia"
Var hAuto
Var hFull

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${STAGE}\LICENCAS.txt"
!insertmacro MUI_PAGE_DIRECTORY
Page custom ConfigPage ConfigPageLeave
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "PortugueseBR"

; ------------------------------------------------------------------ verificações
Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "O ${APP} requer Windows de 64 bits."
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "O ${APP} requer Windows 10 ou 11."
    Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  StrCpy $DataDir "$APPDATA\${APP}"
  StrCpy $Port "8080"
  StrCpy $Upgrade "0"
  ; Instalação silenciosa: VisionIA-Setup.exe /S /PASSWORD=senha /PORT=8080
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/PASSWORD=" $R1
  ${IfNot} ${Errors}
    StrCpy $Password $R1
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/PORT=" $R2
  ${IfNot} ${Errors}
    StrCpy $Port $R2
  ${EndIf}
  ; Abrir ao iniciar o Windows: /AUTOABRIR=normal ou /AUTOABRIR=telacheia
  StrCpy $AutoOpen ""
  ClearErrors
  ${GetOptions} $R0 "/AUTOABRIR=" $R3
  ${IfNot} ${Errors}
    StrCpy $AutoOpen $R3
  ${EndIf}
  ; Atualização: mantém a configuração existente
  ${If} ${FileExists} "$DataDir\vision-ia.env"
    StrCpy $Upgrade "1"
    ClearErrors
    FileOpen $0 "$DataDir\vision-ia.env" r
    loop:
      FileRead $0 $1
      IfErrors done
      StrCpy $2 $1 9
      ${If} $2 == "VMS_PORT="
        StrCpy $Port $1 5 9
        Call TrimPort
      ${EndIf}
      Goto loop
    done:
    FileClose $0
  ${EndIf}
FunctionEnd

Function TrimPort
  ; remove quebras de linha do valor lido
  StrCpy $3 0
  StrCpy $4 ""
  trim_loop:
    StrCpy $5 $Port 1 $3
    StrCmp $5 "" trim_done
    StrCmp $5 "$\r" trim_done
    StrCmp $5 "$\n" trim_done
    StrCpy $4 "$4$5"
    IntOp $3 $3 + 1
    Goto trim_loop
  trim_done:
  StrCpy $Port $4
FunctionEnd

; ------------------------------------------------------------------ página de configuração
Function ConfigPage
  ${If} $Upgrade == "1"
    Abort  ; atualização: pula a página
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "Configuração inicial" "Porta de acesso e senha do administrador"
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 24u "O ${APP} será acessado pelo navegador nesta porta. Mantenha 8080 se não souber qual usar."
  Pop $0
  ${NSD_CreateLabel} 0 28u 40% 12u "Porta:"
  Pop $0
  ${NSD_CreateNumber} 40% 26u 25% 12u "$Port"
  Pop $hPort
  ${NSD_CreateLabel} 0 50u 100% 12u "Senha do usuário admin (mínimo 8 caracteres):"
  Pop $0
  ${NSD_CreatePassword} 0 64u 60% 12u ""
  Pop $hPass
  ${NSD_CreateLabel} 0 82u 100% 12u "Repita a senha:"
  Pop $0
  ${NSD_CreatePassword} 0 96u 60% 12u ""
  Pop $hPass2
  ${NSD_CreateCheckbox} 0 116u 100% 12u "Abrir o ${APP} automaticamente ao entrar no Windows"
  Pop $hAuto
  ${NSD_CreateCheckbox} 12u 130u 90% 12u "Em tela cheia (monitor de vigilância)"
  Pop $hFull
  ${NSD_SetFocus} $hPass
  nsDialogs::Show
FunctionEnd

Function ConfigPageLeave
  ${NSD_GetText} $hPort $Port
  ${NSD_GetText} $hPass $Password
  ${NSD_GetText} $hPass2 $0
  StrCpy $AutoOpen ""
  ${NSD_GetState} $hAuto $3
  ${If} $3 == ${BST_CHECKED}
    StrCpy $AutoOpen "normal"
    ${NSD_GetState} $hFull $3
    ${If} $3 == ${BST_CHECKED}
      StrCpy $AutoOpen "telacheia"
    ${EndIf}
  ${EndIf}
  ${If} $Port < 1
  ${OrIf} $Port > 65535
    MessageBox MB_ICONEXCLAMATION "Informe uma porta entre 1 e 65535."
    Abort
  ${EndIf}
  StrLen $1 $Password
  ${If} $1 < 8
    MessageBox MB_ICONEXCLAMATION "A senha precisa ter pelo menos 8 caracteres."
    Abort
  ${EndIf}
  ${If} $Password != $0
    MessageBox MB_ICONEXCLAMATION "As senhas não conferem."
    Abort
  ${EndIf}
  ${DisableX64FSRedirection}
  nsExec::ExecToStack '${PS} -Command "if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { exit 9 }"'
  Pop $1
  Pop $2
  ${EnableX64FSRedirection}
  ${If} $1 == "9"
    MessageBox MB_ICONEXCLAMATION "A porta $Port já está em uso por outro programa neste computador. Escolha outra (por exemplo 8090)."
    Abort
  ${EndIf}
FunctionEnd

; ------------------------------------------------------------------ instalação
Section "Vision IA" SecMain
  SectionIn RO
  SetRegView 64
  SetShellVarContext all

  ; Atualização: para o serviço antes de substituir os arquivos
  ${If} ${FileExists} "$INSTDIR\scripts\remover_servico.ps1"
    DetailPrint "Parando o serviço atual…"
    ${DisableX64FSRedirection}
    nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\remover_servico.ps1" -InstallDir "$INSTDIR" -KeepFirewall'
    Pop $0
    ${EnableX64FSRedirection}
  ${EndIf}

  ; Fecha as janelas do programa deste servidor (para poder substituir os arquivos)
  ${If} ${FileExists} "$INSTDIR\programa\VisionIA-Cliente.exe"
    nsExec::Exec `${PS} -Command "Get-Process VisionIA-Cliente -ErrorAction SilentlyContinue | Where-Object { $$_.Path -like '$INSTDIR\programa\*' } | Stop-Process -Force"`
    Pop $0
  ${EndIf}

  SetOutPath "$INSTDIR"
  ; Remove a versão anterior do programa (dados e gravações ficam em ProgramData)
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\web"
  RMDir /r "$INSTDIR\ffmpeg"   ; DLLs de outra versão do FFmpeg não podem sobrar
  File /r "${STAGE}\*.*"

  ; Janela própria do programa: precisa do Microsoft WebView2 Runtime (o Windows 11 já vem com ele)
  ${If} ${FileExists} "$INSTDIR\programa\MicrosoftEdgeWebview2Setup.exe"
    ReadRegStr $0 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" "pv"
    ${If} $0 == ""
    ${OrIf} $0 == "0.0.0.0"
      DetailPrint "Instalando o Microsoft WebView2 Runtime…"
      nsExec::Exec '"$INSTDIR\programa\MicrosoftEdgeWebview2Setup.exe" /silent /install'
      Pop $0
    ${EndIf}
  ${EndIf}

  ; Pasta de dados acessível só para o sistema e administradores (há gravações e biometria)
  CreateDirectory "$DataDir"
  nsExec::ExecToLog 'icacls "$DataDir" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"'
  Pop $0

  ${If} $Upgrade == "0"
    FileOpen $0 "$DataDir\vision-ia.env" w
    FileWrite $0 "# Configuracao do Vision IA. Reinicie o servico apos alterar.$\r$\n"
    FileWrite $0 "VMS_APP_NAME=${APP}$\r$\n"
    FileWrite $0 "VMS_DATA_DIR=$DataDir$\r$\n"
    FileWrite $0 "VMS_PORT=$Port$\r$\n"
    FileWrite $0 "VMS_RETENTION_DAYS=15$\r$\n"
    FileWrite $0 "VMS_MAX_STORAGE_GB=0$\r$\n"
    FileWrite $0 "VMS_ADMIN_USER=admin$\r$\n"
    FileWrite $0 "VMS_ADMIN_PASSWORD=$Password$\r$\n"
    FileClose $0
  ${EndIf}

  DetailPrint "Registrando e iniciando o serviço (pode levar até 2 minutos)…"
  ${DisableX64FSRedirection}
  nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\instalar_servico.ps1" -InstallDir "$INSTDIR" -DataDir "$DataDir" -Port $Port'
  Pop $0
  ${EnableX64FSRedirection}
  ${If} $0 == "2"
    MessageBox MB_ICONINFORMATION "O serviço foi instalado, mas ainda não respondeu (pode estar carregando).$\r$\n$\r$\nAguarde 1 minuto e abra o ${APP}. Se não abrir, use o atalho 'Diagnóstico do ${APP}' no menu Iniciar e envie o resultado ao suporte." /SD IDOK
  ${ElseIf} $0 == "3"
    MessageBox MB_ICONEXCLAMATION "A porta $Port já está em uso por outro programa.$\r$\n$\r$\nDesinstale e instale de novo escolhendo outra porta (por exemplo 8090)." /SD IDOK
  ${ElseIf} $0 != "0"
    MessageBox MB_ICONEXCLAMATION "Não foi possível registrar o serviço (código $0).$\r$\n$\r$\nO registro do erro está em:$\r$\n$DataDir\logs\instalacao.log$\r$\n$\r$\nVocê pode usar o atalho 'Iniciar ${APP} manualmente' no menu Iniciar enquanto isso." /SD IDOK
  ${EndIf}

  ; Atalhos
  ; O Vision IA abre numa janela própria (Edge/Chrome em modo aplicativo)
  Delete "$INSTDIR\Abrir Vision IA.url"
  CreateDirectory "$SMPROGRAMS\${APP}"
  CreateShortcut "$SMPROGRAMS\${APP}\${APP}.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\abrir_vision_ia.py" --port $Port' "$INSTDIR\vision-ia.ico" 0 SW_SHOWNORMAL "" "Monitoramento de câmeras"
  CreateShortcut "$SMPROGRAMS\${APP}\${APP} - tela cheia.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\abrir_vision_ia.py" --port $Port --tela-cheia' "$INSTDIR\vision-ia.ico" 0 SW_SHOWNORMAL "" "Monitor de vigilância em tela cheia"
  CreateShortcut "$SMPROGRAMS\${APP}\Pasta de dados e gravações.lnk" "$DataDir"
  CreateShortcut "$SMPROGRAMS\${APP}\Reiniciar serviço do ${APP}.lnk" "$INSTDIR\scripts\reiniciar_servico.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Iniciar ${APP} manualmente.lnk" "$INSTDIR\scripts\iniciar_manual.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Diagnóstico do ${APP}.lnk" "$INSTDIR\scripts\diagnostico.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Restaurar backup do ${APP}.lnk" "$INSTDIR\scripts\restaurar_backup.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Redefinir senha de usuário do ${APP}.lnk" "$INSTDIR\scripts\redefinir_senha.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Desinstalar ${APP}.lnk" "$INSTDIR\Desinstalar.exe"
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\abrir_vision_ia.py" --port $Port' "$INSTDIR\vision-ia.ico" 0 SW_SHOWNORMAL "" "Monitoramento de câmeras"

  ; Abrir ao iniciar o Windows (pasta Inicializar de todos os usuários)
  ${If} $AutoOpen == "normal"
    CreateShortcut "$SMSTARTUP\${APP}.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\abrir_vision_ia.py" --port $Port --aguardar 120' "$INSTDIR\vision-ia.ico"
    FileOpen $0 "$DataDir\autostart.json" w
    FileWrite $0 '{"fullscreen": false}'
    FileClose $0
  ${ElseIf} $AutoOpen == "telacheia"
    CreateShortcut "$SMSTARTUP\${APP}.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\abrir_vision_ia.py" --port $Port --aguardar 120 --tela-cheia' "$INSTDIR\vision-ia.ico"
    FileOpen $0 "$DataDir\autostart.json" w
    FileWrite $0 '{"fullscreen": true}'
    FileClose $0
  ${EndIf}

  ; Registro em "Aplicativos instalados"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayName" "${PRODUCT}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "Publisher" "${APP}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\vision-ia.ico"
  WriteRegStr HKLM "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Function OpenApp
  ; Aguarda o servidor subir (carregamento dos modelos) e abre o navegador
  ; Abre pelo atalho via Explorer, para a janela não rodar como administrador
  Exec '"$WINDIR\explorer.exe" "$SMPROGRAMS\${APP}\${APP}.lnk"' 
FunctionEnd

; ------------------------------------------------------------------ desinstalação
Section "Uninstall"
  SetRegView 64
  SetShellVarContext all
  StrCpy $DataDir "$APPDATA\${APP}"

  ${DisableX64FSRedirection}
  nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\remover_servico.ps1" -InstallDir "$INSTDIR"'
  Pop $0
  ${EnableX64FSRedirection}

  RMDir /r "$SMPROGRAMS\${APP}"
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMSTARTUP\${APP}.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "${UNINST_KEY}"

  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Apagar também as gravações, eventos, cadastros e configurações?$\r$\n($DataDir)$\r$\n$\r$\nEscolha Não para manter os dados e reaproveitá-los numa nova instalação." /SD IDNO IDNO keep
    RMDir /r "$DataDir"
  keep:
SectionEnd
