# 运行架构与数据边界

以下记录 `0.9.69` 的实现。后续私人数据同步见[开发计划](ROADMAP.md)。文件名均相对 `native/`。

## 1. 启动和界面状态

`Shell.Main` 注册系统 SQLite 提供程序并创建 WPF Application。`--self-test` 进入 `Checks.Run`。正常启动依次调用 `LoadData(null)`、`StartSync`。主窗口由 `Shell.xaml` 与分布在各业务文件的 `partial class Shell` 共同实现。

1. 从内嵌目录取得物品和图标。初始路线为吉他 → 艾玛。
2. 读取 `route.txt` 中的两站与启动同步开关。两站必须已知且不同。已有 `sde.db` 时读取目录，没有该库时可读取旧 `types.gz`。
3. 有本地 `stations.db` 则选作公开行情来源。启动同步默认开启，依次检查 SDE、全服均价和路线两端的订单。
4. 公开行情路径 `path` 和本次选择的只读业务库 `legacyFile` 分开保存。公开行情切换不清除旧业务库选择。手工导入 SDE 成功会清除该选择，之后可重新打开旧库。

**异步结果提交**

查询开始时保存路线、角色和数据源。后台读取和计算完成后，在 UI 线程更新前检查取消状态、窗口可见性和选择是否仍然一致。切换路线、估算模式或交易参数时 `InvalidateDeals` 清空旧结果。仅改变搜索和排行不应重新装货。

## 2. 数据文件与所有权

`Sync.Root` 为 `AppContext.BaseDirectory/data/csharp`，随实际 EXE 的位置改变。程序需有目录写入权限。复制测试 EXE 到新目录可隔离它的本地数据，外部选入的文件仍需单独保护。

| 数据 | 生产者与消费者 | 保留及约束 |
|---|---|---|
| `sde.db`、`sde.db.backups/` | `Sync.Import` 写入，目录、配方、技能和星门读取 | 临时库通过校验后替换。已有非空库先备份，自动副本正常轮换时保留最近七份 |
| `stations.db` | `Sync.Station`、`Sync.SaveHistory` 写入，`Data.Scan`、`Depth.Read`、估价和成交窗口读取 | 站点订单快照与按商品的星域历史共库，更新单位不同 |
| `prices.json` | `Sync.UpdatePrices` 和 `PublicPrices` | 全服均价及刷新时间。缺价保持未知，不能代替站点盘口 |
| `personal.db` | `PersonalSnapshot<T>.Download / Parse / Save / Read / Rows` | `personal_assets`、`personal_blueprints`、`personal_jobs` 分表使用 `(pilot, stamp, payload)`，每表按角色 ID 保留最新一份。未加密 |
| `route.txt`、`routes.json` | 主窗口、`Operations.cs` | 前者记录上次贸易路线，后者记录用户保存的星门路线与避让项 |
| `blueprints.json` | `ManualLibrary` | 手工蓝图档案。与同步的实物蓝图分开 |
| `types.gz` | `Data.ReadCatalog` | 旧目录回退。随包提供的 `Catalog.json.gz` 和 `icons.pack` 则是编译资源 |
| 用户选入的 `industry.db` | `Data.Open`、`Holding.Read`、`Character.Read`、`Finance.Read` 等 | 只读，可能含私人数据。不得当作测试样本、迁移写入目标或发布资源 |

`Backup.Inspect` 当前识别旧业务库、独立 SDE 库和公开行情库。`personal.db`、手工档案和路线文件不在该窗口的自动保护范围内。备份前关闭程序，将这些文件单独保存在私人目录。参见[回退流程](RELEASE.md)。

## 3. 三条核心数据流

### SDE 导入

`Sync.UpdateTypes` 检查在线版本，手工导入则从 ZIP 直接进入 `Sync.Import`。读取 `_sde.jsonl` 版本 → 解析物品与分组 → 在同目录随机临时库中写入表与压缩目录 → 检查 SQLite 完整性、类型、物品表行数和目录逐项回读 → 备份并回读原库 → 替换目标。

取消或受控异常应保留原库。进程异常退出时先保留故障现场，核对原库与自动备份，再在副本上做恢复演练。历史失败发生在解析、写入及备份回读多个位置，不能把调用栈中的某一个组件直接认定为根因。

### 行情、历史与交易

- `Sync.Station` 读取星域订单页，按贸易中心所在站筛选并按订单 ID 合并。`hub_orders` 按星域与订单标识，`hub_sync` 保存采集时间、页数和条数。仅完整站点快照按站提交，较旧的响应不能覆盖较新快照。
- `Shell.FillHistory` 支持单商品五星域或选中商品单星域。按星域和类型复用有效缓存，逐项完成并保存。`market_history` 使用 UTC 成交日，`history_sync` 保存采集和到期时间。批量取消保留已完成项。
- `Data.Scan` 在同一读事务核对两站及订单数。任一时间非正或在未来则拒绝。最早快照超过 900 秒时仅可按历史回放查看。装货还要求两站时间差不超过 300 秒，并在返回前复核时效。
- 即时成交使用起点卖单和终点买单。挂单估算改用终点最低卖价和近 30 天星域成交量。正常模式过滤过期历史，回放仍拒绝未来时间。旧库没有 `history_sync` 时显示时效未核验。
- 独立机会每行都可使用全部预算。三种传统装货策略由 `Trade.Load` 依排序重新报价。`Trade.Marginal` 比较下一批新增净利润与新增体积之比。两类装货都不能超出整单资金与货舱，收益筛选在重报价时仍生效。

### 身份、个人资产、蓝图、任务与旧库

`Login.Authorize` 通过系统浏览器和本机回调发起 PKCE。`Login.Verify` 核验签名、签发方、受众、时效和角色标识。当前仅在内存中保存身份及权限快照。角色切换清空待申请项，移除记录仅影响本次运行。选中记录到期后由 WPF 定时器更新提示，关闭窗口时停止定时器。授权管理按钮只打开 [EVE 官方已授权应用页](https://developers.eveonline.com/authorized-apps)，由用户在浏览器操作。应用不保存刷新令牌，也不执行远端撤销。

校验本机来源、回调路径与 state 后，`Login.AuthorizationCode` 只接受单个非空授权码。拒绝携带错误参数、重复或缺少授权码的回调。提示不显示服务端返回的错误描述。响应为 401 时提示重新登录，403 时提示核对角色和授权。两者都不能单独证明已撤销授权。

在线入口 `Login.FetchInventory<T>` 按类型仅请求个人资产、个人蓝图或个人工业任务中的一项权限。登录验证结束后将本次访问令牌交给 `PersonalSnapshot<T>.Download`，仅随单次请求头发往固定的 ESI 主机，禁止自动重定向。身份记录、错误提示和存储对象均不含令牌。角色从已验证身份取得，已选角色须与其一致。切换角色或关闭窗口时取消下载。`Login.CheckActive` 在请求前后、下载校验完成、显示与返回保存确认时以及事务提交前检查取消和有效期。过期响应不展示保存确认，确认过程中到期则放弃写入。本地 JSON 导入无需授权。

按 [ESI 接口定义](https://esi.evetech.net/meta/openapi.json?compatibility_date=2026-08-18) 调用 `GET /characters/{character_id}/assets?page=1` 或 `GET /characters/{character_id}/blueprints?page=1`，再依 [X-Pages](https://developers.eveonline.com/docs/services/esi/pagination/x-pages/) 顺序获取余页。仅接受 HTTP 200 和明确的正页数。跨页校验页数及 Last-Modified，缺少修改时间时要求多页提供相同且未过期的 Expires。多页出现空页即放弃，单页空数组需二次确认。快照优先使用修改时间，缺失时取请求开始时间。此策略可能拒绝缓存头不全的响应，需用真实服务复核。

在线与文件共用字段、实例、容器及确认流程。写入前及事务提交前检查取消和授权有效期。先写入，再按角色与时间回读，对照名称与快照明细，失败时回滚。在线流程不维持长期会话。

独立个人资产使用[使用说明](../native/README.md)中的完整 JSON。导入入口先校验正数 ID、数量和采集时间，拒绝重复实例，再解析容器链并要求用户确认。SQL 仅允许更新同角色且时间更晚的快照。空数组会替换为零条。导入文件不证明角色身份，也无法自动证明分页完整。

个人蓝图使用 `PersonalBlueprints`，即 `PersonalSnapshot<BlueprintRow>`。资产沿用 `PersonalAssets` 别名。表名、权限和接口路径由应用内的行类型决定。三表持久化载荷均沿用 `assets` 数组字段，蓝图行另含必填的 ME、TE 与 runs。读取时若对应表尚不存在则返回空列表，首次确认保存才建表。蓝图不会写入资产表。读取位置时只按当前角色 ID 取资产快照，无可用容器时保留位置 ID。

按 [ESI 蓝图定义](https://developers.eveonline.com/api-explorer#/operations/GetCharactersCharacterIdBlueprints)，数量 −1 为单张原图，正数为成叠原图，−2 为拷贝。原图要求 runs 为 −1。拷贝的 0 次照常显示，遇到 −1 时保守显示未知。缺少流程或效率字段、非法负数及重复实例会拒绝整批。

`PersonalJobs` 是 `PersonalSnapshot<JobRow>`，复用单次授权、确认、按角色写入和事务回读。依据 [ESI 个人工业任务定义](https://developers.eveonline.com/api-explorer#/operations/GetCharactersCharacterIdIndustryJobs)，请求 `GET /characters/{character_id}/industry/jobs?include_completed=true`，包含近 90 天内的已完成记录。该接口不分页，不传 page。若响应声明多页或非法页数，整批拒绝。授权角色与安装者不符、重复任务、无效状态或字段不完整时保留原库。真实返回仍待实测。

任务表仅用于个人任务，按角色读取后用蓝图实例 ID 和类型 ID 共同匹配。`active`、`paused`、`ready` 计入未交付，其他已知状态仅用于历史查看。打开窗口时按快照时间检查 300 秒有效期。过期或没有任务表时占用未知，有效快照没有匹配项时提示“快照未见占用”。界面不持续刷新。此处不查询军团任务，也不作为排程依据。

旧库查询同时保留所属方和实例 ID。`char:1`、`char:11`、`corp:1` 不得混用。蓝图占用按所属方和实例匹配。工业任务的个人视图按所属角色筛选，军团视图同时要求快照军团和安装者匹配。只读筛选不承担在线授权功能。

## 4. 计算与单位

| 项目 | 实现约定 | 回归关注点 |
|---|---|---|
| 即时单件投入 | 卖单单价 × (1 + 滑点比例) + 单件体积 × 每立方米运费 | 报价由低到高，最低起订量不足时不能虚构成交 |
| 即时单件净利 | 买单单价 × (1 − 滑点比例) × (1 − 销售税比例) − 单件投入 | 买价从高到低，整笔买单达不到最低量时回退 |
| 回报率与体积收益 | 净利 ÷ 投入，净利 ÷ 总体积 | 金额用 ISK，体积用 m³。输入 5 表示 5%，排行同值按物品 ID 升序 |
| 挂单数量上限 | 向下取整（30 日星域成交量 × 计划天数 × 份额百分数 ÷ 3000） | 30 日量至少 30，计中介费。无有效均价不估算，不承诺售出 |
| 订单深度 | 累计金额为各档单价与数量乘积之和，加权均价为累计金额 ÷ 累计量 | 仅展示挂单深度，不替代含税费、起订量的成交模拟 |
| 生产链 | `Materials`、`ProductionChain.cs`、`Schedule.cs` 协作计算采购、依赖和排程 | 缺价、取整、库存与计划产出抵扣、工单费用和 BPC 流程各有独立边界 |

维护时先查[模块对照](MIGRATION.md)确定现状，再查[测试规程](TESTING.md)确认需要复跑的场景。
