; Instalador da Central de Infraestrutura do Vision IA para Windows 8.1/10/11 e Windows Server 2012 R2 ou mais novo (64 bits)
; Gerado por installer/build_central.sh. Defina VERSION e STAGE ao chamar o makensis.
;
; Instala o programa em "Arquivos de Programas\Vision IA Central", os dados (banco PostgreSQL próprio, autoridade
; certificadora dos servidores, logs) em "ProgramData\Vision IA Central" e o Serviço do Windows "Vision IA Central".
; Atualizar por cima mantém banco, certificados e configuração.
;
; Instalação silenciosa:
;   VisionIA-Central-Setup.exe /S [/PORTA=37500] [/PORTAGRPC=37501] [/ENDERECO=central.empresa.local]
;                                 [/FIREWALL=todas|privadas|nao]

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
  !define OUTFILE "VisionIA-Central-Setup-${VERSION}.exe"
!endif

!define APP "Vision IA Central"
!define PRODUCT "Vision IA Central de Infraestrutura"
!define PS '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass'
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\VisionIA-Central"
!define PORTA_PADRAO "37500"
!define PORTA_GRPC_PADRAO "37501"
!define PORTA_BANCO_PADRAO "37502"

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"

Name "${PRODUCT}"
OutFile "${OUTFILE}"

; Usados antes da cópia dos arquivos (escolha das portas): ficam no começo do pacote compactado
ReserveFile "${STAGE}\scripts\porta_livre.ps1"
ReserveFile /plugin nsExec.dll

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
VIAddVersionKey "FileDescription" "Instalador da ${PRODUCT}"
VIAddVersionKey "LegalCopyright" "Vision IA"

!define MUI_ICON "${STAGE}\vision-ia.ico"
!define MUI_UNICON "${STAGE}\vision-ia.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalação da ${APP}"
!define MUI_WELCOMEPAGE_TEXT "Este assistente vai instalar a ${PRODUCT} ${VERSION}.$\r$\n$\r$\nA Central acompanha os servidores do Vision IA de vários locais num só lugar: situação, recursos, alertas e versões. Ela roda como serviço do Windows e tem o próprio banco de dados (PostgreSQL), que só aceita conexões deste computador.$\r$\n$\r$\nImagens e gravações continuam nos servidores de cada local.$\r$\n$\r$\nSe a Central já estiver instalada, ela será atualizada mantendo banco, certificados e configuração.$\r$\n$\r$\nClique em Avançar para continuar."
!define MUI_FINISHPAGE_TITLE "${APP} instalada"
!define MUI_FINISHPAGE_TEXT_LARGE
!define MUI_FINISHPAGE_TEXT "$FinishNote"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Abrir a Central no navegador"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApp
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Mostrar a senha inicial do usuário admin"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION ShowPassword

Var Port
Var GrpcPort
Var DbPort
Var PortGiven
Var GrpcGiven
Var Address
Var Firewall
Var DataDir
Var Upgrade
Var FinishNote
Var hPort
Var hGrpc
Var hAddr

!insertmacro MUI_PAGE_WELCOME
Page custom JaInstaladoPage JaInstaladoPageLeave
!insertmacro MUI_PAGE_LICENSE "${STAGE}\LICENCAS.txt"
!insertmacro MUI_PAGE_DIRECTORY
Page custom ConfigPage ConfigPageLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "PortugueseBR"

!define PRODUTO_PAGINA "${APP}"
!define JA_MANTEM "Mantém o banco de dados, os certificados e os servidores registrados."
!include /CHARSET=UTF8 "${COMUM}/ja_instalado.nsh"

; ------------------------------------------------------------------ verificações
Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "A ${APP} requer Windows de 64 bits."
    Abort
  ${EndIf}
  ; O Python embutido e a IA funcionam do Windows 8.1 / Server 2012 R2 em diante (montagem: windows_antigo.py)
  ${IfNot} ${AtLeastWin8.1}
    MessageBox MB_ICONSTOP "A ${APP} requer Windows 8.1, 10 ou 11, ou Windows Server 2012 R2 ou mais novo (64 bits)." /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    ; Biblioteca C da Microsoft: já vem no Windows 10; no 8.1 e no 2012 R2 chega pelo Windows Update
    ${IfNot} ${FileExists} "$SYSDIR\ucrtbase.dll"
      MessageBox MB_ICONSTOP "Falta neste Windows a atualização KB2999226 da Microsoft (Universal C Runtime).$\r$\n$\r$\nInstale-a pelo Windows Update, ou baixe no site da Microsoft, e abra este instalador de novo." /SD IDOK
      Abort
    ${EndIf}
    MessageBox MB_ICONINFORMATION|MB_OKCANCEL "Este Windows não recebe mais atualizações de segurança da Microsoft.$\r$\n$\r$\nA ${APP} pode ser instalada, mas prefira o Windows 10 ou 11, ou o Server 2016 ou mais novo, quando puder." /SD IDOK IDOK +2
      Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  StrCpy $DataDir "$APPDATA\${APP}"
  StrCpy $Port "${PORTA_PADRAO}"
  StrCpy $GrpcPort "${PORTA_GRPC_PADRAO}"
  StrCpy $DbPort "${PORTA_BANCO_PADRAO}"
  StrCpy $PortGiven "0"
  StrCpy $GrpcGiven "0"
  StrCpy $Firewall ""
  StrCpy $Upgrade "0"
  ReadEnvStr $Address COMPUTERNAME
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/PORTA=" $R2
  ${IfNot} ${Errors}
    StrCpy $Port $R2
    StrCpy $PortGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/PORTAGRPC=" $R2
  ${IfNot} ${Errors}
    StrCpy $GrpcPort $R2
    StrCpy $GrpcGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/ENDERECO=" $R2
  ${IfNot} ${Errors}
    StrCpy $Address $R2
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/FIREWALL=" $R2
  ${IfNot} ${Errors}
    StrCpy $Firewall $R2
  ${EndIf}
  ; Atualização: mantém a configuração existente (as portas que os servidores já usam)
  ${If} ${FileExists} "$DataDir\central.env"
    StrCpy $Upgrade "1"
    ClearErrors
    FileOpen $0 "$DataDir\central.env" r
    loop:
      FileRead $0 $1
      IfErrors done
      StrCpy $2 $1 23
      ${If} $2 == "VISIONIA_CENTRAL_PORTA="
        StrCpy $R9 $1 5 23
        Call TrimValue
        StrCpy $Port $R9
      ${EndIf}
      StrCpy $2 $1 28
      ${If} $2 == "VISIONIA_CENTRAL_PORTA_GRPC="
        StrCpy $R9 $1 5 28
        Call TrimValue
        StrCpy $GrpcPort $R9
      ${EndIf}
      Goto loop
    done:
    FileClose $0
  ${Else}
    Call PickPorts
  ${EndIf}
FunctionEnd

Function TrimValue
  ; remove quebras de linha e espaços do valor lido ($R9)
  StrCpy $3 0
  StrCpy $4 ""
  trim_loop:
    StrCpy $5 $R9 1 $3
    StrCmp $5 "" trim_done
    StrCmp $5 "$\r" trim_done
    StrCmp $5 "$\n" trim_done
    StrCmp $5 " " trim_done
    StrCpy $4 "$4$5"
    IntOp $3 $3 + 1
    Goto trim_loop
  trim_done:
  StrCpy $R9 $4
FunctionEnd

; Primeira porta livre a partir de $R7, evitando a $R8 (0 = nenhuma a evitar). Devolve em $R9 ("" se não achou)
Function FreePort
  StrCpy $R9 ""
  ${DisableX64FSRedirection}
  nsExec::ExecToStack '${PS} -File "$PLUGINSDIR\porta_livre.ps1" -Inicio $R7 -Evitar $R8'
  Pop $1
  Pop $2
  ${EnableX64FSRedirection}
  ${If} $1 > 0
  ${AndIf} $1 < 65536
    StrCpy $R9 $1
  ${EndIf}
FunctionEnd

; Instalação nova: as portas próprias da Central, ou as seguintes livres se outro programa já usa alguma
Function PickPorts
  InitPluginsDir
  File "/oname=$PLUGINSDIR\porta_livre.ps1" "${STAGE}\scripts\porta_livre.ps1"
  ${If} $PortGiven == "0"
    StrCpy $R7 "${PORTA_PADRAO}"
    StrCpy $R8 "0"
    Call FreePort
    ${If} $R9 != ""
      StrCpy $Port $R9
    ${EndIf}
  ${EndIf}
  ${If} $GrpcGiven == "0"
    StrCpy $R7 "${PORTA_GRPC_PADRAO}"
    StrCpy $R8 $Port
    Call FreePort
    ${If} $R9 != ""
      StrCpy $GrpcPort $R9
    ${EndIf}
  ${EndIf}
FunctionEnd

; Porta do banco (só 127.0.0.1): a própria, ou a seguinte livre que não seja nenhuma das outras duas
Function PickDbPort
  StrCpy $R7 "${PORTA_BANCO_PADRAO}"
  pick_db:
  StrCpy $R8 $Port
  Call FreePort
  ${If} $R9 == ""
    Return
  ${EndIf}
  ${If} $R9 == $GrpcPort
    IntOp $R7 $R9 + 1
    Goto pick_db
  ${EndIf}
  StrCpy $DbPort $R9
FunctionEnd

; ------------------------------------------------------------------ página de configuração
Function ConfigPage
  ${If} $Upgrade == "1"
    Abort  ; atualização: pula a página
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "Configuração inicial" "Portas e endereço da Central"
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 24u "O instalador já escolheu portas livres e vai liberá-las no Firewall do Windows; altere só se precisar."
  Pop $0
  ${NSD_CreateLabel} 0 28u 55% 12u "Porta da interface (navegador, HTTPS):"
  Pop $0
  ${NSD_CreateNumber} 58% 26u 20% 12u "$Port"
  Pop $hPort
  ${NSD_CreateLabel} 0 46u 55% 12u "Porta dos servidores (canal seguro):"
  Pop $0
  ${NSD_CreateNumber} 58% 44u 20% 12u "$GrpcPort"
  Pop $hGrpc
  ${NSD_CreateLabel} 0 68u 100% 20u "Endereço desta Central (nome ou IP pelo qual os servidores dos outros locais chegam a este computador; pode ser trocado depois na Central):"
  Pop $0
  ${NSD_CreateText} 0 92u 78% 12u "$Address"
  Pop $hAddr
  ${NSD_SetFocus} $hAddr
  nsDialogs::Show
FunctionEnd

Function ConfigPageLeave
  ${NSD_GetText} $hPort $Port
  ${NSD_GetText} $hGrpc $GrpcPort
  ${NSD_GetText} $hAddr $Address
  ${If} $Port < 1
  ${OrIf} $Port > 65535
  ${OrIf} $GrpcPort < 1
  ${OrIf} $GrpcPort > 65535
    MessageBox MB_ICONEXCLAMATION "Informe portas entre 1 e 65535."
    Abort
  ${EndIf}
  ${If} $Port == $GrpcPort
    MessageBox MB_ICONEXCLAMATION "As duas portas precisam ser diferentes."
    Abort
  ${EndIf}
  ${If} $Address == ""
    MessageBox MB_ICONEXCLAMATION "Informe o nome ou o IP deste computador."
    Abort
  ${EndIf}
  ${DisableX64FSRedirection}
  nsExec::ExecToStack '${PS} -Command "foreach ($$p in $Port, $GrpcPort) { if (Get-NetTCPConnection -LocalPort $$p -State Listen -ErrorAction SilentlyContinue) { exit $$p } }; exit 0"'
  Pop $1
  Pop $2
  ${EnableX64FSRedirection}
  ${If} $1 != "0"
    MessageBox MB_ICONEXCLAMATION "A porta $1 já está em uso por outro programa neste computador. Escolha outra."
    Abort
  ${EndIf}
FunctionEnd

; ------------------------------------------------------------------ instalação
Section "Vision IA Central" SecMain
  SectionIn RO
  SetRegView 64
  SetShellVarContext all

  ; Atualização: para o serviço (a Central fecha o banco) antes de substituir os arquivos
  ${If} ${FileExists} "$INSTDIR\scripts\remover_central.ps1"
    DetailPrint "Parando a Central atual…"
    ${DisableX64FSRedirection}
    nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\remover_central.ps1" -InstallDir "$INSTDIR" -DataDir "$DataDir" -KeepFirewall'
    Pop $0
    ${EnableX64FSRedirection}
  ${EndIf}

  SetOutPath "$INSTDIR"
  ; Remove a versão anterior do programa (banco, certificados e configuração ficam em ProgramData)
  RMDir /r "$INSTDIR\central"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\pgsql"
  RMDir /r "$INSTDIR\web"
  File /r "${STAGE}\*.*"

  ; Pasta de dados acessível só para o sistema e administradores (banco, chave da autoridade certificadora)
  CreateDirectory "$DataDir"
  nsExec::ExecToLog 'icacls "$DataDir" /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"'
  Pop $0

  ${If} $Upgrade == "0"
    InitPluginsDir
    File "/oname=$PLUGINSDIR\porta_livre.ps1" "${STAGE}\scripts\porta_livre.ps1"
    Call PickDbPort
    FileOpen $0 "$DataDir\central.env" w
    FileWrite $0 "# Configuracao da Vision IA Central. Reinicie o servico apos alterar.$\r$\n"
    FileWrite $0 "VISIONIA_CENTRAL_PORTA=$Port$\r$\n"
    FileWrite $0 "VISIONIA_CENTRAL_PORTA_GRPC=$GrpcPort$\r$\n"
    FileWrite $0 "VISIONIA_CENTRAL_PG_PORTA=$DbPort$\r$\n"
    FileWrite $0 "VISIONIA_CENTRAL_ENDERECO=$Address$\r$\n"
    FileClose $0
  ${EndIf}

  DetailPrint "Registrando e iniciando a Central (na primeira vez cria o banco; pode levar alguns minutos)…"
  ${DisableX64FSRedirection}
  StrCpy $R8 ""
  ${If} $Firewall != ""
    StrCpy $R8 ' -Firewall "$Firewall"'
  ${EndIf}
  nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\instalar_central.ps1" -InstallDir "$INSTDIR" -DataDir "$DataDir"$R8'
  Pop $0
  nsExec::Exec 'netsh advfirewall firewall show rule name="${APP}"'
  Pop $R6
  ${EnableX64FSRedirection}

  ; Texto da página final em partes ($R1..$R3): o que aconteceu de verdade (senha inicial, firewall)
  StrCpy $R1 "A Central já está em execução. Acesse pelo navegador:$\r$\nhttps://localhost:$Port (neste computador)$\r$\nhttps://<nome ou IP deste computador>:$Port (na rede)$\r$\n$\r$\nO navegador avisa que o certificado não é confiável: o certificado é da própria Central (autoridade dela).$\r$\n$\r$\n"
  StrCpy $R2 ""
  ${If} ${FileExists} "$DataDir\senha-inicial.txt"
    StrCpy $R2 "Usuário: admin. A senha inicial está em:$\r$\n$DataDir\senha-inicial.txt$\r$\n(troque-a no primeiro acesso e apague o arquivo)$\r$\n$\r$\n"
  ${EndIf}
  ${If} $R6 == "0"
    StrCpy $R3 "As portas $Port e $GrpcPort estão liberadas no Firewall do Windows."
  ${ElseIf} $Firewall == "nao"
    StrCpy $R3 "O Firewall do Windows não foi alterado (opção /FIREWALL=nao): libere as portas TCP $Port e $GrpcPort por conta própria."
  ${Else}
    StrCpy $R3 "Atenção: libere as portas TCP $Port e $GrpcPort no firewall deste computador."
  ${EndIf}
  StrCpy $FinishNote "$R1$R2$R3"

  ${If} $0 == "2"
    MessageBox MB_ICONINFORMATION "A Central foi instalada, mas ainda não respondeu (pode estar criando o banco).$\r$\n$\r$\nAguarde alguns minutos e abra a Central. Se não abrir, use o atalho 'Diagnóstico da ${APP}' no menu Iniciar e envie o resultado ao suporte." /SD IDOK
  ${ElseIf} $0 == "3"
    MessageBox MB_ICONEXCLAMATION "Uma das portas da Central ($Port ou $GrpcPort) já está em uso por outro programa.$\r$\n$\r$\nFeche esse programa ou troque a porta em $DataDir\central.env e instale de novo por cima." /SD IDOK
  ${ElseIf} $0 != "0"
    MessageBox MB_ICONEXCLAMATION "Não foi possível registrar o serviço da Central (código $0).$\r$\n$\r$\nO registro do erro está em:$\r$\n$DataDir\logs\instalacao.log" /SD IDOK
  ${EndIf}

  ; Atalhos
  CreateDirectory "$SMPROGRAMS\${APP}"
  WriteINIStr "$INSTDIR\${APP}.url" "InternetShortcut" "URL" "https://localhost:$Port/"
  WriteINIStr "$INSTDIR\${APP}.url" "InternetShortcut" "IconFile" "$INSTDIR\vision-ia.ico"
  WriteINIStr "$INSTDIR\${APP}.url" "InternetShortcut" "IconIndex" "0"
  CopyFiles /SILENT "$INSTDIR\${APP}.url" "$SMPROGRAMS\${APP}\${APP}.url"
  CopyFiles /SILENT "$INSTDIR\${APP}.url" "$DESKTOP\${APP}.url"
  CreateShortcut "$SMPROGRAMS\${APP}\Reiniciar o serviço da ${APP}.lnk" "$INSTDIR\scripts\reiniciar_central.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Nova senha do admin da ${APP}.lnk" "$INSTDIR\scripts\senha_admin_central.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Restaurar backup da ${APP}.lnk" "$INSTDIR\scripts\restaurar_backup_central.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Diagnóstico da ${APP}.lnk" "$INSTDIR\scripts\diagnostico_central.cmd" "" "$INSTDIR\vision-ia.ico"
  CreateShortcut "$SMPROGRAMS\${APP}\Pasta de dados da ${APP}.lnk" "$DataDir"
  CreateShortcut "$SMPROGRAMS\${APP}\Desinstalar ${APP}.lnk" "$INSTDIR\Desinstalar.exe"

  ; Registro em "Aplicativos instalados"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayName" "${PRODUCT}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "Publisher" "Vision IA"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\vision-ia.ico"
  WriteRegStr HKLM "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegStr HKLM "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Desinstalar.exe" /S'
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Function FinishShow
  ; Sem senha inicial (atualização, ou o arquivo já foi apagado): a opção de mostrar não aparece
  ${IfNot} ${FileExists} "$DataDir\senha-inicial.txt"
    SendMessage $mui.FinishPage.ShowReadme ${BM_SETCHECK} ${BST_UNCHECKED} 0
    ShowWindow $mui.FinishPage.ShowReadme ${SW_HIDE}
  ${EndIf}
FunctionEnd

Function OpenApp
  ExecShell "open" "https://localhost:$Port/"
FunctionEnd

Function ShowPassword
  ; O arquivo é só de administradores: abre pelo próprio instalador (que roda como administrador)
  Exec '"$WINDIR\notepad.exe" "$DataDir\senha-inicial.txt"'
FunctionEnd

; ------------------------------------------------------------------ desinstalação
Section "Uninstall"
  SetRegView 64
  SetShellVarContext all
  StrCpy $DataDir "$APPDATA\${APP}"

  ${DisableX64FSRedirection}
  nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\remover_central.ps1" -InstallDir "$INSTDIR" -DataDir "$DataDir"'
  Pop $0
  ${EnableX64FSRedirection}

  RMDir /r "$SMPROGRAMS\${APP}"
  Delete "$DESKTOP\${APP}.url"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKLM "${UNINST_KEY}"

  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Apagar também o banco de dados, os certificados e a configuração da Central?$\r$\n($DataDir)$\r$\n$\r$\nSe apagar, todos os servidores precisarão ser registrados de novo numa nova instalação. Escolha Não para manter e reaproveitar." /SD IDNO IDNO keep
    RMDir /r "$DataDir"
  keep:
SectionEnd
