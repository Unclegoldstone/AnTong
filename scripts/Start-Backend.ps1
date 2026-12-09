param([string]$Python = "$env:USERPROFILE\anaconda3\envs\AnTong\python.exe")
$ErrorActionPreference = 'Stop'
# 使用现有 AnTong 环境；也可通过 -Python 指定其他环境的解释器。
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw '未找到 AnTong Python，请通过 -Python 指定已安装依赖的解释器。' }
Set-Location -LiteralPath (Join-Path $PSScriptRoot '..\backend')
& $Python main.py
