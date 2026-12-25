$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot 'web')
npm.cmd run dev
