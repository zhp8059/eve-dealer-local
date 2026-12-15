"""秘书商小助：高安制造 / 改单卖货的新手向导。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from .base import DealerWindow


GUIDE_TEXT = """# 高安制造 / 改单卖货 · 新手向导

这不是自动交易脚本，也不保证收益。EVE 经济会变，先看成交量、成本和竞争，再决定是否下单。

## 一、先准备角色设置
1. 打开「人物档案」，设置技能、商业植入体（RR/MY/SC/BX/RX）、声望和挂单中介费。
2. 设置里的「采购价来源」决定默认估值；需要分别控制材料和成品价时，在「设置 → 市场与价源」填写材料/成品价源。
3. 有特定物品的合同/市场成交价时，可用「自定义价格」覆盖。

## 二、找目标：先看流动性，再看利润率
1. 打开「商品分析」，切到「制造」模式，看 30 天历史成交量、成交天数和利润。
2. 不要只看利润率：日成交很少的物品可能挂着卖不掉；利润高但成交天数少，要更谨慎。
3. 用搜索/分类过滤，优先选材料容易买到、成品有稳定买盘的 T1 装备、弹药或消耗品。
4. 在「价格 / 倒卖 / 跑商」模式交叉验证源星域和目标星域的价差、挂单深度和销售税。

## 三、核算成本
1. 在主窗口的「生产规划」里输入目标数量和蓝图 ME/TE，确认材料、组件、库存抵扣和任务费用。
2. 注意：组件是自己造还是直接买、反应物是否外购、运输/快递成本、蓝图拷贝和发明成本，都会改变真实利润。
3. 不确定时把成品/材料价格设成保守值，把销售税、中介费和库存占用算进去。
4. 蓝图研究等级不同，材料和时间会差很多；用「我的蓝图库」核对实际 ME/TE，不要只套用截图里的数字。

## 四、生产与上架
1. 先小批量试产，确认材料供应、产线占用和产出时间。
2. 上架前看目标星域当前最低卖单和近几天的成交，不要只照着历史最高价挂。
3. 预留改单费用和销售税；改单不是免费的，频繁压价会把利润吃掉。
4. 需要改单时小步调整，观察成交；不要一次把价格压到低于「成本 + 再上架费用」。

## 五、出货与复盘
1. 用「资产财富」看库存、订单、现金和历史快照，避免利润全压在卖不动的库存上。
2. 军团工业和月矿可用「军团总监」查看产线、建筑燃料和（需扩展授权）月矿/钱包。
3. 用「宏观经济」看制造景气和采购价格指数，辅助判断现在是不是适合扩产。
4. 记录每批次的材料成本、产出、卖出价、税费和剩余库存；下一次用真实数据修正。

## 六、常见问题
* 只算材料不算税/中介费：利润会偏高。
* 材料按调整价、成品按最低卖单：不同口径混在一起，结论会失真。
* 忽略运输、时间、产线占用和资金占用：看起来赚钱，实际可能不划算。
* 追着最低卖单改价：容易把市场做成无利润竞争。

提示：本页只是操作向导；所有数字以各个分析窗口当前使用的本地数据和设置为准。"""


class SecretaryWindow(DealerWindow):
    MODULE_BUTTONS = (
        ("商品分析", "product-analysis"),
        ("人物档案", "character-profile"),
        ("资产财富", "asset-wealth"),
        ("军团总监", "corp-director"),
        ("宏观经济", "macro-economy"),
        ("自定义价格", "custom-prices"),
    )

    def __init__(self, parent, core, config: dict, initial_character_id=None):
        super().__init__(parent, core, config, "秘书商小助 · EVE终极商人助手",
                         initial_character_id=initial_character_id,
                         geometry="1080x760")
        self._build_ui()

    def _build_ui(self):
        self.add_status_bar(self)
        top = ttk.Frame(self, padding=(8, 6, 8, 2))
        top.pack(fill="x")
        ttk.Label(top, text="高安制造 / 改单卖货", font=("Microsoft YaHei UI", 11, "bold")
                  ).pack(side="left")
        ttk.Label(top, text="  只读向导，不自动下单", foreground="#888").pack(side="left")
        buttons = ttk.Frame(self, padding=(8, 2))
        buttons.pack(fill="x")
        for label, key in self.MODULE_BUTTONS:
            ttk.Button(buttons, text=label,
                       command=lambda module_key=key: self._open_module(module_key)
                       ).pack(side="left", padx=(0, 4))
        ttk.Button(buttons, text="复制全文", command=self._copy_guide).pack(
            side="right")
        body = ttk.Frame(self, padding=(8, 4, 8, 8))
        body.pack(fill="both", expand=True)
        self.text = tk.Text(body, wrap="word", relief="flat", background="#111",
                            foreground="#ddd", insertbackground="#ddd")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.text.insert("1.0", GUIDE_TEXT)
        self.text.configure(state="disabled")

    def _open_module(self, key):
        main = getattr(self.core, "_main_window", None)
        if main is None or not hasattr(main, "open_module"):
            messagebox.showinfo("打开模块", "主窗口尚未就绪；请关闭本页后从主窗口菜单打开。",
                                parent=self)
            return
        try:
            main.open_module(key)
        except Exception as exc:
            messagebox.showerror("打开模块失败", str(exc), parent=self)

    def _copy_guide(self):
        self.copy_text(GUIDE_TEXT)
