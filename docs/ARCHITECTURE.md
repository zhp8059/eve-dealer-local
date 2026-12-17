# 运行架构与数据边界

.NET 10 WPF 主窗口 Shell 管理页面状态、路线与取消令牌。耗时读取和计算放在后台，提交 UI 前核对选择和取消状态。更改路线、价格或模式时废弃旧结果。

| 输入与接口 | 数据流与约束 |
|---|---|
| Sync.Import | JSONL ZIP → 临时 SQLite → 回读目录 → 备份旧库 → 替换 sde.db。catalog 存构建号与目录，types、activity_materials、activity_skills、solar_systems、gates 支持离线计算 |
| Sync.Station / Save | ESI 分页 → 按订单 ID 合并 → 事务更新 stations.db。hub_orders 主键为 region、order_id，hub_sync 按 region 记 stamp、pages、orders |
| Sync.SaveHistory / CachedHistory | market_history 按 region_id、type_id、date 查询。history_sync 按 region、type_id 存 fetched、expires，单位为 Unix 秒。成交日按 UTC，查询与写入按商品隔离 |
| Data.Scan | 双站快照与 Limits → Snapshot。Trade.Match 逐档成交，ListingPlan.Estimate 按成交历史及份额估算，Trade.Load 按剩余资金和货舱重新报价 |
| PublicPrices.Read / Save | prices.json 保存全服均价及刷新时间。缺价保持未知，不当作零成本。Materials 与生产链共用价源 |
| Backup.Inspect / Copy | 检查完整性与库类型。目标为空时做临时恢复演练，指定文件时拒绝覆盖。旧库可能含私密信息 |

独立数据位于 EXE 旁的 data/csharp。用户选择的旧库与行情库分离。角色按角色 ID 隔离，军团汇总按军团 ID 去重。新增表采用增量方式，旧表缺失时给出兼容提示。
