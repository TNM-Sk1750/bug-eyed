# Unpacks the finished zip somewhere new and runs it the way a new user would. For a clean machine
# (GitHub's); -CheckOnly leaves out starting the window, for a PC where Bug-Eyed is already running.
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$zip = Get-Item (Join-Path $PSScriptRoot 'dist\Bug-Eyed-*.zip')
$try = Join-Path ([IO.Path]::GetTempPath()) ("bugeyed-try-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
Expand-Archive $zip.FullName $try
$exe = Join-Path $try 'Bug-Eyed\Bug-Eyed.exe'
$env:BUGEYED_DATA = Join-Path $try 'data'
function Fail($text) { Write-Output "::error::$($text -replace "`r?`n", ' | ')"; exit 1 }

$out = Join-Path $try 'check.json'
$p = Start-Process $exe -ArgumentList '--check', "`"$out`"" -PassThru
if (-not $p.WaitForExit(120000)) { $p.Kill(); Fail 'the self check never finished' }
if (-not (Test-Path $out)) { Fail 'the self check wrote nothing' }
$check = Get-Content $out -Raw
if ($check -match 'FAILED') { Fail $check }
'Self check: every Windows piece is there.'

if (-not $CheckOnly) {
    $log = Join-Path $env:BUGEYED_DATA 'Settings\errors.log'
    $p = Start-Process $exe -PassThru
    Start-Sleep 45
    $p.Refresh()
    if (Test-Path $log) { Fail (Get-Content $log -Raw) }
    if ($p.HasExited) { Fail 'it closed by itself' }
    if ($p.MainWindowTitle -ne 'Bug-Eyed') { Fail "its window did not open (title: '$($p.MainWindowTitle)')" }
    'First start: the window opened and there were no errors.'
    Start-Process $exe -ArgumentList '--quit' -Wait
    if (-not $p.WaitForExit(60000)) { $p.Kill(); Fail 'it would not close' }
    if (Test-Path $log) { Fail (Get-Content $log -Raw) }
    'Closed cleanly.'
}
Remove-Item $try -Recurse -Force -ErrorAction SilentlyContinue
