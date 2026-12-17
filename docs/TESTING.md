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

### 0.9.53 诊断构建（2026-12-18）

启动、SDE 校验、导入、取消测试和交易基线阶段写入标准错误。诊断 EXE SHA256 为 F66F9C2DCD9F8741F4C27957C806135888D61BC77D53AB1607E93316FC79B997。10 次独立目录自检中，第 3 次在首次导入的「写入物品名称」阶段退出 -1073741819（0xC0000005），堆栈为 StaticInsert.Add → ExecuteNonQuery → winsqlite3.sqlite3_step。其余 9 次均退出 0、PASS 且 47 条对照通过。前后 EXE 与输入摘要一致。最长连续通过 7 次，未达标。

仓库外临时程序分两个进程运行，每项循环 10 次。Sync.Parse 读取 54,142 项、StaticInsert 内存库六列合成数据每轮写入并回读计数 54,142 均通过。未覆盖真实名称、磁盘事务及完整导入组合，不能确定根因。下一步用真实物品对比磁盘和内存批写，并在独立 Windows 主机复测。

### 0.9.53 对照实验

真实 54,142 项按 ID 排序，内存库和临时磁盘库各 10 轮写入及六列回读匹配。诊断版只在进程设置 DOTNET_PROCESSOR_COUNT=1 后 10 次完整自检仍有第 7 次访问冲突，其余 9 次通过 47 条对照。没有将此设置加入项目。

### 0.9.54 内部测试

首轮自检依赖控件位置，新增复选框导致类型转换失败。第二轮按折叠控件类型查找时存在多个匹配。已改为按包含表格的折叠控件查找。第二轮第 1 次在取消测试的导入期间提示 type_materials 第 4716 条唯一键冲突，原始 4909 对应材料 34 至 39 各出现一次。保留约束，不忽略重复。未确定根因。

前两轮各 10 次。首轮控件转换失败 8 次，另有 JSON 解析异常和 type_materials 写入 SQLite Error 11 各 1 次。第二轮控件匹配失败 9 次，唯一键冲突 1 次。第三轮 9/10 通过，第 5 次 blueprints.jsonl 第 5083 行 activity_materials 写入出现 SQLite Error 11。以上均为中间构建。最终构建改用选中行并补充批次计数断言。

最终 EXE E6AC8702C6CAE3885D269AD64F5694D27ECE511DBFBAECAEAFE2ED9A7AAE2711，隔离运行 7/10 通过，7 次均通过 47 条基线。第 4 次备份或回读旧测试库时出现 NullReferenceException，替换停止。第 5 次最后阶段为解析物品与分组，退出 -1073740791。第 9 次 blueprints.jsonl 第 651 行 activity_skills 写入 SQLite Error 11。输入及 EXE 摘要前后一致。仍阻断发布。未做真实在线批量、手动多选交互及另一台 Windows 验证。

### 0.9.54 打包后处理器亲和性对照

同一 EXE 和五份样本与基线的 SHA256 与原测试一致。仅在独立 PowerShell 测试进程将 ProcessorAffinity 设为 1，并逐个确认子进程继承掩码，即限定逻辑处理器 0。按上方隔离规程 10/10 退出 0、PASS、47 条对照通过（../affinity054）。原默认调度仍为 7/10。原第 4 次异常发生在 Backup.Copy → ReadStatic → ReadCatalog → Utf8JsonReader.GetString。未修改程序亲和性。本次结果不能证明硬件故障或排除应用问题。下一步换逻辑处理器及默认调度做交错对照，仍需独立 Windows 复核。

交错对照（../cross054）：同一 0.9.54 内部 EXE 及同一批输入，奇数次默认调度，偶数次限逻辑处理器 16，子进程掩码逐次确认。两组各 5/5 通过，每次 47 条匹配。与原默认 7/10 分开记录，不能据此归因或通过默认调度连续 10 次门槛。下一轮使用默认调度连续运行。

默认调度连续复测（../default054）：原包同一 EXE 与样本 9/10 通过。第 1 次在第二次导入精炼数据时于 sqlite3_step 访问冲突 -1073741819，尚未触发星门阶段的取消。后 9 次各匹配 47 条，未满足连续 10 次。

打包后防护改动（../guard054，未替换发布包）：替换旧库前校验临时 SQLite 库完整性、类型、物品表计数和目录逐项回读。首次 publish 出现分析器 AD0001 越界警告，另做非增量 Release build 为 0 警告 0 错误。诊断 EXE 默认调度 2/2 通过，各匹配 47 条，仅验证防护路径，未证明崩溃已解决。

### 0.9.55 内部测试

EXE SHA256 FBC9062B8E8C155B0C6C27101431BB264D76BAD5BF92678D2EE200FAABA43E5C。默认调度下连续 10/10 个隔离目录退出 0、PASS，逐次比对 47 条即时交易全部匹配。输入与 EXE 哈希前后一致。挂单样本新增净利润与体积收益等值边界、三项下限分别超出时排除的检查。已执行临时库完整性和物品目录回读。未单独实测非零下限下共享预算重报价、人工多缩放布局或独立 Windows。满足本机连续自检门槛，历史间歇故障原因仍不明，暂缓公开发布。

### 0.9.56 内部测试

EXE SHA256 AD71925471AEC282F6B24CD2DEB0C1299BD7CD46CCB893D8313B7AD221F22A45。默认调度 9/10 通过。第 4 次首次导入精炼产出时在 sqlite3_step 访问冲突 -1073741819，未到排行检查。其余 9 次均逐行验证即时交易三种降序排行、同值 ID 次序及恢复计算顺序，退出 0、PASS，47 条基线匹配。输入及 EXE 哈希前后一致。未单测搜索切换、挂单及装货排行、多缩放和独立 Windows。仍阻断发布。

### 0.9.57 内部测试

原 7cde78d 独立提取精炼读取与写入路径，单进程创建 10 个独立磁盘库，每轮 47,695 行 type_materials，完整性检查通过。未复现原故障，未覆盖完整导入。

EXE SHA256 18D63B0B8AD4764B790AE760B71D7AF70DAA9BA290AC992328705CFF089711DD。默认调度下 9/10 通过，9 次均验证同价合并、累计 17 件 44 ISK、加权均价与买盘，47 条基线匹配。第 8 次退出 1，Checks 直接调用 ReadStatic → ReadCatalog 发生 JSON 解析错误，数组索引 19999。最后阶段日志为临时库校验，堆栈不含 Import，不能断定是首次回读失败。输入及 EXE 哈希前后一致。未验证独立 Windows 和人工缩放。仍阻断发布。

### 0.9.58 内部测试

基于 c8a8d32 的独立程序重新导入 SDE，在同一进程内从临时库重复读取 catalog.items 40 次，压缩字节 SHA256 相同，逐项反序列化结果匹配。未复现此前故障，仍需独立 Windows 复核。

EXE SHA256 630722E2CC64E4EC9CC6FA10D1108885AB16CE969138090AFFB8B8F47366877C。默认调度 10/10 通过，退出 0、PASS、47 条基线匹配，输入及 EXE 摘要前后一致。新增边际策略切换商品、资金不足缩量、跨档起订及独立快照策略测试。未验证极深订单性能、在线行情或独立 Windows。历史间歇故障仍阻断发布。
