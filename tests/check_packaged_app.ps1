<#
Checks a packaged KinderSort.exe: sorts and exports the sample photos, then
opens the window twice and reports how long that took.

Usage: tests/check_packaged_app.ps1 -App dist/KinderSort.exe -Samples FOLDER -Output FOLDER
FOLDER comes from tests/make_sample_photos.py.
#>
param(
    [Parameter(Mandatory)] [string] $App,
    [Parameter(Mandatory)] [string] $Samples,
    [Parameter(Mandatory)] [string] $Output
)
$ErrorActionPreference = 'Stop'

$run = Start-Process $App -ArgumentList '--self-test', "$Samples/reference", "$Samples/events", $Output -PassThru
$null = $run.Handle  # Keeps the exit code readable after the process ends.
$peak = 0
$deadline = (Get-Date).AddMinutes(5)
while (-not $run.HasExited) {
    if ((Get-Date) -gt $deadline) { $run.Kill($true); throw 'Self-test timed out' }
    # The single-file build works in a child process, so look at every one.
    foreach ($process in Get-Process KinderSort -ErrorAction SilentlyContinue) {
        $peak = [Math]::Max($peak, $process.PeakWorkingSet64)
    }
    Start-Sleep -Milliseconds 100
}
Get-Content "$Output/kindersort_log.txt" -Encoding utf8
if ($run.ExitCode -ne 0) { throw "Self-test failed with code $($run.ExitCode)" }
foreach ($file in 'Eileen.docx', 'Eileen.pptx') {
    if (-not (Test-Path "$Output/_albums/$file")) { throw "$file is missing" }
}
'RESULT {0}: peak memory {1:N0} MB' -f $App, ($peak / 1MB)

foreach ($attempt in 1, 2) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    Start-Process $App
    $title = $null
    while (-not $title -and $clock.Elapsed.TotalSeconds -lt 90) {
        Start-Sleep -Milliseconds 50
        $title = (Get-Process KinderSort -ErrorAction SilentlyContinue).MainWindowTitle |
            Where-Object { $_ -like 'KinderSort v*' }
    }
    $seconds = $clock.Elapsed.TotalSeconds
    Get-Process KinderSort -ErrorAction SilentlyContinue | Stop-Process -Force
    if (-not $title) { throw 'The KinderSort window did not open' }
    'RESULT {0}: "{1}" opened in {2:N1} s (attempt {3})' -f $App, $title, $seconds, $attempt
    Start-Sleep 2
}
