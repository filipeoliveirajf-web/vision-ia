; Página "já está instalado": quem abre o instalador num computador que já tem o programa escolhe entre atualizar
; e desinstalar. Incluído pelos instaladores do Servidor, da Central e do Cliente (precisa de APP, PRODUTO_PAGINA,
; VERSION, UNINST_KEY e JA_MANTEM). Não aparece na instalação nova nem na silenciosa (/S).
!include "nsDialogs.nsh"

Var JaPasta
Var JaVersao
Var hJaDesinstalar

Function JaInstaladoPage
  SetRegView 64
  ReadRegStr $JaPasta HKLM "${UNINST_KEY}" "InstallLocation"
  ReadRegStr $JaVersao HKLM "${UNINST_KEY}" "DisplayVersion"
  ${If} $JaPasta == ""
  ${OrIfNot} ${FileExists} "$JaPasta\Desinstalar.exe"
    Abort   ; instalação nova: pula a página
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "${PRODUTO_PAGINA} já instalado" "Escolha o que fazer neste computador."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 20u "Versão instalada: $JaVersao$\r$\nVersão deste instalador: ${VERSION}"
  Pop $0
  ${NSD_CreateRadioButton} 0 30u 100% 12u "Instalar a versão ${VERSION} por cima"
  Pop $1
  ${NSD_Check} $1
  ${NSD_CreateLabel} 14u 43u 95% 20u "${JA_MANTEM}"
  Pop $0
  ${NSD_CreateRadioButton} 0 70u 100% 12u "Desinstalar"
  Pop $hJaDesinstalar
  ${NSD_CreateLabel} 14u 83u 95% 20u "Remove o programa deste computador. O desinstalador pergunta se os dados também devem ser apagados."
  Pop $0
  nsDialogs::Show
FunctionEnd

Function JaInstaladoPageLeave
  ${NSD_GetState} $hJaDesinstalar $0
  ${If} $0 == ${BST_CHECKED}
    Exec '"$JaPasta\Desinstalar.exe"'
    Quit
  ${EndIf}
FunctionEnd
