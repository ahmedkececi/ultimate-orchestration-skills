<#
.SYNOPSIS
    Windows equivalent of macOS `caffeinate -dimsu` — prevents idle sleep during
    unattended autonomous orchestration runs.

.DESCRIPTION
    Adapted from avenoxai/avenoxskills `skills/codex-fleet/scripts/Invoke-KeepAwake.ps1`
    (MIT License, Copyright (c) 2026 Avenox).

    Calls kernel32.dll `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`
    for the lifetime of this process so Windows does not enter idle sleep while
    autonomous orchestration workers are running. It does NOT override explicit
    sleep or laptop lid-close sleep, does NOT keep the display forced on, and
    makes zero persistent power-plan changes. On timeout, sentinel removal,
    Ctrl+C, or process termination, the `finally` block immediately restores
    normal idle sleep (`ES_CONTINUOUS`).

.PARAMETER SentinelFile
    Optional path to a sentinel file (for example `.orchestration/manager-lock.json`
    or a dedicated run marker). While this file exists, the sleep block remains
    active; as soon as the file is removed, the script releases the sleep block
    and exits cleanly. If the sentinel file does not exist at startup, the script
    exits immediately without holding a block.

.PARAMETER TimeoutMinutes
    Maximum duration in minutes to hold the sleep block. Default: 480 (8 hours),
    allowed range: 1 to 1440 (24 hours).

.EXAMPLE
    pwsh -NoProfile -File skills/autonomous-orchestration/scripts/keep_awake.ps1 -TimeoutMinutes 480

    Hold the idle-sleep block for up to 8 hours until stopped.

.EXAMPLE
    pwsh -NoProfile -File skills/autonomous-orchestration/scripts/keep_awake.ps1 -SentinelFile .orchestration/manager-lock.json -TimeoutMinutes 480

    Hold the idle-sleep block until the manager lock is released (removed) or 8 hours elapse.

.OUTPUTS
    KEEPAWAKE_ON until=<timestamp> timeout_minutes=<n> pid=<pid> [sentinel=<path>]
    KEEPAWAKE_OFF reason=<timeout|sentinel_removed|sentinel_missing>
#>
[CmdletBinding()]
param(
    [string]$SentinelFile = '',

    [ValidateRange(1, 1440)]
    [int]$TimeoutMinutes = 480
)

$ErrorActionPreference = 'Stop'

$isWin = ($env:OS -eq 'Windows_NT') -or ($PSVersionTable.Platform -eq 'Win32NT') -or ($IsWindows -eq $true)
if (-not $isWin) {
    throw 'This helper requires Windows (PowerShell 5.1+ or PowerShell 7+).'
}

if ($SentinelFile -and -not (Test-Path -LiteralPath $SentinelFile)) {
    Write-Output 'KEEPAWAKE_OFF reason=sentinel_missing'
    exit 0
}

if (-not ('AutonomousOrchestration.Power' -as [type])) {
    Add-Type -Namespace AutonomousOrchestration -Name Power -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern uint SetThreadExecutionState(uint esFlags);
'@
}

# Use decimal literals because PowerShell parses 0x80000000 as Int32 (-2147483648).
$ES_CONTINUOUS      = [uint32]2147483648  # 0x80000000
$ES_SYSTEM_REQUIRED = [uint32]1           # 0x00000001

$previous = [AutonomousOrchestration.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED)
if ($previous -eq 0) {
    Write-Error 'Failed to acquire idle-sleep block (SetThreadExecutionState returned 0).'
    exit 1
}

$until = (Get-Date).AddMinutes($TimeoutMinutes)
$sentinelInfo = if ($SentinelFile) { " sentinel=$SentinelFile" } else { '' }
Write-Output "KEEPAWAKE_ON until=$($until.ToString('yyyy-MM-dd HH:mm:ss')) timeout_minutes=$TimeoutMinutes pid=$PID$sentinelInfo"

$reason = 'timeout'
try {
    while ((Get-Date) -lt $until) {
        if ($SentinelFile -and -not (Test-Path -LiteralPath $SentinelFile)) {
            $reason = 'sentinel_removed'
            break
        }
        Start-Sleep -Seconds 15
    }
    Write-Output "KEEPAWAKE_OFF reason=$reason"
}
finally {
    [AutonomousOrchestration.Power]::SetThreadExecutionState($ES_CONTINUOUS) | Out-Null
}
