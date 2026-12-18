# EVE 工具集 · C# 开发指南

从含 `native/Dealer.csproj` 的源码根目录运行 PowerShell。应用程序当前为 **0.9.69 预览版**。新接手先看[交接记录](HANDOFF.md)，再用本页准备工作环境。测试与本地交付分别见[验收规程](TESTING.md)和[发布流程](RELEASE.md)。

## 1. 确认开发边界

Windows x64 上使用 .NET 10 SDK 和 WPF。本机复核环境使用 SDK 10.0.405。发布物包含 .NET 运行时，使用 Windows 自带 SQLite。Python 代码用于核对工作流和计算结果，启动 C# 应用不依赖 Python。

| 要核对的内容 | 入口 |
|---|---|
| 编译目标、版本和依赖 | `native/Dealer.csproj`，目标 `net10.0-windows`，运行时 `win-x64` |
| SQLite | `Microsoft.Data.Sqlite.Core` 10.0.1、`SQLitePCLRaw.provider.winsqlite3` 2.1.11 |
| 登录校验 | `Microsoft.IdentityModel.JsonWebTokens` 8.14.0 |
| 编译资源 | 根目录 `app.ico`、`icons.pack` 和 `native/Catalog.json.gz`。图标统计见 `IconCoverage.json` |

Git 工作区先执行下列检查。若使用源码 ZIP，跳过 Git 命令，保留解压后的相对路径。

```powershell
git status --short --branch
git log -3 --oneline
git diff --stat -- native docs
```

工作区可能已有其他人的 Python、测试和 CI 修改。先界定本次涉及的文件，检查调用方、测试样本和数据兼容性。不要清理未跟踪文件、重置工作区或对整个仓库暂存。

## 2. 还原与构建

选择下面一种还原方式，再执行共用构建命令。使用有写权限的独立开发目录，避免指向日常使用的 `data` 文件夹。

### 已安装 SDK 的新工作区

```powershell
$ErrorActionPreference = 'Stop'
$sdk = 'dotnet'
& $sdk --version
& $sdk restore native/Dealer.csproj -r win-x64
if ($LASTEXITCODE -ne 0) { throw '依赖还原失败' }
```

### 本地已有 SDK 与完整 NuGet 缓存

当前工作区的工具根目录是源码根目录的上一级。源码另行解压时将 `$toolsRoot` 指向已有的工具目录。这些目录不随源码分发。请在独立 PowerShell 会话使用本段设置，依赖缺失时改用上面的标准还原方式。

```powershell
$ErrorActionPreference = 'Stop'
$toolsRoot = (Resolve-Path ..).Path
$sdk = Join-Path $toolsRoot 'sdk10/dotnet.exe'
$env:DOTNET_CLI_HOME = Join-Path $toolsRoot '.dotnet'
$env:NUGET_PACKAGES = Join-Path $toolsRoot '.nuget/packages'
& $sdk --version
& $sdk restore native/Dealer.csproj -r win-x64 --source $env:NUGET_PACKAGES
if ($LASTEXITCODE -ne 0) { throw '离线还原失败，检查 SDK 和包缓存' }
```

### 共用构建与运行

```powershell
& $sdk build native/Dealer.csproj -c Debug --no-restore
if ($LASTEXITCODE -ne 0) { throw 'Debug 构建失败' }
```

交互调试时运行 `& $sdk run --project native/Dealer.csproj -c Debug --no-build`。首次启动会显示内嵌物品，默认吉他到艾玛，启动同步默认开启。仅做离线回归时直接执行下方发布和自检步骤，不必打开主窗口。

## 3. 生成待测 EXE

从项目文件读取版本，在源码目录外新建唯一的试验目录。此命令不会写入历史交付目录。继续在同一个 PowerShell 会话中执行[隔离自检](TESTING.md)。

```powershell
$project = [xml](Get-Content -LiteralPath native/Dealer.csproj -Raw -Encoding UTF8)
$version = ([string]$project.Project.PropertyGroup.Version).Split('-')[0]
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw '请核对项目版本' }
$trial = New-Item -ItemType Directory -Path ("../verify-$version-" + [guid]::NewGuid())
$publishDir = Join-Path $trial.FullName 'publish'
& $sdk publish native/Dealer.csproj -c Release -r win-x64 --no-restore -o $publishDir
if ($LASTEXITCODE -ne 0) { throw 'Release 发布失败' }
$exe = Join-Path $publishDir 'EVE-Dealer.exe'
Get-FileHash -LiteralPath $exe -Algorithm SHA256
```

遇到编译器或分析器间歇异常时，记录完整版本和首个报错。可在新试验目录用 `-m:1 -p:UseSharedCompilation=false` 对照。项目文件已暂时关闭分层编译。`DOTNET_PROCESSOR_COUNT`、处理器亲和性等试验要单独记录，不能与默认调度的验收次数合并。

## 4. 从哪里开始改

| 需求 | 先看 | 最小回归 |
|---|---|---|
| 启动、同步、切换数据源 | `Shell.xaml.cs` 的 `Main`、`StartSync`、`Synchronize` | 空目录启动、恢复路线、断网、取消、切回旧库 |
| 物品与配方 | `Sync.Parse`、`Sync.Import`、`Data.ReadCatalog` | 新旧版本、损坏包、中途取消、导入后回读 |
| 贸易与历史 | `Data.Scan`、`Trade.Match`、`ListingPlan.Estimate`、`Shell.FillHistory` | 单品与装货分开，47 条基线、过期与未来时间、取消续跑 |
| 制造、研究与排程 | `Materials`、`ProductionChain.cs`、`Schedule.cs`、`Research.cs`、`Invention.cs` | 缺价、取整、BPC 剩余流程、同一库存只抵扣一次 |
| 角色、资产、蓝图与任务 | `Login.Verify / CheckActive / FetchInventory`、`PersonalSnapshot<T>.Download / Save`、`JobRow.Occupied`、`Holding.Read`、`IndustryJob.Read` | 同号蓝图、任务过期、拒绝回调、401 / 403、换角后迟到响应、重号容器、旧快照拒绝、空列表确认、拷贝零流程、只有一张表的个人库 |
| 数据保护 | `Backup.Inspect`、`Backup.Copy`、`Backup.SaveStatic` | 目标已存在、备份不可读、取消、恢复到新文件 |

对照[架构与数据](ARCHITECTURE.md)确认读写边界。在 `native/Checks.cs` 留下能复现本次差异的断言，保持 UI 线程只负责交互与结果提交。长操作要响应取消，返回时复核角色、数据源或路线仍与请求一致。

## 5. 交接前

- 核对变更涉及的每个调用点，运行 `git diff --check`。记录测试输入、EXE 摘要、失败阶段和未测场景。
- 更新[迁移矩阵](MIGRATION.md)和[交接记录](HANDOFF.md)。应用改版时同步项目版本、窗口标题、ESI 请求标识、用户说明和验收表。
- 每个应用版本独立测试、提交和本地打包。文档勘误保持应用版本不变，已生成的 ZIP 原样保留。只做本地提交，不自动推送。
