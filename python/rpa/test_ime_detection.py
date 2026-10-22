"""
测试微软五笔输入法中英文模式检测
方案对比：
1. IMC_GETOPENSTATUS - 只检测 IME 开/关（对五笔无效）
2. ImmGetConversionStatus - 检测转换模式（中文/英文，对五笔有效）
3. GetKeyboardLayoutName - 获取当前键盘布局名称
"""
import ctypes
import ctypes.wintypes
import time
import sys

def find_wechat_window():
    """查找微信窗口"""
    user32 = ctypes.WinDLL('user32')
    hwnd = user32.FindWindowW(None, "微信")
    if not hwnd:
        # 尝试其他窗口标题
        hwnd = user32.FindWindowW("WeChatMainWndForPC", None)
    return hwnd

def test_ime_detection(wechat_hwnd):
    """测试多种 IME 检测方案"""
    user32 = ctypes.WinDLL('user32')
    imm32 = ctypes.WinDLL('imm32')

    # 获取 IME 窗口句柄
    ime_hwnd = imm32.ImmGetDefaultIMEWnd(wechat_hwnd)
    print(f"[1] 微信窗口句柄: {wechat_hwnd:#x}")
    print(f"[1] IME 窗口句柄: {ime_hwnd:#x}")

    # ===== 方案1: IMC_GETOPENSTATUS (当前方案，对五笔无效) =====
    WM_IME_CONTROL = 0x0283
    IMC_GETOPENSTATUS = 0x0005
    open_status = user32.SendMessageW(ime_hwnd, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0)
    print(f"\n[方案1] IMC_GETOPENSTATUS = {open_status} (1=IME开启, 0=IME关闭)")
    print(f"        对微软五笔：始终返回 1，无法区分中英文")

    # ===== 方案2: ImmGetConversionStatus (正确方案) =====
    class CONVERSIONMODE_RESULT(ctypes.Structure):
        _fields_ = []  # 我们用两个 DWORD 指针

    fdwConversion = ctypes.wintypes.DWORD()
    fdwSentence = ctypes.wintypes.DWORD()

    result = imm32.ImmGetConversionStatus(
        ime_hwnd,
        ctypes.byref(fdwConversion),
        ctypes.byref(fdwSentence)
    )
    conv = fdwConversion.value
    sent = fdwSentence.value

    print(f"\n[方案2] ImmGetConversionStatus:")
    print(f"        fdwConversion = {conv} ({conv:#010x})")
    print(f"        fdwSentence   = {sent} ({sent:#010x})")

    # 解析转换模式标志位
    IME_CMODE_ALPHANUMERIC = 0x0000  # 英文模式
    IME_CMODE_NATIVE       = 0x0001  # 中文模式（原生）
    IME_CMODE_KATAKANA     = 0x0002  # 片假名
    IME_CMODE_LANGUAGE     = 0x0004  # 语言
    IME_CMODE_FULLSHAPE    = 0x0008  # 全角
    IME_CMODE_ROMAN        = 0x0010  # 罗马字
    IME_CMODE_CHARCODE     = 0x0020  # 字符代码
    IME_CMODE_HANJACONVERT = 0x0040  # 韩文转换
    IME_CMODE_SOFTKBD      = 0x0080  # 软键盘
    IME_CMODE_NOCONVERSION = 0x0100  # 无转换
    IME_CMODE_EUDC         = 0x0200  # EUDC
    IME_CMODE_SYMBOL       = 0x0400  # 符号

    is_native = bool(conv & IME_CMODE_NATIVE)
    is_alphanumeric = (conv & 0x0001) == 0  # 如果没有 NATIVE 标志就是英文
    is_fullshape = bool(conv & IME_CMODE_FULLSHAPE)

    print(f"        IME_CMODE_NATIVE (中文)    = {is_native}")
    print(f"        英文模式                   = {not is_native}")
    print(f"        IME_CMODE_FULLSHAPE (全角) = {is_fullshape}")

    if is_native:
        print(f"        >>> 当前状态: 中文模式 (CHINESE) <<<")
    else:
        print(f"        >>> 当前状态: 英文模式 (ENGLISH) <<<")

    # ===== 方案3: GetKeyboardLayoutName =====
    kbd_name = ctypes.create_unicode_buffer(16)
    user32.GetKeyboardLayoutNameW(kbd_name)
    print(f"\n[方案3] GetKeyboardLayoutName = {kbd_name.value}")
    print(f"        0804=简体中文, 0409=英文")

    # ===== 方案4: 通过 WM_IME_CONTROL + IMC_GETCONVERSIONMODE =====
    # IMC_GETCONVERSIONMODE 不存在，但可以用 ImmGetImeMenuItems 或直接用方案2
    # 另一个方法：直接获取前台窗口的 IME 状态
    fg_hwnd = user32.GetForegroundWindow()
    fg_ime_hwnd = imm32.ImmGetDefaultIMEWnd(fg_hwnd)

    fdwConversion2 = ctypes.wintypes.DWORD()
    fdwSentence2 = ctypes.wintypes.DWORD()
    imm32.ImmGetConversionStatus(
        fg_ime_hwnd,
        ctypes.byref(fdwConversion2),
        ctypes.byref(fdwSentence2)
    )
    fg_conv = fdwConversion2.value
    fg_is_native = bool(fg_conv & IME_CMODE_NATIVE)
    print(f"\n[方案4] 前台窗口 ImmGetConversionStatus:")
    print(f"        fdwConversion = {fg_conv} ({fg_conv:#010x})")
    print(f"        IME_CMODE_NATIVE = {fg_is_native}")
    print(f"        >>> 前台窗口: {'中文模式' if fg_is_native else '英文模式'} <<<")

    return {
        "open_status": open_status,
        "conversion": conv,
        "is_native": is_native,
        "fg_is_native": fg_is_native,
    }


def continuous_monitor(wechat_hwnd):
    """持续监控模式变化，方便按 Shift 切换后观察"""
    print("\n" + "="*60)
    print("持续监控模式 - 请按 Shift 切换中英文，按 Ctrl+C 退出")
    print("="*60)

    user32 = ctypes.WinDLL('user32')
    imm32 = ctypes.WinDLL('imm32')

    ime_hwnd = imm32.ImmGetDefaultIMEWnd(wechat_hwnd)
    fg_hwnd = user32.GetForegroundWindow()
    fg_ime_hwnd = imm32.ImmGetDefaultIMEWnd(fg_hwnd)

    last_conv = None
    try:
        while True:
            # 微信窗口
            fdwConversion = ctypes.wintypes.DWORD()
            fdwSentence = ctypes.wintypes.DWORD()
            imm32.ImmGetConversionStatus(ime_hwnd, ctypes.byref(fdwConversion), ctypes.byref(fdwSentence))
            conv = fdwConversion.value
            is_native = bool(conv & 0x0001)

            # 前台窗口
            fdwConversion2 = ctypes.wintypes.DWORD()
            fdwSentence2 = ctypes.wintypes.DWORD()
            imm32.ImmGetConversionStatus(fg_ime_hwnd, ctypes.byref(fdwConversion2), ctypes.byref(fdwSentence2))
            fg_conv = fdwConversion2.value
            fg_is_native = bool(fg_conv & 0x0001)

            # IMC_GETOPENSTATUS
            WM_IME_CONTROL = 0x0283
            IMC_GETOPENSTATUS = 0x0005
            open_status = user32.SendMessageW(ime_hwnd, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0)

            now = time.strftime("%H:%M:%S")
            if conv != last_conv:
                mode_str = "中文" if is_native else "英文"
                fg_mode_str = "中文" if fg_is_native else "英文"
                print(f"[{now}] 微信IME: {mode_str} (conv={conv:#010x}) | 前台IME: {fg_mode_str} (conv={fg_conv:#010x}) | OpenStatus={open_status}")
                last_conv = conv

            time.sleep(0.3)
    except KeyboardInterrupt:
        print("\n监控结束。")


if __name__ == "__main__":
    wechat_hwnd = find_wechat_window()
    if not wechat_hwnd:
        print("错误: 未找到微信窗口，请先打开微信")
        sys.exit(1)

    print("="*60)
    print("微软五笔中英文模式检测测试")
    print("="*60)
    print(f"微信窗口: {wechat_hwnd:#x}")

    result = test_ime_detection(wechat_hwnd)

    print("\n")
    print("请确保当前微信窗口的输入栏是激活状态。")
    print("现在切换到微信窗口，然后按 Shift 切换中英文模式。")
    answer = input("是否进入持续监控模式？(y/n): ").strip().lower()
    if answer == 'y':
        continuous_monitor(wechat_hwnd)
