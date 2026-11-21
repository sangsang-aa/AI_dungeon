param(
    [string]$Title = "Enter the Gungeon",
    [int]$IntervalMs = 1000
)

$ErrorActionPreference = "SilentlyContinue"

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class EtgFocus {
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr hWnd, bool altTab);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool attach);
}
'@

Write-Host "keep_etg_focus: title='$Title' interval=${IntervalMs}ms"
while ($true) {
    $hwnd = [EtgFocus]::FindWindow($null, $Title)
    if ($hwnd -ne [IntPtr]::Zero) {
        [EtgFocus]::ShowWindow($hwnd, 9) | Out-Null
        [EtgFocus]::BringWindowToTop($hwnd) | Out-Null
        [EtgFocus]::SwitchToThisWindow($hwnd, $true)

        $fg = [EtgFocus]::GetForegroundWindow()
        if ($fg -ne $hwnd) {
            $pid = 0
            $fgThread = [EtgFocus]::GetWindowThreadProcessId($fg, [ref]$pid)
            $myThread = [EtgFocus]::GetCurrentThreadId()
            if ($fgThread -ne 0) {
                [EtgFocus]::AttachThreadInput($fgThread, $myThread, $true) | Out-Null
                [EtgFocus]::SetForegroundWindow($hwnd) | Out-Null
                [EtgFocus]::AttachThreadInput($fgThread, $myThread, $false) | Out-Null
            }
        }
    }
    Start-Sleep -Milliseconds $IntervalMs
}
