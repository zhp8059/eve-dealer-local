param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$Zip
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$versionLine = Select-String -Path (Join-Path $ProjectRoot "app\__init__.py") `
    -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $versionLine) {
    throw "无法从 app/__init__.py 读取版本号"
}
$version = $versionLine.Matches[0].Groups[1].Value

& (Join-Path $PSScriptRoot "build_launcher.ps1") -ProjectRoot $ProjectRoot

$releaseRoot = Join-Path $ProjectRoot "build\release"
$stage = Join-Path $releaseRoot "EVE终极商人助手"
if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $stage | Out-Null

foreach ($name in @("app", "desktop", "runtime")) {
    $src = Join-Path $ProjectRoot $name
    if (-not (Test-Path -LiteralPath $src)) {
        throw "缺少发布所需目录：$src"
    }
    Copy-Item -LiteralPath $src -Destination $stage -Recurse
}
foreach ($name in @("app.ico", "config.json.example", "LICENSE", "README.md",
                    "启动EVE终极商人助手.bat")) {
    $src = Join-Path $ProjectRoot $name
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination $stage
    }
}

$launcher = Join-Path $ProjectRoot "build\launcher\EVE终极商人助手.exe"
if (-not (Test-Path -LiteralPath $launcher)) {
    throw "启动器不存在：$launcher"
}
Copy-Item -LiteralPath $launcher -Destination $stage

# 打包绝不带入用户配置、数据库、令牌、日志或本机缓存。
foreach ($name in @("config.json", "data", "logs")) {
    $bad = Join-Path $stage $name
    if (Test-Path -LiteralPath $bad) {
        Remove-Item -LiteralPath $bad -Recurse -Force
    }
}
Get-ChildItem -LiteralPath $stage -Recurse -Directory -Filter "__pycache__" |
    Remove-Item -Recurse -Force
Get-ChildItem -LiteralPath $stage -Recurse -File |
    Where-Object { $_.Extension -in ".pyc", ".pyo" } |
    Remove-Item -Force

$zipPath = $null
if ($Zip) {
    $zipPath = Join-Path $releaseRoot ("EVE终极商人助手_v{0}_portable.zip" -f $version)
    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    Compress-Archive -Path $stage -DestinationPath $zipPath -CompressionLevel Optimal
}

Write-Host "便携目录已生成：$stage"
Write-Host "版本：$version"
if ($zipPath) {
    Write-Host "发布 ZIP：$zipPath"
}
