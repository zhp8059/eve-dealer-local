param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc)) {
    throw "找不到 .NET Framework 4.x 的 csc.exe：$csc"
}

$icon = Join-Path $ProjectRoot "app.ico"
$source = Join-Path $ProjectRoot "tools\launcher\EveDealerLauncher.cs"
$outDir = Join-Path $ProjectRoot "build\launcher"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$out = Join-Path $outDir "EVE终极商人助手.exe"

& $csc /nologo /target:winexe /platform:anycpu `
    /codepage:65001 `
    "/out:$out" `
    "/win32icon:$icon" `
    /r:System.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll `
    "$source"
if ($LASTEXITCODE -ne 0) {
    throw "启动器编译失败（csc exit $LASTEXITCODE）"
}
Write-Host "启动器已生成：$out"
Write-Host "它是便携包外壳；最终发布时请用 tools/package_release.ps1 生成完整 ZIP。"
