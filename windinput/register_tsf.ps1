# Lin渊Claw - WindInput TSF 输入法注册/注销脚本
# 用法:
#   注册: powershell -ExecutionPolicy Bypass -File register_tsf.ps1 -Action register -WindInputDir "C:\...\windinput"
#   注销: powershell -ExecutionPolicy Bypass -File register_tsf.ps1 -Action unregister -WindInputDir "C:\...\windinput"
#   检查: powershell -ExecutionPolicy Bypass -File register_tsf.ps1 -Action check -WindInputDir "C:\...\windinput"

param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("register", "unregister", "check")]
    [string]$Action,

    [Parameter(Mandatory=$false)]
    [string]$WindInputDir = "",

    # 新增：从文件读取 WindInputDir（解决中文路径编码损坏问题）
    # Start-Process -Verb RunAs 传递中文路径参数时编码会损坏
    # 通过临时文件传递路径可以避免这个问题
    [Parameter(Mandatory=$false)]
    [string]$WindInputDirFromFile = ""
)

# 如果指定了路径文件，从文件读取 WindInputDir
if ($WindInputDirFromFile -ne "" -and (Test-Path $WindInputDirFromFile)) {
    $WindInputDir = (Get-Content $WindInputDirFromFile -Encoding UTF8 -Raw).Trim()
    Write-Host "[TSF] Read WindInputDir from file: $WindInputDir"
}

if ([string]::IsNullOrEmpty($WindInputDir)) {
    Write-Host "[TSF] ERROR: WindInputDir is empty. Provide -WindInputDir or -WindInputDirFromFile"
    exit 1
}

# ====== WindInput Release 版常量 ======
$TextServiceCLSID = "{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}"
$ProfileGUID       = "{99C2EE31-5C57-45A2-9C63-FB54B34FD90A}"
$ProfileStr        = "0804:$TextServiceCLSID$ProfileGUID"
$InputMethodName   = "Lin渊五笔"

# ====== 日志文件（写入 TEMP 目录，避免 Program Files 权限问题）======
$TsfLogDir = $env:TEMP
$TsfLogFile = Join-Path $TsfLogDir "linyuanclaw_tsf_register.log"

function Write-Log([string]$msg) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $line = "[$timestamp] [TSF] $msg"
    Write-Host $line
    try {
        Add-Content -Path $TsfLogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch {}
}

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# ====== 检查 VC++ 运行时依赖 ======
function Test-VcRuntime {
    $sysDir = [System.Environment]::SystemDirectory
    $missing = @()

    $requiredDlls = @(
        "MSVCP140.dll",
        "VCRUNTIME140.dll",
        "VCRUNTIME140_1.dll"
    )

    foreach ($dll in $requiredDlls) {
        $dllPath = Join-Path $sysDir $dll
        if (-not (Test-Path $dllPath)) {
            $missing += $dll
        }
    }

    if ($missing.Count -gt 0) {
        Write-Log "警告：缺少 VC++ 运行时 DLL: $($missing -join ', ')"
        Write-Log "  系统目录: $sysDir"
        return $false
    }

    Write-Log "VC++ 运行时检查通过"
    return $true
}

# ====== 安装 VC++ 运行时（静默） ======
function Install-VcRuntime {
    # 优先使用内嵌的安装包
    $vcRedistDir = Join-Path $WindInputDir "vcredist"
    $vcInstaller = Join-Path $vcRedistDir "vc_redist.x64.exe"

    if (Test-Path $vcInstaller) {
        Write-Log "找到内嵌 VC++ 运行时安装包，正在静默安装..."
        try {
            $proc = Start-Process -FilePath $vcInstaller -ArgumentList "/install /quiet /norestart" -Wait -PassThru -NoNewWindow
            if ($proc.ExitCode -eq 0 -or $proc.ExitCode -eq 3010) {
                Write-Log "VC++ 运行时安装成功（退出码: $($proc.ExitCode)）"
                return $true
            } else {
                Write-Log "VC++ 运行时安装失败（退出码: $($proc.ExitCode)）"
                return $false
            }
        } catch {
            Write-Log "VC++ 运行时安装异常: $_"
            return $false
        }
    }

    # 如果没有内嵌安装包，尝试在线下载安装
    Write-Log "未找到内嵌 VC++ 运行时，尝试下载安装..."
    try {
        $downloadUrl = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
        $tempInstaller = Join-Path $env:TEMP "vc_redist.x64.exe"
        Write-Log "  下载中: $downloadUrl"
        Invoke-WebRequest -Uri $downloadUrl -OutFile $tempInstaller -UseBasicParsing
        Write-Log "  下载完成，正在安装..."
        $proc = Start-Process -FilePath $tempInstaller -ArgumentList "/install /quiet /norestart" -Wait -PassThru -NoNewWindow
        if ($proc.ExitCode -eq 0 -or $proc.ExitCode -eq 3010) {
            Write-Log "VC++ 运行时在线安装成功"
            Remove-Item $tempInstaller -Force -ErrorAction SilentlyContinue
            return $true
        } else {
            Write-Log "VC++ 运行时在线安装失败（退出码: $($proc.ExitCode)）"
            return $false
        }
    } catch {
        Write-Log "VC++ 运行时在线安装异常: $_"
        return $false
    }
}

# 检查 TSF 是否已完整注册（CLSID InprocServer32 + TIP 注册表项）
# 重要：必须使用 reg.exe 而非 PowerShell Test-Path，因为 Test-Path 对 HKLM 注册表路径不可靠
# （Test-Path 在某些情况下即使注册表项存在也返回 False，导致注册逻辑判断错误）
function Test-TsfRegistered([string]$expectedDir) {
    # 检查 1: CLSID InprocServer32 路径是否匹配
    try {
        $regKey = "HKLM\SOFTWARE\Classes\CLSID\$TextServiceCLSID\InprocServer32"
        $result = reg query "$regKey" /ve 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Log "  CLSID InprocServer32 不存在"
            return $false
        }
        # 解析 reg query 输出，提取 REG_SZ 值
        $match = [regex]::Match($result, 'REG_SZ\s+(.+)')
        if (-not $match.Success) {
            Write-Log "  无法解析 CLSID InprocServer32 值"
            return $false
        }
        $registeredPath = $match.Groups[1].Value.Trim()
        $expectedDll = Join-Path $expectedDir "wind_tsf.dll"
        if ($registeredPath -ine $expectedDll) {
            Write-Log "  CLSID 路径不匹配: 注册=$registeredPath, 期望=$expectedDll"
            return $false
        }
    } catch {
        Write-Log "  CLSID 检查异常: $_"
        return $false
    }

    # 检查 2: TIP 注册是否存在（由 regsvr32 的 RegisterProfile 创建）
    # 注意：Categories 和 Profile 都由 regsvr32 的 DllRegisterServer 通过 COM 接口创建，
    # 不在 Implemented Categories 下，而是在 HKLM\SOFTWARE\Microsoft\CTF\TIP\ 下
    try {
        $tipRegKey = "HKLM\SOFTWARE\Microsoft\CTF\TIP\$TextServiceCLSID"
        $tipResult = reg query "$tipRegKey" 2>&1
        if ($LASTEXITCODE -ne 0) {
            Write-Log "  CLSID 已注册但 TIP 缺失（输入法不会出现在系统列表中，需要重新 regsvr32）"
            return $false
        }
    } catch {
        Write-Log "  TIP 检查异常: $_"
        return $false
    }

    return $true
}

# 清理环境变量，避免 Add-Type 启动 csc.exe 时环境块超过 65535 字节限制
# Electron 进程会向子进程传递大量环境变量（可达 280KB+），导致 csc.exe 无法启动
function Remove-ExcessEnvVars {
    $envKeys = Get-ChildItem env: | Where-Object {
        $_.Key -notmatch '^(PATH|SystemRoot|TEMP|TMP|USERPROFILE|COMSPEC|PROCESSOR|OS|NUMBER_OF|COMPUTERNAME|USERNAME|USERDOMAIN|USERDNSDOMAIN|HOMEDRIVE|HOMEPATH|LOCALAPPDATA|APPDATA|ProgramFiles|CommonProgramFiles|SystemDrive|PUBLIC|ALLUSERSPROFILE|PSModulePath|windir)$'
    }
    foreach ($key in $envKeys) {
        Remove-Item "env:$($key.Key)" -ErrorAction SilentlyContinue
    }
}

# 调用 InstallLayoutOrTip（input.dll 的未公开 API）
function Call-InstallLayoutOrTip([string]$profile, [bool]$uninstall) {
    # Add-Type 需要启动 csc.exe 编译 C# 代码，环境块过大会导致失败
    # 先清理非必要环境变量
    Remove-ExcessEnvVars

    $code = @"
using System;
using System.Runtime.InteropServices;

public class InputMethodHelper {
    [DllImport("input.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool InstallLayoutOrTip(string profile, uint flags);

    public const uint ILOT_UNINSTALL = 0x00000001;

    public static bool Install(string profile) {
        return InstallLayoutOrTip(profile, 0);
    }

    public static bool Uninstall(string profile) {
        return InstallLayoutOrTip(profile, ILOT_UNINSTALL);
    }
}
"@
    # 避免重复添加类型（多次调用时 Add-Type 会报错）
    try {
        Add-Type -TypeDefinition $code -Language CSharp -ErrorAction Stop
    } catch {
        # 类型已存在，忽略
    }

    if ($uninstall) {
        return [InputMethodHelper]::Uninstall($profile)
    } else {
        return [InputMethodHelper]::Install($profile)
    }
}

# ====== 注册逻辑 ======
function Do-Register {
    if (-not (Test-Admin)) {
        Write-Log "错误：注册需要管理员权限"
        exit 1
    }

    Write-Log "系统信息: $([System.Environment]::OSVersion.VersionString) x64=$([System.Environment]::Is64BitOperatingSystem)"
    Write-Log "WindInputDir: $WindInputDir"

    $tsfDll = Join-Path $WindInputDir "wind_tsf.dll"
    $tsfDllX86 = Join-Path $WindInputDir "wind_tsf_x86.dll"

    # 检查文件是否存在
    if (-not (Test-Path $tsfDll)) {
        Write-Log "错误：找不到 wind_tsf.dll: $tsfDll"
        exit 1
    }
    Write-Log "wind_tsf.dll 文件大小: $((Get-Item $tsfDll).Length) 字节"

    # ====== 关键：检查 VC++ 运行时 ======
    if (-not (Test-VcRuntime)) {
        Write-Log "VC++ 运行时缺失，尝试自动安装..."
        $vcResult = Install-VcRuntime
        if (-not $vcResult) {
            Write-Log "错误：VC++ 运行时安装失败，TSF 注册可能失败"
            Write-Log "请手动安装 Microsoft Visual C++ Redistributable: https://aka.ms/vs/17/release/vc_redist.x64.exe"
        } else {
            if (Test-VcRuntime) {
                Write-Log "VC++ 运行时安装后验证通过"
            } else {
                Write-Log "警告：VC++ 运行时安装后仍检测不到，可能需要重启"
            }
        }
    }

    # 检查是否已完整注册（CLSID + TIP）
    $tsfRegistered = Test-TsfRegistered $WindInputDir
    if ($tsfRegistered) {
        Write-Log "TSF 已完整注册（CLSID + TIP 均存在），无需重复注册"
        return
    }

    # 判断是否需要重新 regsvr32
    # 重要：必须使用 reg.exe 检查注册表，PowerShell Test-Path 对 HKLM 不可靠
    # 如果 CLSID 和 TIP 都存在（regsvr32 完成了全部注册），只需 InstallLayoutOrTip
    # 如果 CLSID 存在但 TIP 不存在，说明 regsvr32 注册不完整，需要先注销再重新注册
    $needRegsvr32 = $true  # 默认需要 regsvr32
    $expectedDll = Join-Path $WindInputDir "wind_tsf.dll"
    $clsidRegKey = "HKLM\SOFTWARE\Classes\CLSID\$TextServiceCLSID\InprocServer32"
    try {
        $clsidResult = reg query "$clsidRegKey" /ve 2>&1
        if ($LASTEXITCODE -eq 0) {
            $match = [regex]::Match($clsidResult, 'REG_SZ\s+(.+)')
            if ($match.Success) {
                $clsidPath = $match.Groups[1].Value.Trim()
                if ($clsidPath -ieq $expectedDll) {
                    # CLSID 路径匹配，检查 TIP 是否也存在
                    $tipRegKey = "HKLM\SOFTWARE\Microsoft\CTF\TIP\$TextServiceCLSID"
                    $tipResult = reg query "$tipRegKey" 2>&1
                    if ($LASTEXITCODE -eq 0) {
                        Write-Log "CLSID 和 TIP 均已完整注册，只需 InstallLayoutOrTip..."
                        $needRegsvr32 = $false
                    } else {
                        Write-Log "CLSID 路径匹配但 TIP 缺失，需要重新 regsvr32..."
                    }
                } else {
                    Write-Log "CLSID 路径不匹配（注册=$clsidPath, 期望=$expectedDll），需要重新注册..."
                }
            }
        }
    } catch {
        Write-Log "CLSID 检查异常: $_"
    }

    if ($needRegsvr32) {
        # 如果已注册但路径不匹配，先注销旧的
        try {
            $oldResult = reg query "$clsidRegKey" /ve 2>&1
            if ($LASTEXITCODE -eq 0) {
                $oldMatch = [regex]::Match($oldResult, 'REG_SZ\s+(.+)')
                if ($oldMatch.Success) {
                    $oldPath = $oldMatch.Groups[1].Value.Trim()
                    Write-Log "检测到旧注册（DLL路径: $oldPath），先注销..."

            Do-Unregister $true
        }

        Write-Log "开始注册 WindInput TSF 输入法..."

        # 第一步：regsvr32 注册 x64 DLL
        Write-Log "  [1/4] 注册 wind_tsf.dll (x64)..."
        $proc = Start-Process -FilePath "regsvr32.exe" -ArgumentList "/s `"$tsfDll`"" -Wait -PassThru -NoNewWindow
        if ($proc.ExitCode -ne 0) {
            Write-Log "  错误：regsvr32 x64 失败，退出码: $($proc.ExitCode)"
            # 尝试非静默模式获取详细错误
            Write-Log "  尝试非静默模式获取详细错误信息..."
            $detailProc = Start-Process -FilePath "regsvr32.exe" -ArgumentList "`"$tsfDll`"" -Wait -PassThru
            Write-Log "  非静默模式退出码: $($detailProc.ExitCode)"
        } else {
            Write-Log "  regsvr32 x64 成功"
        }

        # 验证 CLSID 是否已写入注册表（使用 reg.exe 而非 Test-Path）
        try {
            $verifyResult = reg query "$clsidRegKey" /ve 2>&1
            if ($LASTEXITCODE -eq 0) {
                $vMatch = [regex]::Match($verifyResult, 'REG_SZ\s+(.+)')
                if ($vMatch.Success) {
                    Write-Log "  注册表已写入: $($vMatch.Groups[1].Value.Trim())"
                }
            } else {
                Write-Log "  错误：CLSID 注册表项未创建，regsvr32 可能失败"
            }
        } catch {
            Write-Log "  验证 CLSID 注册表时出错: $_"
        }

        # 第二步：regsvr32 注册 x86 DLL
        if (Test-Path $tsfDllX86) {
            Write-Log "  [2/4] 注册 wind_tsf_x86.dll (x86)..."
            $sysWow64 = Join-Path $env:SystemRoot "SysWOW64\regsvr32.exe"
            if (Test-Path $sysWow64) {
                $proc = Start-Process -FilePath $sysWow64 -ArgumentList "/s `"$tsfDllX86`"" -Wait -PassThru -NoNewWindow
                if ($proc.ExitCode -ne 0) {
                    Write-Log "  警告：regsvr32 x86 返回代码 $($proc.ExitCode)"
                } else {
                    Write-Log "  regsvr32 x86 成功"
                }
            } else {
                Write-Log "  跳过 x86 注册（SysWOW64 不存在，可能不是 64 位系统）"
            }
        } else {
            Write-Log "  [2/4] wind_tsf_x86.dll 不存在，跳过 x86 注册"
        }

        # 第三步：授予 AppContainer 权限
        Write-Log "  [3/4] 授予 AppContainer 访问权限..."
        try {
            icacls $tsfDll /grant "*S-1-15-2-1:(RX)" | Out-Null
            if (Test-Path $tsfDllX86) {
                icacls $tsfDllX86 /grant "*S-1-15-2-1:(RX)" | Out-Null
            }
            Write-Log "  AppContainer 权限授予成功"
        } catch {
            Write-Log "  警告：icacls 授权失败: $_"
        }
    }

    # 第四步：添加到系统输入法列表（无论是否执行了 regsvr32，TIP 缺失时都需要）
    Write-Log "  [4/4] 添加到系统输入法列表（InstallLayoutOrTip）..."
    try {
        $result = Call-InstallLayoutOrTip $ProfileStr $false
        if ($result) {
            Write-Log "  InstallLayoutOrTip 成功"
        } else {
            Write-Log "  警告：InstallLayoutOrTip 返回 false（可能已存在或系统不支持）"
        }
    } catch {
        Write-Log "  警告：InstallLayoutOrTip 调用失败: $_"
    }

    # ====== 最终验证 ======
    Write-Log "===== 注册结果验证 ====="
    if (Test-TsfRegistered $WindInputDir) {
        Write-Log "注册成功！$InputMethodName 已添加到系统输入法列表"
    } else {
        Write-Log "注册后验证失败！诊断信息："
        try {
            $diagResult = reg query "HKLM\SOFTWARE\Classes\CLSID\$TextServiceCLSID\InprocServer32" /ve 2>&1
            if ($LASTEXITCODE -eq 0) {
                $dMatch = [regex]::Match($diagResult, 'REG_SZ\s+(.+)')
                if ($dMatch.Success) {
                    Write-Log "  注册表中的 DLL: $($dMatch.Groups[1].Value.Trim())"
                }
            } else {
                Write-Log "  CLSID 注册表项不存在"
            }
        } catch {
            Write-Log "  诊断检查失败: $_"
        }
        Write-Log "  期望的 DLL: $(Join-Path $WindInputDir 'wind_tsf.dll')"
        Write-Log "  DLL 是否存在: $(Test-Path $tsfDll)"
        Write-Log "  VC++ 运行时状态: $(Test-VcRuntime)"
    }
}

# ====== 注销逻辑 ======
function Do-Unregister([bool]$silent = $false) {
    if (-not (Test-Admin)) {
        Write-Log "错误：注销需要管理员权限"
        exit 1
    }

    $tsfDll = Join-Path $WindInputDir "wind_tsf.dll"
    $tsfDllX86 = Join-Path $WindInputDir "wind_tsf_x86.dll"

    Write-Log "开始注销 WindInput TSF 输入法..."

    # 第一步：从系统输入法列表移除
    Write-Log "  [1/3] 从系统输入法列表移除..."
    try {
        $result = Call-InstallLayoutOrTip $ProfileStr $true
        if ($result) {
            Write-Log "  InstallLayoutOrTip 卸载成功"
        }
    } catch {
        Write-Log "  警告：InstallLayoutOrTip 卸载失败: $_"
    }

    # 第二步：regsvr32 注销 x86 DLL
    if (Test-Path $tsfDllX86) {
        Write-Log "  [2/3] 注销 wind_tsf_x86.dll (x86)..."
        $sysWow64 = Join-Path $env:SystemRoot "SysWOW64\regsvr32.exe"
        if (Test-Path $sysWow64) {
            Start-Process -FilePath $sysWow64 -ArgumentList "/u /s `"$tsfDllX86`"" -Wait -NoNewWindow -ErrorAction SilentlyContinue | Out-Null
        }
    }

    # 第三步：regsvr32 注销 x64 DLL
    if (Test-Path $tsfDll) {
        Write-Log "  [3/3] 注销 wind_tsf.dll (x64)..."
        Start-Process -FilePath "regsvr32.exe" -ArgumentList "/u /s `"$tsfDll`"" -Wait -NoNewWindow -ErrorAction SilentlyContinue | Out-Null
    }

    Write-Log "注销完成"
}

# ====== 检查逻辑 ======
function Do-Check {
    $registered = Test-TsfRegistered $WindInputDir
    if ($registered) {
        Write-Log "TSF 已注册且路径匹配"
    } else {
        try {
            $checkResult = reg query "HKLM\SOFTWARE\Classes\CLSID\$TextServiceCLSID\InprocServer32" /ve 2>&1
            if ($LASTEXITCODE -eq 0) {
                $cMatch = [regex]::Match($checkResult, 'REG_SZ\s+(.+)')
                if ($cMatch.Success) {
                    Write-Log "TSF 已注册但路径不匹配或不完整"
                    Write-Log "  注册的 DLL: $($cMatch.Groups[1].Value.Trim())"
                }
                Write-Log "  期望的 DLL: $(Join-Path $WindInputDir 'wind_tsf.dll')"
            } else {
                Write-Log "TSF 未注册"
        }
    }
    Write-Log "VC++ 运行时: $(Test-VcRuntime)"
    return $registered
}

# ====== 主入口 ======
Write-Log "WindInputDir = $WindInputDir"
Write-Log "Action = $Action"

switch ($Action) {
    "register"   { Do-Register }
    "unregister" { Do-Unregister }
    "check"      { Do-Check }
}
