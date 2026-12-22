param(
    [Parameter(Mandatory)][int]$GamePid,
    [Parameter(Mandatory)][string]$OutputPath,
    [int]$Seconds = 240
)

# Observe one process only. A restart starts a new series.
$ErrorActionPreference = "Stop"
if (Test-Path -LiteralPath $OutputPath) { throw "Choose a new output path" }
$game = Get-Process -Id $GamePid
if ($game.ProcessName -ne 'EtG') { throw "Expected EtG" }
$clock = [Diagnostics.Stopwatch]::StartNew()
while (!$game.HasExited -and $clock.Elapsed.TotalSeconds -lt $Seconds) {
    $mem = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
    $gpu = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory -Filter "Name LIKE 'pid_${GamePid}_%'"
    $engines = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Filter "Name LIKE 'pid_${GamePid}_%'"
    $proc = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -Filter "IDProcess=$GamePid"
    $game.Refresh()
    if ($game.HasExited) { break }
    [pscustomobject]@{
        utc = [DateTime]::UtcNow.ToString("o")
        pid = $GamePid
        cpu_s = $game.TotalProcessorTime.TotalSeconds
        private_bytes = $game.PrivateMemorySize64
        working_set = $game.WorkingSet64
        page_faults_s = $proc.PageFaultsPersec
        available_mb = $mem.AvailableMBytes
        commit = $mem.CommittedBytes
        limit = $mem.CommitLimit
        pages_in_s = $mem.PagesInputPersec
        pages_out_s = $mem.PagesOutputPersec
        gpu_dedicated = ($gpu | Measure-Object DedicatedUsage -Sum).Sum
        gpu_shared = ($gpu | Measure-Object SharedUsage -Sum).Sum
        gpu_max_engine_pct = ($engines | Measure-Object UtilizationPercentage -Maximum).Maximum
    } | Export-Csv -LiteralPath $OutputPath -Append
    Start-Sleep -Seconds 2
}
