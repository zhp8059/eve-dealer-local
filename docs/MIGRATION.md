# Python 到 C# 功能对照

以 desktop/navigation.py 的 GROUPS 和 native/Shell.xaml 为入口。状态按工作流验收，不用代码行数估计完成率。详见 [原生验收记录](../native/Migration.md)。

| Python 分组 | C# 模块 | 当前结果与缺口 |
|---|---|---|
| 物品数据库 | Shell、StaticData、Data | 已验证离线目录及真实 SDE。待核对图标缺失、收藏、最近使用 |
| 工业制造 | Materials、ProductionChain、Schedule、Research、Invention、Refining | 部分迁移。待多角色槽位、完整反应链及行星生产链 |
| 市场贸易 | Trade、Depth、MarketHistory、Appraisal | 即时和挂单独立。单商品可补齐五区，多商品批处理、合同、忠诚点及利润排行待做 |
| 资产管理 | Holdings、ManualLibrary、Finance | 旧库查询与手工录入可用。待原生同步与实际成本追踪 |
| 角色管理 | Login、Characters | 身份验证与旧库技能对比。待授权撤销、过期及独立同步实测 |
| 军团管理 | Operations、Finance | 部分概览、燃料、财务。待月矿和部门报表 |
| 数据中心 | Sync、Prices、Backup | 独立公开数据、在线备份、恢复演练。待配置迁移、独立库装回及故障演练 |

迁移完成条件为同一输入下结果可核对、离线和失败行为明确、用户无需安装旧版即可完成对应流程。

0.9.54 已支持手动多选商品单星域历史补齐、取消及缓存续跑。尚未实测在线限流和长批次。

0.9.55 即时交易、挂单估算和共享预算装货支持最低净利润、回报率及单位体积净利润，重报价后重新判断。

0.9.56 贸易表支持三种收益降序排行和恢复原顺序，保留表头排序。

0.9.57 双站买卖盘显示逐档累计金额和加权均价，保留订单数量及最低起订提示。
