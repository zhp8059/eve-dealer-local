# 本地开发与调试

Windows x64、.NET 10 SDK、WPF、系统 SQLite。开发用 SDK、NuGet 缓存和验证样本保存在仓库外。进入 work/repo 后运行 PowerShell。源码包解压后也从含 native 的目录执行。

```powershell
dotnet restore native/Dealer.csproj -r win-x64
dotnet build native/Dealer.csproj -c Debug
dotnet run --project native/Dealer.csproj -c Debug
```

本工作区已有依赖时可用下列本地命令。先核对目标版本，避免替换旧包。环境变量仅用于当前构建进程所在的终端。

```powershell
$env:DOTNET_CLI_HOME="$PWD/../.dotnet"
$env:NUGET_PACKAGES="$PWD/../.nuget"
$env:DOTNET_PROCESSOR_COUNT="1"
$env:DOTNET_TieredCompilation="0"
../sdk10/dotnet.exe publish native -m:1 -p:UseSharedCompilation=false -c Release --no-restore -o ../../outputs/csharp-0.9.53
```

- 若项目资产缺失，用同一 SDK 先 restore。图标依赖仓库根的 app.ico 和 icons.pack，Catalog.json.gz 位于 native。
- UI 故障从 Shell 的命令处理、异步回调及结果失效逻辑查起。价格异常核对所选数据库、站点、UTC 时间、缺价状态和回放开关。
- 编译器曾出现 CLR 内部错误。上面的单进程构建可作诊断。0.9.53 暂时禁用运行时分层编译，仍有异常退出。记录退出码、最后阶段、输入哈希及复现次数，先跨机器验证，再决定是否保留设置。
