using System;
using System.Runtime.InteropServices;

public class SetWinStyle
{
    [DllImport("user32.dll", SetLastError = true)]
    static extern IntPtr SetWindowLongPtr(IntPtr hWnd, int nIndex, IntPtr dwNewLong);

    [DllImport("user32.dll", SetLastError = true)]
    static extern IntPtr GetWindowLongPtr(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    const int GWL_STYLE = -16;
    const long WS_THICKFRAME = 0x00040000;

    // SetWindowPos flags
    const uint SWP_FRAMECHANGED = 0x0020;
    const uint SWP_NOMOVE = 0x0002;
    const uint SWP_NOSIZE = 0x0001;
    const uint SWP_NOZORDER = 0x0004;
    const uint SWP_NOOWNERZORDER = 0x0200;

    public static void Main(string[] args)
    {
        if (args.Length < 1)
        {
            Console.WriteLine("ERR:no_hwnd");
            Environment.Exit(1);
        }

        IntPtr hwnd = (IntPtr)long.Parse(args[0]);

        // Read current style
        IntPtr current = GetWindowLongPtr(hwnd, GWL_STYLE);
        long style = current.ToInt64();

        // Add WS_THICKFRAME if not present
        if ((style & WS_THICKFRAME) == 0)
        {
            style |= WS_THICKFRAME;
            SetWindowLongPtr(hwnd, GWL_STYLE, (IntPtr)style);

            // CRITICAL: Must call SetWindowPos with SWP_FRAMECHANGED after changing window style
            // Without this, the frame change does NOT take effect
            SetWindowPos(hwnd, IntPtr.Zero, 0, 0, 0, 0,
                SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER);

            Console.WriteLine("OK:WS_THICKFRAME_ADDED");
        }
        else
        {
            Console.WriteLine("OK:WS_THICKFRAME_ALREADY_PRESENT");
        }
    }
}
