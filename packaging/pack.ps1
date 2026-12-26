# Puts the built program, its licence and a short read-me into packaging\dist\Bug-Eyed-<version>.zip
$ErrorActionPreference = 'Stop'
$dist = Join-Path $PSScriptRoot 'dist'
$app = Join-Path $dist 'Bug-Eyed'
Copy-Item (Join-Path $PSScriptRoot '..\LICENSE') (Join-Path $app 'LICENSE.txt')
Copy-Item (Join-Path $PSScriptRoot 'READ ME FIRST.txt') $app
$version = (Get-Item (Join-Path $app 'Bug-Eyed.exe')).VersionInfo.FileVersion
$zip = Join-Path $dist "Bug-Eyed-$version.zip"
if (Test-Path $zip) { Remove-Item $zip }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($app, $zip, 'Optimal', $true)
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
"$hash  $(Split-Path $zip -Leaf)" | Set-Content "$zip.sha256"
"$zip  $([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB"
