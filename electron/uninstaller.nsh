; ============================================================
; LinYuanClaw - NSIS Uninstall Script
; ============================================================

!include "LogicLib.nsh"

Var UninstallKeepData

; ------ Confirm dialogs ------
Section "-UninstallConfirm"
    MessageBox MB_ICONQUESTION|MB_YESNO|MB_DEFBUTTON2 \
        "Uninstall LinYuanClaw$\n$\nDelete user data?$\nYes = Delete all, No = Keep" \
        /SD IDYES UninstKeepData
    StrCpy $UninstallKeepData "0"
    Goto DataDone
    UninstKeepData:
    StrCpy $UninstallKeepData "1"
    DataDone:
SectionEnd

; ------ Clean user data ------
Section "-CleanUserData"
    StrCmp $UninstallKeepData "1" SkipClean
    nsExec::ExecToLog 'taskkill /IM "linyuanclaw_backend.exe" /F'
    Pop $R0
    ; Python后端用户数据（配置、聊天记忆、五笔缓存等）
    RMDir /r "$APPDATA\LinYuanClaw"
    ; Electron userData目录（GPU缓存、窗口状态、会话存储等）
    ; 注意：此目录名由 package.json 的 name 字段决定，与 LinYuanClaw 不同
    RMDir /r "$APPDATA\linyuanclaw-ai-assistant"
    DetailPrint "User data cleaned (LinYuanClaw + Electron userData)"
    SkipClean:
SectionEnd

; ------ Registry cleanup ------
Section "-CleanRegistry"
    DeleteRegValue HKCU "Software\LinYuanClaw" "window-width"
    DeleteRegValue HKCU "Software\LinYuanClaw" "window-height"
    DeleteRegKeyIfEmpty HKCU "Software\LinYuanClaw"
SectionEnd
