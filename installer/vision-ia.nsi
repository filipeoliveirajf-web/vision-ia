; Instalador do Vision IA Servidor para Windows 8.1/10/11 e Windows Server 2012 R2 ou mais novo (64 bits)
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
; Portas próprias do Vision IA nas instalações novas (as comuns 8080/8443 costumam estar em uso por outros
; programas). Ocupada, o instalador escolhe a seguinte livre. Atualizações mantêm as portas já configuradas.
!define PORTA_PADRAO "37080"
!define PORTA_HTTPS_PADRAO "37443"

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"

Name "${PRODUCT}"
OutFile "${OUTFILE}"

; Usados antes da cópia dos arquivos (escolha da porta): ficam no começo do pacote compactado
ReserveFile "${STAGE}\scripts\porta_livre.ps1"
ReserveFile "${STAGE}\scripts\verificar_requisitos.ps1"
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
VIAddVersionKey "FileDescription" "Instalador do ${PRODUCT}"
VIAddVersionKey "LegalCopyright" "${APP}"

!define MUI_ICON "${STAGE}\vision-ia.ico"
!define MUI_UNICON "${STAGE}\vision-ia.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalação do ${PRODUCT}"
!define MUI_WELCOMEPAGE_TEXT "Este assistente vai instalar o ${PRODUCT} ${VERSION} no computador que vai gravar e analisar as câmeras (cerca virtual, contagem, placas e reconhecimento facial).$\r$\n$\r$\nCom vários servidores, cada um pode ter só parte das funções: vídeo e gravação num, IA em outro (próximas telas).$\r$\n$\r$\nO servidor roda como serviço: inicia junto com o Windows, mesmo sem ninguém conectado. Nos computadores dos operadores, instale o Vision IA Cliente.$\r$\n$\r$\nSe já houver uma versão do Vision IA neste computador, ela será atualizada mantendo câmeras, usuários e gravações.$\r$\n$\r$\nClique em Avançar para continuar."
!define MUI_FINISHPAGE_TITLE "${PRODUCT} instalado"
!define MUI_FINISHPAGE_TEXT_LARGE   ; a página final também diz a porta e a situação do firewall
!define MUI_FINISHPAGE_TEXT "O serviço já está em execução.$\r$\n$\r$\nNeste computador, use o atalho Vision IA na Área de Trabalho.$\r$\n$\r$\nNos computadores dos operadores, instale o Vision IA Cliente e clique em $\"Procurar na rede$\" (ou informe o IP deste computador e a porta $Port).$\r$\n$\r$\n$FwNote$FnNote$\r$\n$\r$\nUsuário: admin"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o ${APP} agora"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApp

Var Port
Var HttpsPort
Var PortGiven    ; "1" = /PORT= informada
Var HttpsGiven   ; "1" = /HTTPSPORT= informada
Var Firewall     ; /FIREWALL=todas|privadas|nao ("" = a opção gravada, ou todas)
Var FwNote       ; frase da página final sobre o firewall
Var FnNote       ; frase da página final sobre as funções (servidor de vídeo ou de IA)
Var Password
Var DataDir
Var Upgrade
Var hPort
Var hPass
Var hPass2
Var AutoOpen   ; "" = não abrir; "normal"; "telacheia"
Var hAuto
Var hFull
Var Funcoes    ; completo | video | ia ("" = atualização sem escolha: mantém as funções atuais)
Var IaRemota   ; servidor de vídeo: endereço do servidor de IA (pode ficar para depois, no painel)
Var IaPorta    ; servidor de IA: porta da IA pela rede
Var hComp1
Var hComp2
Var hComp3
Var hIaEnd

!insertmacro MUI_PAGE_WELCOME
Page custom JaInstaladoPage JaInstaladoPageLeave
!insertmacro MUI_PAGE_LICENSE "${STAGE}\LICENCAS.txt"
!insertmacro MUI_PAGE_DIRECTORY
Page custom ComponentesPage ComponentesPageLeave
Page custom ConfigPage ConfigPageLeave
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "PortugueseBR"

!define PRODUTO_PAGINA "${PRODUCT}"
!define JA_MANTEM "Mantém câmeras, usuários, gravações e configurações."
!include /CHARSET=UTF8 "${COMUM}/ja_instalado.nsh"

; ------------------------------------------------------------------ verificações
Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "O ${APP} requer Windows de 64 bits."
    Abort
  ${EndIf}
  ; O Python embutido e a IA funcionam do Windows 8.1 / Server 2012 R2 em diante (montagem: windows_antigo.py)
  ${IfNot} ${AtLeastWin8.1}
    MessageBox MB_ICONSTOP "O ${APP} requer Windows 8.1, 10 ou 11, ou Windows Server 2012 R2 ou mais novo (64 bits)." /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    ; Biblioteca C da Microsoft: já vem no Windows 10; no 8.1 e no 2012 R2 chega pelo Windows Update
    ${IfNot} ${FileExists} "$SYSDIR\ucrtbase.dll"
      MessageBox MB_ICONSTOP "Falta neste Windows a atualização KB2999226 da Microsoft (Universal C Runtime).$\r$\n$\r$\nInstale-a pelo Windows Update, ou baixe no site da Microsoft, e abra este instalador de novo." /SD IDOK
      Abort
    ${EndIf}
    MessageBox MB_ICONINFORMATION|MB_OKCANCEL "Este Windows não recebe mais atualizações de segurança da Microsoft.$\r$\n$\r$\nO ${APP} pode ser instalado, mas a IA usa só o processador (sem placa de vídeo). Prefira o Windows 10 ou 11, ou o Server 2016 ou mais novo, quando puder." /SD IDOK IDOK +2
      Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  StrCpy $DataDir "$APPDATA\${APP}"
  StrCpy $Port "${PORTA_PADRAO}"
  StrCpy $HttpsPort "${PORTA_HTTPS_PADRAO}"
  StrCpy $PortGiven "0"
  StrCpy $HttpsGiven "0"
  StrCpy $Firewall ""
  StrCpy $FwNote ""
  StrCpy $FnNote ""
  StrCpy $Upgrade "0"
  StrCpy $Funcoes ""
  StrCpy $IaRemota ""
  StrCpy $IaPorta "37510"
  ; Instalação silenciosa: VisionIA-Setup.exe /S /PASSWORD=senha [/PORT=37080] [/HTTPSPORT=37443] [/FIREWALL=todas|privadas|nao]
  ;   [/FUNCOES=completo|video|ia] [/IAREMOTA=endereço:porta] [/IAPORTA=37510]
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
    StrCpy $PortGiven "1"
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/HTTPSPORT=" $R2
  ${IfNot} ${Errors}
    StrCpy $HttpsPort $R2
    StrCpy $HttpsGiven "1"
  ${EndIf}
  ; Firewall do Windows: todas (padrão), privadas (só redes privadas e de domínio) ou nao (não mexer)
  ClearErrors
  ${GetOptions} $R0 "/FIREWALL=" $R2
  ${IfNot} ${Errors}
    StrCpy $Firewall $R2
  ${EndIf}
  ; Funções do servidor (D3): completo (padrão), video (IA em outro servidor) ou ia (servidor de IA)
  ClearErrors
  ${GetOptions} $R0 "/FUNCOES=" $R2
  ${IfNot} ${Errors}
    StrCpy $Funcoes $R2
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/IAREMOTA=" $R2
  ${IfNot} ${Errors}
    StrCpy $IaRemota $R2
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/IAPORTA=" $R2
  ${IfNot} ${Errors}
    StrCpy $IaPorta $R2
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
    ; As portas de quem já usa o sistema não mudam: as estações continuam conectando sem reconfigurar.
    ; Sem a linha no arquivo, valem as que o servidor usa por padrão (8080 e 8443).
    StrCpy $Port "8080"
    StrCpy $HttpsPort "8443"
    ClearErrors
    FileOpen $0 "$DataDir\vision-ia.env" r
    loop:
      FileRead $0 $1
      IfErrors done
      StrCpy $2 $1 9
      ${If} $2 == "VMS_PORT="
        StrCpy $R9 $1 5 9
        Call TrimValue
        StrCpy $Port $R9
      ${EndIf}
      StrCpy $2 $1 15
      ${If} $2 == "VMS_HTTPS_PORT="
        StrCpy $R9 $1 5 15
        Call TrimValue
        StrCpy $HttpsPort $R9
      ${EndIf}
      Goto loop
    done:
    FileClose $0
  ${Else}
    Call PickPort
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

; Instalação nova: a porta própria do Vision IA, ou a seguinte livre se outro programa já usa aquela
Function PickPort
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
FunctionEnd

; ------------------------------------------------------------------ componentes (funções deste servidor)
Function ComponentesPage
  ${If} $Upgrade == "1"
    Abort  ; atualização: mantém as funções (trocam no painel, em Manutenção > Funções deste servidor)
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "Componentes" "O que este computador vai fazer"
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 20u "Numa instalação com vários servidores, cada computador pode ter só parte das funções. Na dúvida, escolha o servidor completo (dá para mudar depois no painel)."
  Pop $0
  ${NSD_CreateRadioButton} 0 24u 100% 12u "Servidor completo: câmeras, gravação e IA neste computador"
  Pop $hComp1
  ${NSD_CreateRadioButton} 0 40u 100% 12u "Servidor de vídeo e gravação, com a IA em outro servidor"
  Pop $hComp2
  ${NSD_CreateLabel} 12u 54u 45% 12u "Endereço do servidor de IA (opcional):"
  Pop $0
  ${NSD_CreateText} 57% 52u 40% 12u "$IaRemota"
  Pop $hIaEnd
  ${NSD_CreateRadioButton} 0 72u 100% 12u "Servidor de IA: atende a IA das câmeras de outros servidores (sem câmeras aqui)"
  Pop $hComp3
  ${NSD_CreateLabel} 0 92u 100% 30u "IA em outro servidor usa a rede local: os dois servidores precisam estar registrados na mesma Central de Infraestrutura, e o servidor de IA autoriza cada servidor de vídeo no painel dele. Antes de instalar, o instalador confere memória, processador e disco para a opção escolhida."
  Pop $0
  ${If} $Funcoes == "video"
    ${NSD_Check} $hComp2
  ${ElseIf} $Funcoes == "ia"
    ${NSD_Check} $hComp3
  ${Else}
    ${NSD_Check} $hComp1
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function ComponentesPageLeave
  StrCpy $Funcoes "completo"
  ${NSD_GetState} $hComp2 $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $Funcoes "video"
  ${EndIf}
  ${NSD_GetState} $hComp3 $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $Funcoes "ia"
  ${EndIf}
  ${NSD_GetText} $hIaEnd $IaRemota
  ; Requisitos da função escolhida: avisa e deixa decidir (não mede capacidade; isso é feito depois, no painel)
  File "/oname=$PLUGINSDIR\verificar_requisitos.ps1" "${STAGE}\scripts\verificar_requisitos.ps1"
  ${DisableX64FSRedirection}
  nsExec::ExecToStack '${PS} -File "$PLUGINSDIR\verificar_requisitos.ps1" -DataDir "$DataDir" -Funcoes $Funcoes'
  Pop $0
  Pop $1
  ${EnableX64FSRedirection}
  ${If} $0 == "1"
    MessageBox MB_ICONEXCLAMATION|MB_YESNO "Este computador está abaixo do mínimo para a opção escolhida:$\r$\n$\r$\n$1$\r$\nInstalar mesmo assim?" IDYES +2
    Abort
  ${EndIf}
FunctionEnd

; ------------------------------------------------------------------ página de configuração
Function ConfigPage
  ${If} $Upgrade == "1"
    Abort  ; atualização: pula a página
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "Configuração inicial" "Porta de acesso e senha do administrador"
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 24u "As estações e o navegador acessam o ${APP} por esta porta. O instalador já escolheu uma porta livre e vai liberá-la no Firewall do Windows; altere só se precisar."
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
    ; Sugere a próxima porta livre e já a coloca no campo
    IntOp $R7 $Port + 1
    StrCpy $R8 "0"
    Call FreePort
    ${If} $R9 != ""
      MessageBox MB_ICONEXCLAMATION "A porta $Port já está em uso por outro programa neste computador.$\r$\n$\r$\nA porta $R9 está livre e foi colocada no campo: confirme ou escolha outra."
      ${NSD_SetText} $hPort $R9
    ${Else}
      MessageBox MB_ICONEXCLAMATION "A porta $Port já está em uso por outro programa neste computador. Escolha outra."
    ${EndIf}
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
    ; Porta do HTTPS: a própria do Vision IA ou a seguinte livre, sempre diferente da porta principal
    ${If} $HttpsGiven == "0"
      StrCpy $R7 "${PORTA_HTTPS_PADRAO}"
      StrCpy $R8 $Port
      Call FreePort
      ${If} $R9 != ""
        StrCpy $HttpsPort $R9
      ${EndIf}
    ${EndIf}
    FileOpen $0 "$DataDir\vision-ia.env" w
    FileWrite $0 "# Configuracao do Vision IA. Reinicie o servico apos alterar.$\r$\n"
    FileWrite $0 "VMS_APP_NAME=${APP}$\r$\n"
    FileWrite $0 "VMS_DATA_DIR=$DataDir$\r$\n"
    FileWrite $0 "VMS_PORT=$Port$\r$\n"
    FileWrite $0 "VMS_HTTPS_PORT=$HttpsPort$\r$\n"
    FileWrite $0 "VMS_RETENTION_DAYS=15$\r$\n"
    FileWrite $0 "VMS_MAX_STORAGE_GB=0$\r$\n"
    FileWrite $0 "VMS_ADMIN_USER=admin$\r$\n"
    FileWrite $0 "VMS_ADMIN_PASSWORD=$Password$\r$\n"
    FileClose $0
    ${If} $Funcoes == ""
      StrCpy $Funcoes "completo"
    ${EndIf}
  ${EndIf}

  ; Funções deste servidor (instalação nova, ou atualização com /FUNCOES=): antes do serviço e do firewall
  ${If} $Funcoes != ""
    ${DisableX64FSRedirection}
    nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\verificar_requisitos.ps1" -DataDir "$DataDir" -Funcoes $Funcoes'
    Pop $0
    nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\definir_funcoes.ps1" -DataDir "$DataDir" -Funcoes $Funcoes -IaRemota "$IaRemota" -IaPorta $IaPorta'
    Pop $0
    ${EnableX64FSRedirection}
    ${If} $Funcoes == "ia"
      StrCpy $FnNote "$\r$\n$\r$\nServidor de IA: registre-o na Central de Infraestrutura e autorize os servidores de vídeo no painel (Manutenção > Funções deste servidor). Porta da IA pela rede: TCP $IaPorta."
    ${ElseIf} $Funcoes == "video"
      StrCpy $FnNote "$\r$\n$\r$\nServidor de vídeo: a IA das câmeras vem de outro servidor. Registre os dois na mesma Central e informe o endereço do servidor de IA no painel (Manutenção > Funções deste servidor), se ainda não informou."
    ${EndIf}
    ${If} $0 != "0"
      MessageBox MB_ICONEXCLAMATION "Não foi possível gravar as funções do servidor ($Funcoes). O servidor sobe como servidor completo; ajuste em Manutenção > Funções deste servidor." /SD IDOK
    ${EndIf}
  ${EndIf}

  DetailPrint "Registrando e iniciando o serviço (pode levar até 2 minutos)…"
  ${DisableX64FSRedirection}
  StrCpy $R8 ""
  ${If} $Firewall != ""
    StrCpy $R8 ' -Firewall "$Firewall"'
  ${EndIf}
  nsExec::ExecToLog '${PS} -File "$INSTDIR\scripts\instalar_servico.ps1" -InstallDir "$INSTDIR" -DataDir "$DataDir" -Port $Port -HttpsPort $HttpsPort$R8'
  Pop $0
  ; A regra do firewall existe? (a frase da página final diz o que aconteceu de verdade)
  nsExec::Exec 'netsh advfirewall firewall show rule name="${APP}"'
  Pop $R6
  ${EnableX64FSRedirection}
  ${If} $R6 == "0"
    StrCpy $FwNote "A porta $Port já está liberada no Firewall do Windows."
  ${ElseIf} $Firewall == "nao"
    StrCpy $FwNote "O Firewall do Windows não foi alterado (opção /FIREWALL=nao): libere a porta $Port por conta própria."
  ${Else}
    StrCpy $FwNote "Atenção: a porta $Port não está liberada no Firewall do Windows. Use o atalho $\"Liberar o ${APP} no Firewall do Windows$\" no menu Iniciar ou libere-a no firewall que este computador usa."
  ${EndIf}
  ${If} $0 == "2"
    MessageBox MB_ICONINFORMATION "O serviço foi instalado, mas ainda não respondeu (pode estar carregando).$\r$\n$\r$\nAguarde 1 minuto e abra o ${APP}. Se não abrir, use o atalho 'Diagnóstico do ${APP}' no menu Iniciar e envie o resultado ao suporte." /SD IDOK
  ${ElseIf} $0 == "3"
    MessageBox MB_ICONEXCLAMATION "A porta $Port já está em uso por outro programa.$\r$\n$\r$\nFeche esse programa e instale de novo, ou troque VMS_PORT em $DataDir\vision-ia.env e instale de novo por cima." /SD IDOK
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
  CreateShortcut "$SMPROGRAMS\${APP}\Liberar o ${APP} no Firewall do Windows.lnk" "$INSTDIR\scripts\liberar_firewall.cmd" "" "$INSTDIR\vision-ia.ico"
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
  WriteRegStr HKLM "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Desinstalar.exe" /S'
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
