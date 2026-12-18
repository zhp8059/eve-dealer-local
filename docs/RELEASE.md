# 本地发布、校验与回退

本流程只生成本地文件。禁止自动推送、触发 GitHub 工作流或上传发布物。出现间歇崩溃的版本只可作为内部诊断包，在发行说明首行标明未解决问题。已有包不得原地重建。

## 1. 冻结本次输入

1. 核对 `native/Dealer.csproj` 的版本、窗口标题、请求标识、使用说明、迁移矩阵和交接页。执行 `git status --short`，确认改动归属。
2. 按[开发指南](DEVELOPMENT.md)在全新目录生成待测 EXE。按[验收规程](TESTING.md)记录最终 EXE 的 SHA256、输入摘要、每轮结果和未测项。重新编译后需要重新验收该二进制文件。
3. 运行 `git diff --check`。按文件名明确暂存，运行 `git diff --cached --check` 并审阅实际差异，只提交本版文件。不得夹带原工作区的 Python、流程或其他人的工作。
4. 记录应用提交 ID。核对从测试到提交之间没有新增应用代码、资源或构建参数变化。有变化先重新构建和测试。

## 2. 准备交付目录与源码

原开发工作区使用 `../../outputs`。以下在仓库根目录执行，沿用已验收的 `$exe` 以及项目中提取的 `$version`。`$revision` 须指向刚核对的提交。先确认 EXE 摘要与报告相同。示例拒绝已有目录和 ZIP，失败后保留现场，在新的试验目录排查。

```powershell
$ErrorActionPreference = 'Stop'
$revision = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw '无法取得提交' }
$outRoot = (Resolve-Path '../../outputs').Path
$folder = Join-Path $outRoot "csharp-$version"
$zip = Join-Path $outRoot "EVE-Dealer-CSharp-$version-local.zip"
if ((Test-Path -LiteralPath $folder) -or (Test-Path -LiteralPath $zip)) { throw '目标版本已存在' }
New-Item -ItemType Directory -Path $folder | Out-Null
$src = "EVE-Dealer-$version-source.zip"
$docs = 'PROJECT','DEVELOPMENT','ARCHITECTURE','MIGRATION','ROADMAP','TESTING','RELEASE','HANDOFF'
$paths = @('native','app.ico','icons.pack','IconCoverage.json','LICENSE','AGENTS.md') + @($docs | ForEach-Object { "docs/$_.md" })
git archive --format=zip -o (Join-Path $folder $src) $revision -- $paths
if ($LASTEXITCODE -ne 0) { throw '源码导出失败' }
Copy-Item -LiteralPath $exe -Destination (Join-Path $folder 'EVE-Dealer.exe')
Copy-Item -LiteralPath 'native/README.md' -Destination (Join-Path $folder '使用说明.md')
Copy-Item -LiteralPath 'IconCoverage.json','LICENSE' -Destination $folder
```

检查源码 ZIP 已包含项目、内嵌资源、许可、协作约定及八份开发文档。核对工作区中复制的说明、图标统计和许可与提交一致。另在交付目录准备三份 UTF-8 文本。

| 文件 | 最少应包含 |
|---|---|
| `CHANGELOG.md` | 本版新增、修复、兼容性和用户可见的行为变化 |
| `ReleaseNotes.md` | 预览或正式状态、阻断项、数据风险、升级和退回方式 |
| `TestReport.md` | 提交、版本、已验收 EXE 摘要、环境、测试结果、失败记录和未测项。不得附原始日志 |

## 3. 按白名单打包

仅在八个输入都已确认后执行。第九项是前八项的 SHA256 清单。即使应用运行后在交付目录创建了 `data`，也不能将其加入压缩包。

```powershell
$files = @('EVE-Dealer.exe',$src,'使用说明.md','CHANGELOG.md','ReleaseNotes.md','TestReport.md','IconCoverage.json','LICENSE')
$files | ForEach-Object {
    $hash = (Get-FileHash -LiteralPath (Join-Path $folder $_) -Algorithm SHA256).Hash
    "$hash  $_"
} | Set-Content -LiteralPath (Join-Path $folder 'SHA256SUMS.txt') -Encoding utf8
$files += 'SHA256SUMS.txt'
$archive = [IO.Compression.ZipFile]::Open($zip,'Create')
try {
    foreach ($file in $files) {
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,(Join-Path $folder $file),$file) | Out-Null
    }
} finally {
    $archive.Dispose()
}
```

## 4. 验收本地包

- 先列出外层 ZIP 的全部条目，严格匹配以上九个名称，不得有重复、子目录或额外文件。检查源码 ZIP 的文件清单，不得有 `bin`、`obj`、日志、数据库、用户配置、私钥和凭证。
- 在空目录完整解压两层 ZIP 并核对 CRC。读取 `SHA256SUMS.txt`，要求八个不同文件名逐一匹配 SHA256。再将解出的 EXE 摘要与原始验收报告比对。只验证包内清单无法证明打包的是受测 EXE。
- 根据提交核对源码和资源。按[开发指南](DEVELOPMENT.md)从干净的解压目录重新还原依赖和构建。复建验证可构建性，不能代替原 EXE 的自检。
- 记录外层 ZIP 的 SHA256 和路径。未通过校验时停用该包，保留失败证据，不覆盖历史包。仅文档更新时保留应用版本和所有既有应用包。

## 5. 回退与数据保护

1. 关闭程序，保留原安装目录和数据。新建空目录解压已知可用的前一版本。不要直接覆盖旧 EXE 或数据库。
2. 旧业务库、独立 SDE 和行情库可用备份窗口检查或恢复到新文件。副本通过完整性及业务回读后再选择使用。已有目标或对应日志文件时换新文件名。
3. `personal.db`、`blueprints.json`、`routes.json`、`route.txt` 和其他配置需另行备份。SQLite 有配套日志文件时保留整组文件，不能只拷贝活动中的主文件。手工文件和个人库不得加入发布包。
4. 在副本中核对角色隔离、物品数、蓝图流程、样本交易与路线。新版本数据无法被旧版识别时保留两套副本，禁止在唯一原件上尝试降级。凭证或配置缺失时不能用空文件替换。
