# EVE工具集 · 便携发布说明（v1.13.0）

本目录中的 `EVE工具集.exe` 是便携启动器。

**完整可运行包（含 Python 运行时、app、desktop、启动器）** 位于 GitHub Release 的附件：

`EVE_Toolkit_v1.13.0_portable.zip`

GitHub Release 同时附带单独的启动器：`EVE_Toolkit_v1.13.0_launcher.exe`。
本地构建产物名为 `EVE工具集_v1.13.0_portable.zip`；上传 Release 时附件名使用 ASCII。

使用方式：

1. 下载并解压完整 ZIP。
2. 双击解压目录里的 `EVE工具集.exe`。
3. 首次运行在「设置」页导入/下载 SDE，然后登录 EVE。
4. 数据库、配置和日志会写在该目录的 `data/`、`config.json`、`logs/`。

单独复制本目录里的 EXE 无法运行；它需要与同目录的 `runtime/`、`app/`、`desktop/` 一起使用。

## v1.13.0 更新

- 窗口与启动器图标换成 black_cat_icon.ico；软件名称改为 **EVE工具集**。
- 主窗口顶部工具栏新增共享进度条，ESI 拉取、数据刷新和扫描统一显示。
- 所有商人功能模块改为嵌入主窗口的「功能模块」标签页，不再弹出独立窗口。
- 修复库存“全部”范围、ESI 分页缓存导致的库存截断、物品列表行高和利润排行扫描跳页。

完整 ZIP SHA256：`05C92332D3483005867FE8A1049596A5B5DC701EF1B24F94E3F95BF1ED131B9E`
