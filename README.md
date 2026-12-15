# EVE终极商人助手 · 欧服本地版（MVP）

这是把原 `EVE_Dealer` 重构到 Python 的本地版本。它不再依赖原软件的远程 MySQL、会员登录或 `.dam` 静态数据库文件，而是：

- 使用 **EVE 官方 SSO（Tranquility / 欧服，OAuth 2.0 + PKCE）** 登录；
- 使用 **本地 SQLite 数据库**（`data/industry.db`）保存静态数据、ESI 缓存和角色数据；
- 在 **本机桌面界面**（Tkinter）中完成行情、蓝图、工业项目、资产/库存等查询。

本 MVP 的底座复用了 MIT 许可的 `eve-industry-calculator` v0.9.38 内核与桌面界面，并在此基础上改了产品名称、默认 SSO/本地数据配置、文档、启动方式和界面显示。

> 这是持续迁移中的可运行本地版：已经覆盖“欧服 SSO + 本地数据库 + 角色资产/蓝图/工业项目/市场核心查询”，并加入了资产财富、精炼配矿、物资估价、公开合同分析和忠诚点价值。行星开发、公司总监等模块会在后续阶段继续迁移，见文末“当前范围”。

> **源码仓库说明**：本仓库保存源代码。`runtime/`（便携 Python）、`data/`（预置 SQLite/SDE）和 `config.json` 由 `.gitignore` 排除，不会进入 Git；如果需要直接运行，请使用包含这些文件的完整本地包，或按下面“方式二”安装 Python 和 Tkinter 后运行，并在首次启动后导入 SDE。
>
> 源码仓库：<https://github.com/zhp8059/eve-dealer-local>

![界面预览：搜索 Tritanium 后的结果](docs/screenshot.png)

---

## 快速开始

### 方式一：使用完整本地包（推荐）

如果你拿到的是包含 `runtime/`、`data/` 的完整本地包，双击项目根目录下的：

```text
启动EVE终极商人助手.bat
```

完整本地包已经自带 `runtime/`（Python 3.15 + Tkinter），一般不需要另装 Python。脚本会依次尝试：

1. `runtime\python.exe`（如果随包带运行时）；
2. 系统中的 Python（含 Tkinter）；
3. 本机常见安装路径下的 Python。

从 GitHub 克隆的源码目录没有 `runtime/`，请使用下面的命令行方式运行。

### 方式二：从 GitHub 源码运行

需要 Python 3.10 以上，并带 Tkinter：

```powershell
cd <项目目录>
python -m desktop.main
```

本项目没有第三方 Python 包依赖（只用标准库 + Tkinter）。本地完整包中的 `data/industry.db` 已预置 SDE；从 GitHub 源码运行时需要先准备 Python/Tkinter，启动后在「设置」页导入或下载 SDE。

---

## 登录 EVE（欧服）

1. 点击工具栏的 **「登录 EVE」**。
2. 程序会打开浏览器，跳转到 EVE 官方 SSO 授权页。
3. 授权确认后会回调：

   ```text
   https://localhost:8001/sso/callback/
   ```

4. 程序拿到授权码后换取令牌并保存到本机，随后关闭临时监听。

要点：

- 使用程序内置的 EVE Client ID（无需手动注册应用）；也可以后面在 `config.json` 里覆盖 `client_id`。内置回调地址是固定的 `https://localhost:8001/sso/callback/`。
- 登录期间会临时占用本机 **8001 端口**，登录结束后释放。如果提示端口被占用，先关闭占用该端口的程序。
- 本地回调使用自签 HTTPS 证书。浏览器第一次打开时可能提示证书不受信任；选择「高级 → 继续前往 localhost」即可。该证书只用于本机接收这一次授权回调。
- 访问令牌 / 刷新令牌用 DPAPI 加密保存（Windows；非 Windows 上用 AES-GCM），放在本机 `data/industry.db` 中，不上传第三方服务器。
- 登录只使用官方 `login.eveonline.com` / `esi.evetech.net`；只支持欧服 Tranquility。国服 / 晨曦服不在本版本范围内。

> 登录和令牌逻辑来自底座的完整实现，相关设计见 [docs/令牌与登录安全.md](docs/令牌与登录安全.md)。

---

## 本地数据库

- **位置**：`data/industry.db`
- **格式**：SQLite
- **预置内容**：
  - SDE 静态数据（54,142 个物品，以及蓝图、制造/研究/反应配方、星系、市场分组、建筑属性等）；
  - ESI 请求缓存、成本指数缓存、市场均价/市场历史等；
  - 空的角色/资产/蓝图/工业项目表，等待登录后通过 ESI 填充。
- **不再需要**：原软件的作者 MySQL 服务器、账号密码、`.dam` 静态数据文件。
- `data/industry.db` 中当前不包含任何角色、资产、工业项目或令牌，可直接作为干净的初始库。
- 更新 SDE：`data/sde/sde-latest-jsonl.zip` 是离线 SDE 包，可在「设置」页选择本地 SDE 包导入，或通过设置页的 SDE 下载/更新功能从 CCP 官方获取最新版本。

### 角色数据类型

登录后，以下数据都从 ESI 拉取并缓存在本地 SQLite 中：

| 数据 | 来源 | 用到的 scope |
|---|---|---|
| 角色基本信息 | SSO 登录令牌 / ESI | 登录时由 SSO 返回 |
| 角色资产 | `GET /characters/{id}/assets/` | `esi-assets.read_assets.v1` |
| 角色蓝图 | `GET /characters/{id}/blueprints/` | `esi-characters.read_blueprints.v1` |
| 角色工业项目 | `GET /characters/{id}/industry/jobs/` | `esi-industry.read_character_jobs.v1` |
| 军团资产 / 蓝图 / 工业项目 | 对应军团端点 | 军团相关 scope |
| 市场价、盘口、历史 | ESI 公共市场端点 | 无需登录 |
| 星系、物品、蓝图配方等 | 官方 SDE | — |

---

## 当前界面/功能（持续迁移中）

桌面程序的主要标签页：

- **物品**：按市场分组浏览/搜索物品，显示图标与蓝图关系。
- **蓝图计算**：ME / TE / 流程数、材料清单、费用和利润计算。
- **研究模拟**：ME/TE 研究时间、设施、改装件、植入体对比。
- **工业项目**：角色 / 军团工业项目，带状态和剩余时间。
- **库存**：角色 / 军团资产、蓝图与库存检索。
- **生产规划**：多级 BOM、购物清单、自产与库存抵扣。
- **利润排行**：基于本地价格数据扫描产品利润。
- **价格对比**：调整价 / 平均价 / 最低卖单 / 最高买单 / 价差对比。
- **设置**：SDE、角色、设施、市场参数、本地数据库、关于信息等。

工具栏的 **「功能模块」** 菜单打开独立的功能窗口：

- **资产财富**（v1.1.0）：资产分布与估值、每日资产快照与历史图、现金、
  当前订单与订单历史、订单成本、供销历史和有效成交估算。
  - 当前订单/历史来自 ESI 的角色订单接口；订单成本按订单号保存在本地。
  - 现金目前为手动设置（钱包授权 scope 启用后可再接入钱包流水/剪贴板导入）。
- **精炼配矿**（v1.2.0）：按普通矿/冰矿/卫星矿筛选矿种，配置设施基础产率、
  提炼学/提炼效率/矿石专精/碎铁处理技能和精炼植入体；建立配矿清单、调整数量、
  设置矿物需求，显示产出/需求/差额和精炼前后买卖估值，并可复制配矿清单。
- **物资估价**（v1.2.0）：解析游戏复制出的物品清单，给出原物品卖/买估值、
  可选矿石/其它可精炼物品的精炼估值、折扣与运费、逐行 ISK/m³ 和建议。
- **合同分析**（v1.3.0）：扫描公开合同中的蓝图拷贝，按挖坟任务/发明获得/
  原本拷贝分类，估算材料、制造费、产品价值、利润，并给出原图价/发明成本等评论。
  - 公开合同列表每个星域可能有数万条，程序先按标题关键词只缓存蓝图/BPC 候选合同，
    再分批拉取合同物品；标题不含关键词的蓝图合同会被漏掉。
  - 使用公开合同 ESI 接口，不需要额外登录 scope。
- **忠诚点价值**（v1.4.0）：按 NPC 军团查看公开 LP 商店报价，按价格口径和
  销售税/中介费计算收入、需求成本、制造成本、利润和 ISK/LP；支持按 LP 上限和
  物品名过滤，蓝图报价按制造产出的价值估算，并可复制需求/材料清单。
  - NPC 军团/势力来自本地 SDE；LP 商店报价来自公开 ESI `/loyalty/stores/{id}/offers/`，
    不需要额外 scope，也不需要登录。
  - 旧数据库第一次打开模块时会从本地 SDE zip 懒加载 NPC 数据；后续 SDE 更新会随导入刷新。
  - 默认价格口径沿用原版：获得商品按买单、所需物品按卖单；销售税和中介费可调。

这些视图在本机运行；登录后点 **「刷新数据」** 即可从 ESI 拉取角色资产、蓝图与工业项目。未登录时也可以使用市场/蓝图计算等公共功能（只要 SDE 已存在）。

### 当前范围（阶段 1–4）

已完成：

- 欧服官方 SSO 登录与令牌本地加密；
- 本地 SDE/SQLite 数据库；
- 角色资产、蓝图、工业项目、库存；
- 市场物品、蓝图、研究、生产规划和行情/价格查询。
- 资产财富第一版：资产分布/估值、历史快照、现金、当前订单、订单历史、
  供销历史和有效成交估算。
- 精炼配矿：矿种筛选、技能/植入体/设施设置、配矿、需求表、产出与精炼估值。
- 物资估价：剪贴板解析、卖/买估值、矿石/普通可回收物精炼、折扣/运费、
  未识别物品报告。
- 合同分析：公开合同缓存与分批扫描、蓝图拷贝识别、三类来源分类、制造成本/
  产品价值/利润估算和评论。
- 忠诚点价值：NPC 军团/势力 SDE 数据、公开 LP 商店缓存、军团选择/搜索、
  价格与税费设置、LP 上限/物品名过滤、蓝图制造估值、ISK/LP 与利润。

本阶段暂未迁移的旧版 EVE Dealer 功能：

- 行星开发；
- 商品分析的完整模式/跨星域行情与详情；
- 军团总监、月矿；
- 宏观经济、助手宝典、翻译、看盘精；
- 钱包流水/交易日志的剪贴板导入（资产财富的现金目前为手动设置）；
- 其它原版专属页面。

后续迁移时不需要更换 SSO 或数据库：继续在现有 `app` 引擎上增加模块和视图即可。
完整模块清单和迁移进度见 [docs/功能迁移清单.md](docs/功能迁移清单.md)。

---

## 与上游项目的区别

上游项目：`zhp8059/eve-industry-calculator`（MIT），v0.9.38。本项目的 `app/`、`desktop/`、`tests/` 中大量代码直接复用该 MIT 内核；本仓库保留了原始 `LICENSE` 和 `NOTICE.md`，并在本节说明衍生关系。

本项目额外/不同的部分：

- 产品名和界面显示改为 **EVE终极商人助手 · 欧服本地版**；
- 窗口图标沿用原 EVE Dealer 的 `app.ico`；
- 使用 `data/industry.db` 作为预置本地数据库，移除了对原软件远程 MySQL 和 `.dam` 的依赖；
- 新增新的启动脚本、项目说明和文档整理；
- 后续会在该底座上继续迁移 EVE Dealer 的交易/资产/合同等功能。

内部的 EVE 应用标识、DPAPI 熵字符串等部分仍保留上游命名，这是为了最大限度保持登录/令牌实现的兼容性，不影响使用。EVE Online 的商标和 CCP hf 的权利声明见 `NOTICE.md`。

---

## 目录结构

```text
EVE_Dealer_Local/
├─ app/                    Python 内核（SDE、SSO、ESI、工业、市场、存储）
│  ├─ dealer/              商人功能（资产财富、订单……）
│  ├─ server.py            本地 HTTP/API 内核（桌面版不一定使用）
│  ├─ store.py             SQLite 本地数据库层
│  ├─ sso.py               EVE SSO OAuth2 + PKCE、令牌刷新
│  ├─ secure.py            本机令牌加密（DPAPI / AES-GCM）
│  ├─ esi.py               ESI 客户端
│  ├─ sde.py               SDE 下载 / 导入 / 建库
│  ├─ inventory.py         资产、蓝图、工业项目
│  ├─ market.py            市场数据与价格
│  ├─ industry.py          工业、制造、研究计算
│  └─ ...
├─ desktop/                Tkinter 桌面界面
│  ├─ main.py              桌面主窗口、标签页
│  ├─ dealer_ui/           功能模块窗口（资产财富……）
│  ├─ login.py             EVE SSO 本地回调
│  └─ certs/               本地 HTTPS 自签证书
├─ data/
│  ├─ industry.db          本地 SQLite（已预置 SDE，当前无角色/令牌）
│  ├─ sde/                 离线 SDE 压缩包
│  └─ icons/               本地图标缓存
├─ runtime/                随包 Python 3.15 + Tkinter 运行时
├─ docs/                   技术文档（上游技术文档 + 本版说明）
├─ tests/                  单元测试与验收脚本
├─ tools/                  维护工具
├─ config.json             运行配置（SSO/市场等）
├─ app.ico                 窗口图标（沿用原 EVE Dealer 图标）
├─ LICENSE                 MIT 许可证（上游）
├─ NOTICE.md               第三方/商标/数据来源声明
├─ 启动EVE终极商人助手.bat  启动脚本
└─ README.md
```

---

## 测试与验证

```powershell
python -m unittest discover -s tests
```

- 单元测试覆盖 SDE、ESI、SSO、令牌加密、工业/研究/市场公式、数据层等。
- 官方桌面版自检：

```powershell
python -m desktop.main --self-test
```

- 图形界面：

```powershell
python -m desktop.main
```

本次交付使用的环境：

- Windows 10/11
- Python 3.15（已验证运行测试；Python 3.12 也通过）
- 本地 `data/industry.db` 已包含 SDE；SSO 使用内置 Client ID 和 HTTPS 本地回调。

> 完整的 SSO 登录需要用户本人在浏览器里用 EVE 账号授权，无法在自动化测试里替用户输入账号密码。本版本复用的是上游已修复并带测试的 SSO 回调实现。
>
> 本次已额外实测：用内置 Client ID 生成的授权地址会返回 302 并进入 EVE 官方登录页；本地 `https://localhost:8001/sso/callback/` HTTPS 回调服务器可正常收到一次性 `code`/`state`。

---

## 已知限制与注意事项

1. 本版本是 MVP，不是旧版 EVE Dealer 的全部功能移植；未完成的模块见上文。
2. 只支持欧服 Tranquility 账号；国服/晨曦服不在本版本范围。
3. 登录需要本机 8001 端口空闲，且浏览器需要接受一次本地自签证书警告。
4. 需要联网访问 EVE 官方 SSO/ESI；离线时只能使用本地数据库里已有的 SDE 和行情缓存。
5. 登录后拉取角色数据需要对应 ESI scope；角色必须有相应权限（例如军团总监）。
6. 令牌绑定当前 Windows 用户（DPAPI）；更换 Windows 用户或重装系统后可能需要重新登录。
7. 从 PyInstaller 打包后的单文件/目录版并非本次 MVP 的交付内容；当前提供 Python 源码和批处理启动方式。

---

## 参考与致谢

- CCP 官方 ESI 文档与原生 SSO 流程：<https://developers.eveonline.com/>、<https://docs.esi.evetech.net/docs/sso/native_sso_flow.html>
- `zhp8059/eve-industry-calculator`（MIT）：本项目的 Python 内核与界面底座。
- 其它 EVE 开源项目的实现思路：`Pyfa` 的本地 SDE/SQLite 模式、`eve-core-lib` 的 SSO PKCE 实现、`evesde` 的 SDE 导入方案。
- 字体、EVE 图标和 SDE 数据的权利归属见 `NOTICE.md`。
