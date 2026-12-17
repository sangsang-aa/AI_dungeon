param(
    [string]$DesktopDir = "",
    [switch]$Preview
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

if ([string]::IsNullOrWhiteSpace($DesktopDir)) {
    $DesktopDir = [Environment]::GetFolderPath('Desktop')
}

$consoleBat = Join-Path $root 'scripts\launch_console.bat'
$trainBat   = Join-Path $root 'scripts\launch_train.bat'

foreach ($p in @($consoleBat, $trainBat)) {
    if (-not (Test-Path $p)) { throw "Launcher missing: $p" }
}

$shortcuts = @(
    @{ Name = 'EtGym Console.lnk'; Target = $consoleBat; HotKey = 'Ctrl+Alt+C'; Desc = 'EtGym Pygame console (Ctrl+Alt+C)' },
    @{ Name = 'EtGym Train.lnk';   Target = $trainBat;   HotKey = 'Ctrl+Alt+T'; Desc = 'EtGym train from scratch 100k (Ctrl+Alt+T)' }
)

if ($Preview) {
    Write-Output "PREVIEW (no COM, no files written). Desktop=$DesktopDir Root=$root"
    foreach ($s in $shortcuts) {
        Write-Output ("WOULD CREATE: {0} | HotKey={1} | Target={2} | WorkDir={3}" -f $s.Name, $s.HotKey, $s.Target, $root)
    }
    exit 0
}

# Real creation needs WScript.Shell COM (blocked in sandboxed agents; fine on a real desktop).
if (-not (Test-Path $DesktopDir)) {
    New-Item -ItemType Directory -Force $DesktopDir | Out-Null
}

$ws = New-Object -ComObject WScript.Shell
foreach ($s in $shortcuts) {
    $lnk = Join-Path $DesktopDir $s.Name
    $sc = $ws.CreateShortcut($lnk)
    $sc.TargetPath = $s.Target
    $sc.WorkingDirectory = $root
    $sc.HotKey = $s.HotKey
    $sc.Description = $s.Desc
    $sc.WindowStyle = 1   # normal window: training log must be visible
    $sc.Save()
    Write-Host "Created: $lnk  (HotKey=$($s.HotKey) -> $($s.Target))"
}

Write-Host "Done. Desktop=$DesktopDir"
