#Requires -Version 7
# Пакует skills/logic в dist/logic.zip для загрузки в claude.ai и ChatGPT.
$ErrorActionPreference = 'Stop'

$src = Join-Path $PSScriptRoot 'skills/logic'
$dist = Join-Path $PSScriptRoot 'dist'
$zip = Join-Path $dist 'logic.zip'

New-Item -ItemType Directory -Force $dist | Out-Null
Remove-Item $zip -ErrorAction SilentlyContinue
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($src, $zip, [IO.Compression.CompressionLevel]::Optimal, $true)
$zip
