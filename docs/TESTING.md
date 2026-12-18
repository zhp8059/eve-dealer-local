# 验收规程与历史结果

**0.9.69 仅供内部诊断。** 最终 EXE 默认调度验收 8/10，第 8 轮备份回读目录解析失败，第 10 轮蓝图材料写入失败。历史访问冲突与读写异常尚未在独立 Windows 环境完成复核。新测结果单独列出，保留失败轮次、退出码和复现条件。

## 1. 准备隔离环境

按[开发指南](DEVELOPMENT.md)生成 `$exe`，或显式指定已有待测 EXE 的绝对路径。每次在新目录复制一份 EXE。使用隔离的 Windows 桌面会话，输出及临时目录不得包含生产库。WPF 自检会创建窗口并分发事件。

| 命令位置 | 内容 | 触发的检查 |
|---|---|---|
| `--self-test` | 单独运行 | 模拟身份、独立个人资产、蓝图与任务、离线目录和基础计算 |
| 第 1 个路径 | `live-market.db` | 只读行情样本和贸易窗口。此样本还需包含工艺、路线等测试数据 |
| 第 2 个路径 | `sde-latest-jsonl.zip` | 静态数据导入、备份、回读、取消及模拟旧库 |
| 第 3 个路径 | `public-prices093.json` | 全服均价与估价 |
| 第 4 个路径 | `history095.json` | 历史成交解析 |
| 外部对照 | `oldtrade.json` | 由 PowerShell 对比，不能作为第 5 个路径传给应用 |

参数按顺序传递，后续路径不能跳过前面的槽位。原始样本、真实数据库和运行日志都不在源码包内。没有固定样本时只能报告基础检查，不能据此声称完成 47 条回归。

## 2. 可复现的自检

以下示例使用 PowerShell 7。先定义一次启动函数，再按需要运行基础或完整检查。每次会生成独立目录，进程失败时先保留现场。运行中不要改动输入。

```powershell
$ErrorActionPreference = 'Stop'
function Invoke-DealerCheck([string]$ExePath, [string[]]$Samples = @()) {
    $folder = New-Item -ItemType Directory -Path ("../check-" + [guid]::NewGuid())
    $binary = Join-Path $folder.FullName 'EVE-Dealer.exe'
    Copy-Item -LiteralPath $ExePath -Destination $binary
    $stdout = Join-Path $folder.FullName 'result.log'
    $stderr = Join-Path $folder.FullName 'error.log'
    $arguments = @('--self-test')
    foreach ($sample in $Samples) {
        $arguments += '"' + (Resolve-Path -LiteralPath $sample).Path + '"'
    }
    $process = Start-Process -FilePath $binary -WindowStyle Hidden -WorkingDirectory $folder.FullName `
        -ArgumentList $arguments -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru -Wait
    $lines = @(Get-Content -LiteralPath $stdout -Encoding UTF8)
    Write-Host "目录 $folder  退出码 $($process.ExitCode)"
    if ($process.ExitCode -ne 0 -or $lines.Count -eq 0 -or $lines[-1] -cne 'PASS') {
        throw "自检未通过，请检查 $stdout 和 $stderr"
    }
    $lines
}
```

**基础检查**可执行 `Invoke-DealerCheck -ExePath $exe | Select-Object -Last 1`。应用的阶段标记也会写到标准错误，不能仅凭该文件非空判失败。

**完整对照**使用以下脚本。本机从仓库根目录运行时，公开样本在上一级，SDE 在旧版公开数据目录。其他环境先改前两行，路径可以包含空格。所有样本都必须是非生产副本。

```powershell
$sampleRoot = (Resolve-Path ..).Path
$sde = Join-Path $HOME 'Desktop/eve-industry-desktop-windows/data/sde/sde-latest-jsonl.zip'
$samples = @("$sampleRoot/live-market.db", $sde, "$sampleRoot/public-prices093.json", "$sampleRoot/history095.json")
$baseline = Join-Path $sampleRoot 'oldtrade.json'
$inputs = @($exe, $baseline) + $samples
$before = Get-FileHash -LiteralPath $inputs -Algorithm SHA256
$expected = Get-Content -LiteralPath $baseline -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
if ($expected.Count -ne 47) { throw '基线文件不匹配' }
$lines = @(Invoke-DealerCheck -ExePath $exe -Samples $samples)
$actual = @($lines -cmatch '^\d+,\d+,-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?$')
if ($actual.Count -ne 47) { throw "交易行数错误 $($actual.Count)" }
$seen = @{}
foreach ($line in $actual) {
    $id, $qty, $cost, $net = $line.Split(',')
    if ($seen.ContainsKey($id) -or !$expected.ContainsKey($id)) { throw "重复或未知 ID $id" }
    $seen[$id] = $true
    $ref = $expected[$id]
    $culture = [Globalization.CultureInfo]::InvariantCulture
    if ($ref.Count -ne 3 -or [long]$qty -ne [long]$ref[0] -or
        [Math]::Abs([decimal]::Parse($cost,$culture) - [decimal]$ref[1]) -ge 0.005d -or
        [Math]::Abs([decimal]::Parse($net,$culture) - [decimal]$ref[2]) -ge 0.005d) {
        throw "交易结果偏差，物品 ID $id"
    }
}
$after = Get-FileHash -LiteralPath $inputs -Algorithm SHA256
if (Compare-Object $before $after -Property Path,Hash) { throw '测试期间输入发生变化' }
"PASS 47/47  EXE SHA256 $($before[0].Hash)"
```

四列依次是物品 ID、数量、投入、净利润。ID 集合和数量必须完全相同，两个金额各自的绝对误差必须小于 0.005 ISK。保留数组包装 `@(...)`，避免单行输出让 `-match` 返回布尔值。阶段日志与样本摘要保存在仓库外，报告只写脱敏结果。

## 3. 验收矩阵

| 检查面 | 必测情形及判定 |
|---|---|
| 目录与 SDE | 现有样本含 54,142 项物品、14,312 项均价、410 条成交。新样本先建独立基线。覆盖损坏包、取消、回读、七份备份轮换与恢复到新文件 |
| 贸易 | 双站完整性、单边报价、最低成交量、费用、未来时间拒绝、过期回放、缓存隔离、批量取消续跑、四种装货策略和排行还原 |
| 工业 | 缺价不当零、材料取整、BPC 剩余流程、依赖和槽位、库存只抵扣一次 |
| 角色与资产 | 同实例 ID 跨角色与军团隔离、权限不足、身份切换、重复实例、旧快照、空快照和容器循环。模拟响应验证分页、缓存变化、异常、取消及回滚。真实浏览器与 ESI 单独验收 |
| 窗口 | 680×460 和 1240×780，检查滚动、排序、快速切换。实际设备验证 125% 至 200% 缩放 |
| 性能 | 记录机器、数据集、冷热启动、500 次切换及 5,000 行库存。P95 目标为选择 ≤15 ms、搜索 ≤30 ms、翻页 ≤40 ms |
| 正式版 | 干净 Windows x64，无 Python、SDK 和旧库，验证断网、限流、换角、升级回退，以及八小时内存和线程趋势 |

## 4. 稳定性判定

按同一 EXE、同一组输入、默认调度连续运行 10 次。每次建新目录，单列退出码、末阶段、PASS 及 47 条比对结果。失败后继续诊断要保留原编号，不能用后续成功覆盖。临时设置处理器亲和性、分层编译或更换 SDK 的结果单独统计。

若发生异常，先比较输入和二进制摘要，再按 JSONL 解析、SQLite 批写、目录解压回读、备份验证分段复现。用相同 EXE 在另一台 Windows 机器复核。一次 10/10 只证明这组条件下的结果。正式发布还要完成异常复盘和跨机验收。

## 5. 开发文档复核 · 0.9.65 源码包

这次复核检查开发者能否从归档源码复现流程，和下方归档 EXE 的十轮验收分开统计。

| 操作 | 实测结果 |
|---|---|
| 归档核对 | 外层 9 个条目，8 项文件摘要与本地清单一致。源码包包含八份开发文档及编译资源 |
| 独立目录复建 | 从原 `0.9.65` 源码 ZIP 解压，改用实际工具根目录和 `.nuget/packages` 缓存，SDK 10.0.405。Debug 构建 0 警告、0 错误，Release 发布成功 |
| 新建 EXE | SHA256 `D46D5F3D92593F412C24ADF98B5FCAFFC08B14CF24A562B6C95C44499A190B09`，与归档 EXE 分开保存 |
| 新建 EXE 自检 | 基础 1 次、完整 1 次，均退出 0 且末行 PASS，完整检查按 ID 对照 47/47 通过，输入摘要未变 |
| 临时打包演练 | 使用独立目标目录和模拟报告，解压核对两层归档、EXE、8 个摘要及提交中的源码。重复创建同一目标被拒绝 |

未在第二台机器、无依赖缓存的环境或真实账号下执行。未替换原有应用包。

## 6. 历史版本证据

### 0.9.53 阻断项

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

### 0.9.59 内部测试

EXE SHA256 C4FAD026438C286176E10CFF9EA3FEC3E5B0E02F70A6ACE06E5D6A9B73E72CA6。10 次默认调度隔离测试中 8 次退出 0、PASS 且 47 条基线匹配。第 2 次在 Backup.SaveStatic → ReadCatalog 的 JSON 字符串解析时访问冲突 -1073741819。第 3 次最后记录为导入精炼产出，标准输出仅一行计时、无 PASS，汇总脚本对单行文本误用匹配结果，未保存退出码。修正数组读取后按原编号完成第 4–10 次。前后输入及 EXE 哈希一致。未覆盖失败记录。

本机 i9-13980HX，千档单商品合成卖盘按每档 1 件、单价 1 到 1000，买价 1001。边际追加与全量撮合相等，10 次计时 57–63 ms，中位数 58 ms。覆盖 28 组资金和货舱组合、同分、起订回退、利润下限、取消及四种策略筛选。未验证真实全市场负载、人工多缩放与独立 Windows。仍阻断公开发布。

### 0.9.60 内部测试

EXE SHA256 546D07F7E2EF5AC2C03E59B4F7BFCDA0F45581E83484B80BD19B6B5CE9190C40。默认调度 10/10 通过，退出 0、PASS、47 条交易基线匹配。输入及 EXE 摘要前后一致。离线模拟签名身份，核对两角色权限差异、部分申请未返回、未列出权限展示及错误受众拒绝。未操作真实账户，未验证在线回调、手动删除交互或独立 Windows。历史间歇故障仍阻断发布。

### 0.9.61 内部测试

EXE SHA256 E70FB8300F36A2845CC27B1349DB38859C7ECA66605C3F521F90DE253F7D4A80。默认调度 10/10 通过，退出 0、PASS、47 条交易基线匹配。输入及 EXE 摘要前后一致。模拟两角色，在 WPF 控件上测试默认空选、四项预设、清空、切换角色清空申请项以及移除单个验证记录。未实测在线登录、真实私人数据、人工缩放及独立 Windows。历史间歇故障仍阻断发布。

### 0.9.62 内部测试

EXE SHA256 1B20A6D55B67ADC7E70371C9931FEC24A85850DC971F403AD7E1AA7E3C2016A1。默认调度 10/10 通过，退出 0、PASS、47 条交易基线匹配。输入及 EXE 摘要前后一致。两个角色与军团共用相同实例 ID 的离线样本验证个人资产、容器位置、空结果和 WPF 单角色列表。全库库存、蓝图和排程回归通过。未实测在线登录、真实私人数据、人工缩放及独立 Windows。历史间歇故障仍阻断发布。

### 0.9.63 内部测试

EXE SHA256 1FDCD2F62F91404AFCAFE009D0FBD360EBF47083707F5BA6DD48287CBBB8A9E2。默认调度 8/10 通过，退出 0、PASS、47 条交易基线匹配。输入及 EXE 摘要前后一致。第 1 次物品与分组解析时 JsonDocument.TryGetNamedPropertyValue 越界。第 4 次 blueprints.jsonl 第 1836 行写入 activity_skills 出现 SQLite Error 11。两次退出 1。成功运行验证两角色共用蓝图 ID 时占用、流程及位置隔离，空列表、错误角色拒绝、全库和个人资产回归。未实测在线登录、真实私人数据、人工缩放及独立 Windows。历史间歇故障仍阻断发布。

### 0.9.64 内部测试

EXE SHA256 B54EF17AFCD5810139759F5B99101A3BBD09455BF0DE7106941A2BF6A4685C84。默认调度 9/10 通过，退出 0、PASS、47 条交易基线匹配。输入及 EXE 摘要前后一致。第 6 次第二轮导入精炼产出时 sqlite3_step 访问冲突 -1073741819。成功运行验证同号任务、其他安装者与不同军团、空列表及 WPF 个人和军团切换。未实测在线登录、真实私人数据、人工缩放及独立 Windows。历史间歇故障仍阻断发布。

### 0.9.65 内部测试

EXE SHA256 0428920D1411FD4A7E78A16CA40D7194D0277782602F8E7B423DFA4CCEC751A0。默认调度 10/10 通过，退出 0、PASS、47 条交易基线匹配。输入及 EXE 摘要前后一致。临时 SQLite 库验证两角色相同实例 ID、容器归属、拒绝旧记录和重复实例、单角色空数组替换。未实测文件选择与确认对话框、在线登录、真实私人数据、人工缩放及独立 Windows。历史间歇故障仍阻断发布。

### 0.9.66 内部测试

SDK 10.0.405。初次 Release 编译时出现两次分析器 AD0001 警告，该构建仅做基础自检，未打包。补充回读故障测试后，以 `-m:1 -p:UseSharedCompilation=false` 构建和发布，无警告、无错误。更换编译进程与新增断言同时发生，不能据此推定警告原因。

最终 EXE SHA256 `E26C70AF0701368066662CA62CC637BAA96A6D5E4E1876F533D5D188345D2701`。基础自检 1 次通过。默认调度完整验收 10/10 通过，编号 1 至 10 均退出 0，末阶段 trade baseline，标准输出末行 PASS，各 47/47。EXE、行情、SDE、均价、历史及对照样本摘要前后一致。记录在仓库外 `../default066/report.txt` 和 `inputs.txt`。

- `personal-asset-pages` 阶段使用模拟 HTTP 与临时 SQLite。单页、双页、空数组、跨页容器和两角色同号实例通过。第二页失败、重定向、401、429、206、截断 JSON、缺少页数、页数变化、空页、批次变化、重复实例、非法数量和循环容器均被拒绝。
- 错误角色、缺权限、过期授权不会发出资产请求。模拟下载取消、迟到保存和保存前过期时原库未变。用临时触发器写入不一致的时间，验证事务回滚，随后正常写入只修改目标角色。
- 未使用真实账号。浏览器回调、真实权限及缓存头、分页限流、窗口切换与确认框交互未实测。另一台 Windows、高 DPI、长时运行和历史 SDE 异常仍待复核。

### 0.9.67 内部测试

SDK 10.0.405。最初构建通过基础自检。限定容器查询的角色范围后，Debug 编译在 ILLink 分析器的 `HasImplicitThis` 路径出现内部 CLR 错误 `0x80131506`。未改动源码、未关闭分析器，沿用 `-m:1 -p:UseSharedCompilation=false` 重试，Debug 构建与 Release 发布通过，无警告。编译故障与运行时自检分别统计，原因待查。

归档 EXE SHA256 `5DFA5321EE2FCCABA6E6268FD56C21051E47B7624AF4F349C57B06D311F75586`。最终 EXE 基础自检 1 次通过，默认调度完整自检连续 10/10 通过。第 1 至 10 轮均在独立目录退出 0，末阶段 trade baseline，标准输出末行 PASS。各轮按物品 ID、数量、投入和净利润核对 47/47。EXE 和输入样本摘要前后一致。记录见工作区 `../default067/report.txt` 及 `inputs.txt`。

`personal-blueprint-pages` 使用模拟 HTTP 与临时 SQLite，验证仅有资产或仅有蓝图的库、第二页失败、跨页重复、权限缺失、流程缺字段、非法效率与数量、过期快照拒绝。两角色使用相同实例和容器编号，位置分别解析到 77、88。WPF 只读表格验证原图与拷贝列表和零流程显示。整批与清空后另一角色和资产保持不变。

未实测浏览器登录、真实授权返回与缓存标记、实际限流、下载窗口手动切换与确认、独立 Windows、高 DPI 和长时负载。

### 0.9.67 源码包复建

源码复建的每一轮均从同一 ZIP 解压到新目录，43 个文件与提交逐个核对通过。第 1 轮 Debug 在 ILLink 数据流分析时发生 CLR 错误 0x80131506，第 2 轮 Debug 编译器 csc.exe 退出 -1073740791。第 3 轮仅为构建过程设置 DOTNET_PROCESSOR_COUNT=1，Debug 通过，Release 发布成功但分析器出现 AD0001 空引用警告。恢复环境后，该复建 EXE 基础自检 1 次通过，SHA256 731C0D8E2B7D9E67B88126844A3ABC4748CDFD0078F5F671D94F1E4978277D14。

第 4 轮恢复默认处理器设置，仅在构建进程中设置 DOTNET_TieredCompilation=0，Debug 与 Release 均通过且无警告。恢复环境后基础自检 1 次通过，复建 EXE 摘要与第 3 轮相同。两份复建 EXE 均未打包。以上结果不足以确定故障原因。

对照目录在 `../default067` 下，依次为 `rebuild`、`rebuild-2`、`rebuild-3` 和 `rebuild-4`。两次独立复建仅做基础自检，不能并入归档 EXE 的十轮验收。

### 0.9.68 内部诊断

SDK 10.0.405。沿用 `-m:1 -p:UseSharedCompilation=false`，仅在构建进程设 `DOTNET_TieredCompilation=0`，Debug 与 Release 通过，无警告。自检前恢复构建环境变量，项目内的分层编译配置沿用上版。

EXE SHA256 `9A9347AC75FA972454D7794FBDE39815B255F907E4935076FDCAA897475D2043`。最终 EXE 基础自检通过，默认调度完整验收 9/10。第 1 至 6 轮和第 8 至 10 轮退出 0、末行 PASS，各有 47/47 条交易对照匹配。第 7 轮在首次导入 SDE 精炼产出时发生访问冲突，退出 -1073741819（0xC0000005），调用栈为 Sync.StaticInsert.Add → sqlite3_step。该轮已通过个人任务检查，未到交易对照。EXE 和五份输入摘要前后一致。详见工作区 `../default068/report.txt` 和 `inputs.txt`。

`personal-industry-jobs` 使用模拟 HTTP 与临时 SQLite，验证单次请求、近 90 天历史参数、六种状态、299 与 300 秒边界、同号实例分别归属两名角色、空快照与旧记录拒绝、个人和军团隔离。权限不足、角色不符、取消、403、异常分页、重复任务、无效字段和截断 JSON 均保留原库。WPF 任务列表验证未交付计数与个人视图。

### 0.9.68 精炼写入单独复现

在独立诊断构建中只运行 typeMaterials.jsonl 解析、两张精炼表写入、SQLite 完整性检查和逐项回读。每轮使用新临时库，复核 47,695 条固定产出和 10 项随机精炼标记。首次运行前 9 轮通过，第 10 轮在 sqlite3_step 访问冲突。诊断 EXE SHA256 为 AE3671502284AEFC76C1190D3F1BCD7219264F6C3B1C562173A7EB20226B0432，未装入交付包。

同一诊断 EXE 与 SDE 交错运行 5 组，每组依次采用默认调度、仅逻辑处理器 0 和仅逻辑处理器 16。每个进程须完成 10 轮才计通过。默认调度 3/5，两个限定组各 5/5。默认第 2 组完成 8 轮后第 9 轮出现 SQLite Error 11，定位至 typeMaterials.jsonl 第 3,549 行、type_materials 第 15,531 次写入、类型 ID 17690。该进程报错后未退出，单独终止，记录的 -1 为人工停止码。默认第 3 组完成 1 轮后第 2 轮在 sqlite3_step 退出 -1073741819。各组已核对亲和性掩码，输入未变。

精炼写入故障可在未运行登录和个人任务逻辑时复现。该对照不能确定处理器、调度、运行时或 SQLite 中哪一项导致故障。产品未固定处理器，独立试验不计入十轮验收。

从 `d934beb` 的源码包复建，44 个文件与提交逐一核对通过。离线还原、Debug 和 Release 均成功，复建 EXE 的 SHA256 为 `A3DBFB82585E9C4F204E6D7ABD87C8DA7F991AAA59F50E72CACFFB2F7EFE9EA7`，独立基础自检 1 次通过，未计入十轮结果。

试验记录位于 `../refine068` 和 `../refine068/cross/report.txt`。未实测其他 Windows 主机、实际登录、真实 ESI 返回、手动换角、缩放和长时负载。

## 0.9.69 · 授权异常与换角回归

SDK 10.0.405，Windows x64。构建时用 `-m:1 -p:UseSharedCompilation=false` 和进程级 `DOTNET_TieredCompilation=0`。启动自检前恢复环境，不限制处理器。两次构建的基础自检均通过，完整测试按 EXE 分别统计。

| 构建与结果目录 | EXE SHA256 | 完整验收 | 失败位置 |
|---|---|---|---|
| 首次 `../default069` | `76D39DDF9CC771CE582F3A6E6E73BA38041F92389980780543C694269E9DBB59` | 9/10 | 第 3 轮退出 1。回读目录 `$[2758]` 在字节 558320 处报值后出现字符 u |
| 最终 `../final069` | `7D3789540D3B8BC66369638BC24F3EBD12012EA7BE420F579635E6C73A587FA7` | 8/10 | 第 8、10 轮各退出 1，分属目录回读与配方写入 |

首次构建有 CS0252，改用显式引用比较，补测已过期签名令牌和第二页拒绝访问。最终 Debug 和 Release 构建无警告、无错误。十轮均完成 `personal-authorization` 阶段。第 1 至 7 轮与第 9 轮退出 0，末行 PASS，交易基线各匹配 47/47。EXE 和五份输入摘要前后一致，见 `../final069/inputs.txt` 与 `report.txt`。

- 第 8 轮已完成产业链和价格检查。备份复制调用 `Sync.ReadStatic`、`Data.ReadCatalog`，在 `$[2746].Group` 字节 555473 处报告 JSON 字符串内含 0x00。
- 第 10 轮导入 `blueprints.jsonl` 第 916 行时，`activity_materials` 第 7736 条写入报 SQLite Error 11，ID 12762。出错对象是隔离测试库。

用模拟 HTTP、签名测试令牌、临时个人库和 WPF 窗口对象覆盖拒绝授权、错误或重复回调参数、权限不足、过期、401、403、第二页失败及取消。资产、蓝图、工业任务三个窗口均在发起同步后从角色 A 切到 B，再送达 A 的结果。验证 B 仍被选中，个人库字节未改变。未访问实际授权管理页或执行服务端撤销。

### 物品目录独立复现

两个诊断程序都在仓库外替换自检入口，沿用相同的 `Data.ReadCatalog`。结果不并入十轮统计，诊断 EXE、数据库与日志均不打包。

1. `../read069` 导入固定 SDE 后重复读取临时库的 `catalog.items`，先按压缩流解析，再单独解压并按字节解析。前 35 轮两种方式均与原始 54,142 条记录逐项相同。第 36 轮压缩数据摘要未变，随后在 `Utf8JsonReader.ConsumeStringAndValidate` 捕获 NullReferenceException，进程退出 3。仅凭该栈无法区分两次解析。诊断 EXE SHA256 为 `B28A22A76B084964C460295D9E0A00D323D697C45F5763D2B768D8B2641E1F76`。
2. `../read069-fixed` 只读一次压缩数据，关闭数据库，预先解压一份，交替重复解析两份内存输入，各 60 次。每次成功都与初始 54,142 项逐项比较，每次尝试后核对两份输入的 SHA256。压缩流 56/60，第 26、28、39、47 次失败。直接读字节 57/60，第 7、24、40 次失败。七次均为 JsonException，输入摘要均未变化，进程退出 2。诊断 EXE SHA256 为 `9A2DAB01398C3C158C2FAB9002DAC46B3F2C956AAD085A89C7CB1D83948574E5`。

压缩数据 SHA256 为 `1FFBB5421DAEE77CD28650A3261794867DD1A69199C1175BB2804E1806E60CA9`，解压数据为 `92A03C19B8A0FD40F81A61CFB81155D00768CEA8CDA536DE7649BA0DB4482033`。循环中不访问 SQLite、不重复解压也能遇到解析异常。尚不能确定故障原因，不能据此解释全部写入异常。下一步在另一台 Windows 上复核同一 EXE、样本与内存对照。真实授权、手动换角、服务端撤销、高 DPI 与长时负载仍待验证。

### 0.9.69 归档与复建

应用提交 `14464e6`。源码 ZIP 的 44 个文件与应用提交逐项匹配。第一次离线还原成功，Debug 编译时 Roslyn 进程出现 Internal CLR error 0x80131506，栈顶为 System.ValueType.GetHashCodeStrategy。在新目录用相同参数第二次复建，离线还原、Debug 与 Release 均通过，复建 EXE 基础自检退出 0、末行 PASS。复建 EXE SHA256 为 4B5E1F4CD7017F753CB37350632B6A19EE0D69568FB914C16DD60852D4AF3CFD。这次复建只验证源码可构建性，包内保留原十轮受测 EXE。

本地包 `../../outputs/EVE-Dealer-CSharp-0.9.69-local.zip` 的外层 9 项、8 个 SHA256、内层 44 个文件和受测 EXE 均已核对。外层 SHA256 为 `7724180BD19A4EB2D8633F92C1D6AF700E8C812835D0BE42E33321A10EBBE178`，记录在 `../final069/package.sha256`。0.9.68 和 0.9.53 原包均保留。
