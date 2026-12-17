# 验收规程

## 隔离自检

使用非生产数据库副本和只读公开行情样本。在 work/repo 下运行，输出目录不可包含用户数据。每次新建目录并复制待发 EXE。先确认 SDE 路径。

```powershell
$d=New-Item -ItemType Directory -Path ("../check-"+[guid]::NewGuid())
Copy-Item ../../outputs/csharp-0.9.53/EVE-Dealer.exe $d
$sde="$HOME/Desktop/eve-industry-desktop-windows/data/sde/sde-latest-jsonl.zip"
$argsList="--self-test ../live-market.db `"$sde`" ../public-prices093.json ../history095.json"
$p=Start-Process "$d/EVE-Dealer.exe" -WindowStyle Hidden -WorkingDirectory $PWD -ArgumentList $argsList -RedirectStandardOutput "$d/result.log" -RedirectStandardError "$d/error.log" -PassThru -Wait
$p.ExitCode
Get-Content "$d/result.log" -Tail 1
```

退出码 0 且日志末行为 PASS 才算一次通过。按物品 ID 比较日志四列数字行和本地 oldtrade.json。必须正好 47 条，ID 全匹配、数量一致，投入及净利润各自绝对差小于 0.005 ISK。样本与日志不随包分发。

## 测试矩阵

- 真实 SDE 54,142 项。校验版本、损坏、取消、回读、备份轮换及恢复隔离。全服均价 14,312 项，历史成交 410 行，数字仅对应当前样本。
- 贸易检查双站快照、最低成交量、挂单费用、过期回放、未来时间拒绝、批量取消及缓存隔离。工业检查缺价、材料取整、BPC 剩余流程和依赖冲突。
- 窗口测试 680×460 与 1240×780，检查排序、滚动及快速切换。性能记录机器、数据集、冷热启动、500 次切换和 5,000 行库存的 P95，目标选择 ≤15 ms、搜索 ≤30 ms、翻页 ≤40 ms。
- 正式版增加无 Python 和 SDK 的干净 Windows x64、125% 至 200% 缩放、断网与限流、换角、八小时内存和线程趋势。任何崩溃单独记录，禁止用成功重试覆盖失败。

## 0.9.53 阻断项

原配置 4 次中 1 次通过。另三次分别出现 SQLite 访问异常、types.jsonl 解析错误、typeMaterials.jsonl 参数越界。ZIP CRC 与两份 JSONL 独立逐行解析通过。环境变量禁用分层编译后 3 次通过。重建最终 EXE 后 3 次中 2 次通过，另一次退出码 -1073740791 且日志为空。两次成功运行均通过 47 条基线。根因未知。
