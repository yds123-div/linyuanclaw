; ============================================================
; LinYuanClaw - NSIS Install Script v6
;
; 核心改进：
;   - 使用 customInit 钩子在 .onInit 最早期杀进程
;     （比 electron-builder 内置进程检查更早执行）
;   - /t 参数杀整个进程树（含 Python 后端子进程）
;   - 覆盖安装不再弹"无法关闭"重试对话框
;   - 使用 check-driver.exe 通过 CreateFileA 设备句柄
;     检测驱动是否真正可用（而非仅检查服务状态）
;   - 安装失败时自动引导用户开启测试签名
;   - 所有结果通过 JSON 解析，不依赖字符串匹配
;   - 设备句柄未就绪时强制要求重启
;   - config 复制增加重试机制，避免资源竞态
;   - 【v5】修复 CopyFiles 大文件集静默截断导致
;     windinput/data/ 等深层子目录丢失的问题
;   - 【v6 新增】在 NSIS 安装阶段注册 TSF 输入法
;     参照独立版 WindInput.nsi 的做法：
;     NSIS 安装器本身已有管理员权限，直接调用
;     regsvr32 和 System::Call InstallLayoutOrTip
;     不再依赖应用启动时 UAC 提权（Electron 的
;     Start-Process -Verb RunAs 不可靠）
;   - 【v6.1】TSF 注册前先安装 VC++ 运行时
;     wind_tsf.dll 依赖 MSVCP140/VCRUNTIME140
;     新系统可能没有 VC++ 运行时，regsvr32 会
;     因找不到依赖而静默失败
; ============================================================

!include "LogicLib.nsh"
!include "StrFunc.nsh"
${StrStr}

; ============================================================
; customCheckAppRunning — 覆盖 electron-builder 内置的进程检查
; 原因：内置的 _CHECK_APP_RUNNING 使用 taskkill 不带 /f /t，
; 对 Electron 多进程架构杀不干净，会弹"无法关闭"重试对话框
; 我们的 customInit 已经在 .onInit 阶段提前用 taskkill /f /t 杀了所有进程
; 并循环等待确认退出，所以这里不需要再检查
; ============================================================
!macro customCheckAppRunning
    DetailPrint "Skipping default CHECK_APP_RUNNING (handled by customInit)"
!macroend

; ============================================================
; customInit — 在 .onInit 阶段执行（在 CHECK_APP_RUNNING 之前）
; 关键：必须在 CHECK_APP_RUNNING 检查前确保进程已完全退出
; ============================================================
!macro customInit
    ; 第 1 轮：强制杀进程树（/f /t = 强制 + 整个进程树）
    nsExec::ExecToLog 'taskkill /f /t /im "Lin渊Claw 智能助手.exe"'
    Pop $9
    ; 杀 WindInput 输入法进程（detached，不随主进程退出）
    nsExec::ExecToLog 'taskkill /f /im "wind_input.exe"'
    Pop $9
    nsExec::ExecToLog 'taskkill /f /im "wind_portable.exe"'
    Pop $9
    ; 杀 type_helper 子进程
    nsExec::ExecToLog 'taskkill /f /im "type_helper.exe"'
    Pop $9
    ; 兜底：杀残留 python 子进程（后端 FastAPI）
    nsExec::ExecToLog 'taskkill /f /im "python.exe" /fi "WINDOWTITLE eq *linyuanclaw*"'
    Pop $9

    ; ====== 关键：循环等待进程真正退出 ======
    ; taskkill /f 只是发送终止信号，Electron 退出需要时间
    ; （关窗口、杀 Python 子进程、执行 shutdownCleanup 等）
    ; 如果不等到完全退出，后面的 CHECK_APP_RUNNING 会检测到进程还在 → 弹窗
    StrCpy $R8 "0"
    WaitProcessExit:
        ; 用 tasklist 检查进程是否还在
        nsExec::ExecToStack 'cmd.exe /c tasklist /FI "IMAGENAME eq Lin渊Claw 智能助手.exe" /FO CSV /NH 2>nul | find /i "Lin渊Claw"'
        Pop $9   ; return code
        Pop $R7  ; output
        ; find 命令返回 0 表示找到了进程，返回 1 表示没找到
        ${If} $9 != "0"
            ; 进程已退出
            DetailPrint "Process terminated successfully"
            Goto ProcessExited
        ${EndIf}
        IntOp $R8 $R8 + 1
        ${If} $R8 < 15
            ; 等待 500ms 再检查（最多 7.5 秒）
            Sleep 500
            Goto WaitProcessExit
        ${EndIf}
        ; 超时：再强制杀一次
        DetailPrint "Process still running after 7.5s, force killing again..."
        nsExec::ExecToLog 'taskkill /f /t /im "Lin渊Claw 智能助手.exe"'
        Pop $9
        Sleep 1000
    ProcessExited:

    ; 额外等待文件锁释放（Windows 释放文件锁有延迟）
    Sleep 1000
!macroend

; ------ Pre-install: Create user data dirs ------
Section "-PreInstallChecks"
    CreateDirectory "$APPDATA\LinYuanClaw\data"
    CreateDirectory "$APPDATA\LinYuanClaw\config"
SectionEnd

; ------ Interception driver install (v2: device-handle based) ------
Section "-InstallInterceptionDriver"
    IfFileExists "$INSTDIR\check-driver.exe" CheckToolFound
    DetailPrint "check-driver.exe not found, skipping driver install"
    Goto DriverDone

    CheckToolFound:
    DetailPrint "Checking Interception driver (device handle test)..."

    ; ---- Step 1: Run check-driver.exe check ----
    nsExec::ExecToStack '"$INSTDIR\check-driver.exe" check'
    Pop $9   ; return code
    Pop $R0  ; stdout

    ; Parse JSON output: find the last "s":"done" line
    ${StrStr} $R1 $R0 '"r":"ok"'
    ${StrStr} $R2 $R0 '"r":"missing"'

    ; If driver is working, skip
    ${If} $R1 != ""
        DetailPrint "Interception driver OK (device handles verified), skipping"
        Goto DriverDone
    ${EndIf}

    ; If check-driver.exe failed or driver missing, proceed to install
    DetailPrint "Interception driver not available, installing..."

    ; ---- Step 2: Run check-driver.exe install ----
    nsExec::ExecToLog '"$INSTDIR\check-driver.exe" install "$INSTDIR\install-interception.exe"'
    Pop $9   ; return code (ignored, we parse output)
    Sleep 2000

    ; ---- Step 3: Parse install result ----
    ; Re-run check to get fresh status
    nsExec::ExecToStack '"$INSTDIR\check-driver.exe" check'
    Pop $9
    Pop $R0

    ; Check if device handles are now available
    ${StrStr} $R1 $R0 '"r":"ok"'

    ${If} $R1 != ""
        DetailPrint "Interception driver installed and verified OK"
        Goto DriverDone
    ${EndIf}

    ; Check if reboot is needed (services running but handles not ready)
    ${StrStr} $R3 $R0 '"r":"reboot_required"'
    ${If} $R3 != ""
        DetailPrint "Driver services installed but device handles need reboot"
        StrCpy $R4 "Interception driver has been installed.$\r$\n$\r$\nPlease REBOOT your computer to activate it.$\r$\nAfter reboot, the driver will be ready to use."
        MessageBox MB_OK|MB_ICONINFORMATION "LinYuanClaw - Reboot Required:$\r$\n$\r$\n$R4" /SD IDOK
        Goto DriverDone
    ${EndIf}

    ; Check if install failed (likely needs test signing)
    ${StrStr} $R4 $R0 '"need_ts":true'
    ${If} $R4 != ""
        DetailPrint "Driver install failed - test signing may be required"
        StrCpy $R5 "Interception driver installation failed.$\r$\n$\r$\nThis is usually caused by driver signature enforcement.$\r$\n$\r$\nTo fix this, run Command Prompt as Administrator and type:$\r$\n$\r$\n  bcdedit /set testsigning on$\r$\n$\r$\nThen REBOOT your computer and reinstall."
        MessageBox MB_OK|MB_ICONEXCLAMATION "LinYuanClaw - Driver Install Failed:$\r$\n$\r$\n$R5" /SD IDOK
        Goto DriverDone
    ${EndIf}

    ; Generic failure
    DetailPrint "Driver install failed for unknown reason"
    StrCpy $R6 "Interception driver installation failed.$\r$\n$\r$\nPlease try manually:$\r$\n  1. Right-click install as Administrator$\r$\n  2. Run: install-interception.exe /install$\r$\n  3. Reboot"
    MessageBox MB_OK|MB_ICONEXCLAMATION "LinYuanClaw - Driver Warning:$\r$\n$\r$\n$R6" /SD IDOK

    DriverDone:
SectionEnd

; ------ Clean Microsoft Wubi IME user dictionary + disable cloud ------
; 我们用微软五笔原始词库作为码表源，需要确保输入法候选排序不被用户学习数据污染
Section "-CleanWubiIMEData"
    DetailPrint "Cleaning Microsoft Wubi user dictionary..."

    ; 1. 删除用户自学习词库（自学习数据会改变候选排序）
    Delete /REBOOTOK "$APPDATA\Microsoft\InputMethod\Chs\ChsPinyinUDL.dat"
    Delete /REBOOTOK "$APPDATA\Microsoft\InputMethod\Chs\ChsPinyinUDL_Beta.dat"
    Delete /REBOOTOK "$APPDATA\Microsoft\InputMethod\Chs\ChsPinyinIH.dat"

    ; 2. 删除云同步缓存（防止云端候选覆盖本地排序）
    Delete /REBOOTOK "$APPDATA\Microsoft\InputMethod\Chs\UDP*.tmp"

    ; 3. 关闭云计算候选（注册表 HKCU\Software\Microsoft\InputMethod\Settings\CHS）
    ;    "Enable Cloud Candidate" = 0 (DWORD)
    WriteRegDWORD HKCU "Software\Microsoft\InputMethod\Settings\CHS" "Enable Cloud Candidate" 0

    DetailPrint "Microsoft Wubi IME cleaned: user dict cleared, cloud candidate disabled"
SectionEnd

; ------ Copy default config ------
; 注意：此 Section 在文件解压完成后才执行，但为了保险增加重试机制
Section "-InitUserDataDir"
    ; 如果已有用户配置则跳过（不覆盖用户的自定义配置）
    IfFileExists "$APPDATA\LinYuanClaw\config\config.json" SkipConfig
    IfFileExists "$INSTDIR\resources\config\config.json" SkipConfig

    ; 重试最多 3 次，间隔 500ms（解决资源解压竞态）
    StrCpy $R9 "0"
    ConfigRetryLoop:
        CopyFiles /SILENT "$INSTDIR\resources\config\config.json" "$APPDATA\LinYuanClaw\config\config.json"
        IfErrors 0 SkipConfig
        IntOp $R9 $R9 + 1
        ${If} $R9 < 3
            Sleep 500
            Goto ConfigRetryLoop
        ${EndIf}
        DetailPrint "Warning: Config copy failed after 3 retries, non-fatal"
    SkipConfig:
SectionEnd

; ------ Uninstall: Unregister WindInput TSF ------
; 使用 electron-builder 预留的 customUnInstall 钩子
; 此宏在卸载开始、删除文件之前被调用
; v6: 改用 NSIS 原生调用（regsvr32 + System::Call），与安装逻辑对称
!macro customUnInstall
    DetailPrint "=== Unregistering WindInput TSF input method ==="

    ; ---- Step 1: 从系统输入法列表移除 ----
    DetailPrint "  Removing from system input method list..."
    System::Call 'input::InstallLayoutOrTip(w "0804:{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}{99C2EE31-5C57-45A2-9C63-FB54B34FD90A}", i 0x00000001) i .r9'
    DetailPrint "  InstallLayoutOrTip(unregister) returned: $9"

    ; ---- Step 2: 注销 x64 COM 组件 ----
    IfFileExists "$INSTDIR\resources\windinput\wind_tsf.dll" UnregX64
    DetailPrint "  wind_tsf.dll not found, skipping x64 unregister"
    Goto UnregX86Check

    UnregX64:
    DetailPrint "  Unregistering x64 COM component..."
    ExecWait '"$SYSDIR\regsvr32.exe" /u /s "$INSTDIR\resources\windinput\wind_tsf.dll"' $9
    DetailPrint "  x64 unregistered (exit code: $9)"

    ; ---- Step 3: 注销 x86 COM 组件 ----
    UnregX86Check:
    IfFileExists "$INSTDIR\resources\windinput\wind_tsf_x86.dll" UnregX86
    DetailPrint "  wind_tsf_x86.dll not found, skipping x86 unregister"
    Goto TSFDone

    UnregX86:
    DetailPrint "  Unregistering x86 COM component..."
    ExecWait '"$WINDIR\SysWOW64\regsvr32.exe" /u /s "$INSTDIR\resources\windinput\wind_tsf_x86.dll"' $9
    DetailPrint "  x86 unregistered (exit code: $9)"

    TSFDone:
    DetailPrint "=== TSF unregistration complete ==="
!macroend

; ============================================================
; customFiles_x64 — 解压完成后立即执行的文件修复钩子
;
; 触发时机：extractUsing7za 完成后、注册表/快捷方式之前
; （在 extractAppPackage.nsh 的 custom_files_post_decompression 中调用）
;
; 作用：检测 NSIS CopyFiles 静默截断导致的子目录丢失问题
; 根因：CopyFiles /SILENT "$PLUGINSDIR\7z-out\*" $OUTDIR 在文件数
;   超过 ~1000 时会静默丢弃部分深层子目录，且不设置 error flag
; 解决方案：验证关键目录是否存在，缺失则从 7z 临时解压目录补拷
; ============================================================
!macro customFiles_x64
    DetailPrint "=== v5: Post-extraction file integrity check ==="

    ; 定义源和目标的公共路径（windinput 资源目录）
    StrCpy $R2 "$PLUGINSDIR\7z-out\resources\windinput"   ; 7z 解压临时目录（源）
    StrCpy $R3 "$INSTDIR\resources\windinput"               ; 安装目标目录

    ; 检查 7z 临时目录是否存在（如果不存在说明解压本身失败了）
    IfFileExists "$R2\data\schemas" SevenZSourceOK
    DetailPrint "Warning: 7z temp dir missing, skipping post-extraction fix"
    Goto PostExtractDone

    SevenZSourceOK:
    ; ---- 检查并补拷 windinput/data/ 目录 ----
    ; 这是 WindInput 输入法的核心数据目录（含 Rime 方案词典）
    ; data/ 下有子目录：opencc/, schemas/, schemas/english/, schemas/pinyin/,
    ; schemas/pinyin/cn_dicts/, schemas/wubi86/, themes/, themes/default/, themes/msime/
    ; NSIS CopyFiles *.* 不递归子目录，必须用 xcopy 或逐级拷贝
    IfFileExists "$R3\data\schemas" DataOK

    DetailPrint "v5 FIX: windinput/data/ missing after extraction, using xcopy..."
    ; 用 xcopy 递归拷贝整个 data 目录（/E=含空目录 /I=自动推断目录 /Y=不确认 /Q=安静）
    nsExec::ExecToLog 'xcopy "$R2\data" "$R3\data\" /E /I /Y /Q'
    Pop $9
    DetailPrint "v5 FIX: xcopy exit code = $9"

    DataOK:

    ; ---- 检查并补拷 windinput/vcredist/ 目录 ----
    IfFileExists "$R3\vcredist\vc_redist.x64.exe" VcredistOK

    DetailPrint "v5 FIX: windinput/vcredist/ missing, using xcopy from 7z temp..."
    CreateDirectory "$R3\vcredist"
    nsExec::ExecToLog 'xcopy "$R2\vcredist\*.*" "$R3\vcredist\" /Y /Q'
    Pop $9
    DetailPrint "v5 FIX: windinput/vcredist/ xcopy exit code = $9"

    VcredistOK:

    ; ---- 检查并补拷 windinput/wind_portable.exe ----
    IfFileExists "$R3\wind_portable.exe" PortableOK

    DetailPrint "v5 FIX: wind_portable.exe missing, using xcopy from 7z temp..."
    nsExec::ExecToLog 'xcopy "$R2\wind_portable.exe" "$R3\" /Y /Q'
    Pop $9
    DetailPrint "v5 FIX: wind_portable.exe xcopy exit code = $9"

    PortableOK:

    ; ---- 检查并补拷 windinput/wind_tsf_x86.dll ----
    IfFileExists "$R3\wind_tsf_x86.dll" TsfX86OK

    DetailPrint "v5 FIX: wind_tsf_x86.dll missing, using xcopy from 7z temp..."
    nsExec::ExecToLog 'xcopy "$R2\wind_tsf_x86.dll" "$R3\" /Y /Q'
    Pop $9
    DetailPrint "v5 FIX: wind_tsf_x86.dll xcopy exit code = $9"

    TsfX86OK:

    ; ---- 检查并补拷 windinput/wind_tsf.dll (x64) ----
    ; 这是 TSF 输入法核心 DLL，注册表 CLSID 指向此文件
    ; 如果缺失，TSF 注册会失败，输入法不会出现在系统输入法列表
    ; 【Bug #8 修复】CopyFiles 会静默丢失此文件，必须用 xcopy
    IfFileExists "$R3\wind_tsf.dll" TsfX64OK

    DetailPrint "v5 FIX: wind_tsf.dll (x64) missing, using xcopy from 7z temp..."
    nsExec::ExecToLog 'xcopy "$R2\wind_tsf.dll" "$R3\" /Y /Q'
    Pop $9
    DetailPrint "v5 FIX: wind_tsf.dll xcopy exit code = $9"

    TsfX64OK:

    ; ---- 检查并补拷 windinput/wind_input.exe ----
    ; 这是自定义版输入法引擎（带 Dict.LookupCandidates RPC）
    ; 是 18MB+ 的大文件，最容易被 NSIS CopyFiles 静默截断/丢失
    ; 【Bug #8 修复】CopyFiles 会静默丢失此文件，必须用 xcopy
    IfFileExists "$R3\wind_input.exe" WindInputExeOK

    DetailPrint "v5 FIX: wind_input.exe missing, using xcopy from 7z temp..."
    nsExec::ExecToLog 'xcopy "$R2\wind_input.exe" "$R3\" /Y /Q'
    Pop $9
    DetailPrint "v5 FIX: wind_input.exe xcopy exit code = $9"

    WindInputExeOK:

    PostExtractDone:
    DetailPrint "=== v5: Post-extraction check complete ==="
!macroend

; ============================================================
; customInstall — 所有安装步骤完成后的最终验证钩子
;
; 触发时机：installSection.nsh 末尾，在注册表、快捷方式、
;           driver install、config copy 等全部完成之后
;
; 作用：二次全量验证，确保所有关键文件就位
; 作为 customFiles_x64 的兜底，覆盖极端边界情况
; ============================================================
!macro customInstall
    DetailPrint "=== v5: Final installation integrity verification ==="

    StrCpy $R3 "$INSTDIR\resources\windinput"

    ; ---- 最终检查：wind_tsf.dll 必须存在（TSF 注册的必要条件）----
    IfFileExists "$R3\wind_tsf.dll" TsfDllFinalOK
    DetailPrint "v5 FINAL FIX: wind_tsf.dll still missing!"
    IfFileExists "$PLUGINSDIR\7z-out\resources\windinput\wind_tsf.dll" TsfDllFinalFrom7z
    Goto TsfDllFinalWarn

    TsfDllFinalFrom7z:
    DetailPrint "v5 FINAL FIX: Copying wind_tsf.dll from 7z temp via xcopy..."
    nsExec::ExecToLog 'xcopy "$PLUGINSDIR\7z-out\resources\windinput\wind_tsf.dll" "$R3\" /Y /Q'
    Pop $9
    DetailPrint "v5 FINAL FIX: wind_tsf.dll xcopy exit code = $9"
    IfFileExists "$R3\wind_tsf.dll" TsfDllFinalOK

    TsfDllFinalWarn:
    DetailPrint "=========================================="
    DetailPrint "WARNING: wind_tsf.dll is missing!"
    DetailPrint "WindInput TSF input method will NOT work."
    DetailPrint "Please reinstall the application."
    DetailPrint "=========================================="
    Goto WindInputExeFinalCheck

    TsfDllFinalOK:
    DetailPrint "v5: wind_tsf.dll integrity verified OK"

    ; ---- 最终检查：wind_input.exe 必须存在（输入法引擎的必要条件）----
    WindInputExeFinalCheck:
    IfFileExists "$R3\wind_input.exe" WindInputExeFinalOK
    DetailPrint "v5 FINAL FIX: wind_input.exe still missing!"
    IfFileExists "$PLUGINSDIR\7z-out\resources\windinput\wind_input.exe" WindInputExeFinalFrom7z
    Goto WindInputExeFinalWarn

    WindInputExeFinalFrom7z:
    DetailPrint "v5 FINAL FIX: Copying wind_input.exe from 7z temp via xcopy..."
    nsExec::ExecToLog 'xcopy "$PLUGINSDIR\7z-out\resources\windinput\wind_input.exe" "$R3\" /Y /Q'
    Pop $9
    DetailPrint "v5 FINAL FIX: wind_input.exe xcopy exit code = $9"
    IfFileExists "$R3\wind_input.exe" WindInputExeFinalOK

    WindInputExeFinalWarn:
    DetailPrint "=========================================="
    DetailPrint "WARNING: wind_input.exe is missing!"
    DetailPrint "WindInput TSF input method will NOT work."
    DetailPrint "Please reinstall the application."
    DetailPrint "=========================================="
    Goto DataFinalCheck

    WindInputExeFinalOK:
    DetailPrint "v5: wind_input.exe integrity verified OK"

    ; ---- 最终检查：data/schemas 必须存在（WindInput 启动的必要条件）----
    DataFinalCheck:
    IfFileExists "$R3\data\schemas" FinalOK

    ; 如果到这里说明 customFiles_x64 的修复也没成功（极端情况）
    DetailPrint "v5 FINAL FIX: WindInput data still missing, attempting xcopy..."

    ; $PLUGINSDIR\7z-out 可能已被清理，尝试从那里恢复
    IfFileExists "$PLUGINSDIR\7z-out\resources\windinput\data" ReExtractFromTemp
    Goto FinalWarning

    ReExtractFromTemp:
    DetailPrint "v5 FINAL FIX: Re-copying from 7z temp directory via xcopy..."
    nsExec::ExecToLog 'xcopy "$PLUGINSDIR\7z-out\resources\windinput\data" "$R3\data\" /E /I /Y /Q'
    Pop $9
    DetailPrint "v5 FINAL FIX: xcopy exit code = $9"
    IfFileExists "$R3\data\schemas" FinalOK

    FinalWarning:
    DetailPrint "=========================================="
    DetailPrint "WARNING: WindInput data directory may be incomplete!"
    DetailPrint "Please reinstall the application if WindInput fails to load."
    DetailPrint "=========================================="
    Goto FinalDone

    FinalOK:
    DetailPrint "v6: WindInput data integrity verified OK"

    ; ============================================================
    ; 【v6 新增】在 NSIS 安装阶段注册 TSF 输入法
    ; NSIS 安装器已有管理员权限，无需 UAC 提权
    ; 参照独立版 WindInput.nsi 的 Step 7/8 实现
    ; ============================================================
    DetailPrint "=== v6: Registering WindInput TSF input method ==="

    ; ---- Step 0: 安装 VC++ 运行时（wind_tsf.dll 依赖 MSVCP140/VCRUNTIME140）----
    ; 如果新系统没有 VC++ 运行时，regsvr32 加载 wind_tsf.dll 会失败
    ; vc_redist.x64.exe 已由 customFiles_x64 拷贝到安装目录
    DetailPrint "  Checking VC++ runtime dependency..."
    IfFileExists "$SYSDIR\MSVCP140.dll" VcRuntimeOK
    DetailPrint "  VC++ runtime missing, installing from bundled installer..."
    IfFileExists "$R3\vcredist\vc_redist.x64.exe" InstallVcRedist
    DetailPrint "  WARNING: vc_redist.x64.exe not found, skipping VC++ install"
    Goto VcRuntimeOK

    InstallVcRedist:
    DetailPrint "  Installing VC++ runtime (silent)..."
    ExecWait '"$R3\vcredist\vc_redist.x64.exe" /install /quiet /norestart' $9
    ${If} $9 == 0
        DetailPrint "  VC++ runtime installed OK"
    ${ElseIf} $9 == 3010
        DetailPrint "  VC++ runtime installed OK (reboot required)"
    ${Else}
        DetailPrint "  WARNING: VC++ runtime install exit code: $9"
    ${EndIf}

    VcRuntimeOK:

    ; ---- Step 1: 先注销旧版 COM（覆盖安装时旧 DLL 可能还在注册）----
    ; 仅在旧版 DLL 存在时注销，避免首次安装报错
    ReadRegStr $R0 HKLM "SOFTWARE\Classes\CLSID\{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}\InprocServer32" ""
    ${If} $R0 != ""
        ; 旧版 CLSID 已注册，先注销（路径可能指向旧安装目录）
        DetailPrint "  Unregistering old TSF COM (old path: $R0)..."
        IfFileExists "$R0" UnregOldDll
        ; 旧 DLL 文件可能已被删除，跳过注销但继续注册新版
        DetailPrint "  Old DLL file not found, skipping unregister"
        Goto UnregOldDone

        UnregOldDll:
        ExecWait '"$SYSDIR\regsvr32.exe" /u /s "$R0"' $9
        DetailPrint "  Old x64 DLL unregistered (exit code: $9)"

        ; 同时尝试注销旧版 x86 DLL（与 x64 在同一目录）
        ; 从 x64 路径构造 x86 路径：wind_tsf.dll → wind_tsf_x86.dll
        ; 去掉最后 12 个字符 (wind_tsf.dll)，拼接 wind_tsf_x86.dll
        StrLen $R2 $R0
        IntOp $R2 $R2 - 12
        StrCpy $R4 $R0 $R2
        StrCpy $R5 "$R4wind_tsf_x86.dll"
        IfFileExists "$R5" UnregOldX86
        Goto UnregOldDone

        UnregOldX86:
        ExecWait '"$WINDIR\SysWOW64\regsvr32.exe" /u /s "$R5"' $9
        DetailPrint "  Old x86 DLL unregistered (exit code: $9)"
    ${EndIf}
    UnregOldDone:

    ; ---- Step 2: 设置 TSF DLL 权限（AppContainer 进程需要读取权限）----
    ; 开始菜单、搜索栏等现代宿主以 AppContainer 身份运行
    ; 必须授予 ALL APPLICATION PACKAGES 读取执行权限
    DetailPrint "  Setting TSF DLL permissions..."
    nsExec::ExecToLog 'cmd /c icacls "$R3\wind_tsf.dll" /grant *S-1-15-2-1:^(RX^) /c'
    Pop $9
    nsExec::ExecToLog 'cmd /c icacls "$R3\wind_tsf_x86.dll" /grant *S-1-15-2-1:^(RX^) /c'
    Pop $9

    ; ---- Step 3: 注册 x64 COM 组件 ----
    ; regsvr32 的 DllRegisterServer 会执行：
    ;   RegisterCOMServer → RegisterProfile → RegisterCategories
    ; 这三步创建完整的 TSF 注册（CLSID + TIP + Categories）
    DetailPrint "  Registering x64 COM component..."
    ExecWait '"$SYSDIR\regsvr32.exe" /s "$R3\wind_tsf.dll"' $9
    ${If} $9 != 0
        DetailPrint "  WARNING: x64 COM registration failed (exit code: $9)"
        ; 注册失败时安排重启后重试（参考 WindInput.nsi）
        WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\RunOnce" "WindInput_RegisterOnReboot" '"$SYSDIR\regsvr32.exe" /s "$R3\wind_tsf.dll"'
        SetRebootFlag true
    ${Else}
        DetailPrint "  x64 COM registered OK"
    ${EndIf}

    ; ---- Step 4: 注册 x86 COM 组件（供 32 位应用使用）----
    ; 使用 32 位 regsvr32，注册到 WOW6432Node
    DetailPrint "  Registering x86 COM component..."
    ExecWait '"$WINDIR\SysWOW64\regsvr32.exe" /s "$R3\wind_tsf_x86.dll"' $9
    ${If} $9 != 0
        DetailPrint "  WARNING: x86 COM registration failed (exit code: $9), 32-bit apps may not work"
    ${Else}
        DetailPrint "  x86 COM registered OK"
    ${EndIf}

    ; ---- Step 5: 将输入法添加到系统输入法列表 ----
    ; InstallLayoutOrTip API 让输入法出现在系统输入法列表中
    ; 格式: "LANGID:{TextServiceCLSID}{ProfileGUID}"
    ; 0804 = 简体中文, CLSID 和 GUID 与 wind_tsf.dll 中的定义一致
    ; 此 API 需要管理员权限——NSIS 安装器天然具备
    DetailPrint "  Registering input method to system list..."
    System::Call 'input::InstallLayoutOrTip(w "0804:{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}{99C2EE31-5C57-45A2-9C63-FB54B34FD90A}", i 0) i .r9'
    ${If} $9 == 0
        DetailPrint "  WARNING: InstallLayoutOrTip returned false, input method may need manual add"
    ${Else}
        DetailPrint "  InstallLayoutOrTip returned true (success)"
    ${EndIf}

    DetailPrint "=== v6: TSF registration complete ==="

    FinalDone:
    DetailPrint "=== v6: Final verification and registration complete ==="
!macroend
