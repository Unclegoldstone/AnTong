$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Join-Path $PSScriptRoot '..\frontend')
if (-not (Test-Path -LiteralPath 'node_modules')) { throw '请先在 frontend 目录运行 npm ci 安装依赖。' }
npm run dev
