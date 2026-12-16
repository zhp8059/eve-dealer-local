import time
import tkinter as tk
from datetime import date,timedelta
from tkinter import ttk
from app.dealer.dashboard import summary
from .base import DealerWindow
from .routes import plot


class Dashboard(DealerWindow):
    def __init__(self,parent,core,config,initial_character_id=None):
        super().__init__(parent,core,config,"首页概览",initial_character_id)
        self.data=None
        self.hidden=tk.BooleanVar(value=bool(self.store.kv_get("dash_hidden",False)))
        self.days=tk.IntVar(value=self.store.kv_get("dash_days",30) or 30)
        self.history_visible=tk.BooleanVar(value=self.store.kv_get("dash_chart",True))
        self.cards=[]
        bar=ttk.Frame(self,padding=(10,5))
        bar.pack(fill="x")
        ttk.Label(bar,text="我的工作台",font=("Microsoft YaHei UI",15,"bold")).pack(side="left")
        self.info=ttk.Label(bar)
        self.info.pack(side="left",padx=15)
        ttk.Button(bar,text="重读缓存",command=self.refresh).pack(side="right")
        for text,var in (("隐藏金额",self.hidden),("显示趋势",self.history_visible)):
            ttk.Checkbutton(bar,text=text,variable=var,command=self.preferences).pack(side="right",padx=5)
        line=ttk.Frame(self)
        line.pack(fill="x")
        for i,(label,key,color) in enumerate([("个人总估值 · ISK","overview","#38c5b1"),("已知钱包 · ISK","asset-wealth","#6db6fa"),("批次预计净利","batch","#deaeff"),("个人工业项目","工业项目","#b3a1ff"),("待办与提醒","overview","#ecac53")]):
            line.columnconfigure(i,weight=1,uniform="metric")
            b=tk.Button(line,text=label+"\n—",font=("Microsoft YaHei UI",11,"bold"),bg="#172f46",fg=color,
                        relief="flat",activebackground="#254462",activeforeground="white",cursor="hand2",
                        command=lambda k=key:self._main_window().go(k),pady=8)
            b.grid(row=0,column=i,sticky="ew",padx=4)
            self.cards.append((b,label))
        self.card_order=self.store.kv_get("card_order",list(range(len(self.cards))))
        self.suppressed=set(self.store.kv_get("hidden_cards",[]))
        self.arrange()
        ttk.Button(bar,text="卡片布局",command=self.layout_dialog).pack(side="right")
        self.trend=ttk.Frame(self,padding=5)
        top=ttk.Frame(self.trend)
        top.pack(fill="x")
        ttk.Label(top,text="个人资产趋势  ·  仅统计所有角色均有快照的日期").pack(side="left")
        for d in (90,30,7):
            ttk.Radiobutton(top,text=str(d)+" 天",variable=self.days,value=d,command=self.preferences).pack(side="right")
        self.canvas=tk.Canvas(self.trend,height=120,bg="#122334",highlightthickness=0)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>",lambda _:self.chart())
        self.links=ttk.Frame(self,padding=(6,4))
        self.links.pack(fill="x")
        for text,key in [("导入 SDE","设置"),("蓝图实物","instances"),("生产规划","生产规划"),("批量采购","batch"),("跨星域机会","routes"),("资产定位","locations")]:
            ttk.Button(self.links,text=text,command=lambda k=key:self._main_window().go(k)).pack(side="left",padx=2)
        body=ttk.Notebook(self)
        body.pack(fill="both",expand=True,padx=6,pady=3)
        self.tables={}
        self.hints={}
        for key,title,cols in [
          ("notes","待办",["所属","事项","对象","时间"]),
          ("rank","生产候选",["产品","成本","税费后收入","预计利润","回报率"]),
          ("market","贸易候选",["商品","采购价","卖出价","数量上限","预计净利"]),
          ("owners","资产与资金",["角色或军团","钱包","库存估值","在售估值","订单","工业项目","空闲蓝图","资金占用率"]),
          ("stagnant","积压观察",["所属","物品","数量","未变天数"]),
          ("plans","运输计划",["保存时间","路线","模式","物品种类","资金","体积 m³","预计利润"]),
          ("favorites","我的收藏",["类型 ID","名称","英文名"]),
          ("recent","最近查看",["类型 ID","名称","英文名"])]:
            frame=ttk.Frame(body)
            body.add(frame,text=title)
            hint=self.hints[key]=ttk.Label(frame,padding=5)
            hint.pack(anchor="w")
            box,tree=self.make_tree(frame,[(c,c,130,"w") for c in cols],height=4)
            box.pack(fill="both",expand=True)
            self.tables[key]=tree
            tree.bind("<Double-1>",lambda e,k=key:self.activate(k))
        self.refresh()

    def arrange(self):
        if sorted(self.card_order)!=list(range(len(self.cards))):
            self.card_order=list(range(len(self.cards)))
        line=self.cards[0][0].master
        for i,(button,_) in enumerate(self.cards):
            button.grid_remove()
            line.columnconfigure(i,weight=0,uniform="")
        for col,i in enumerate(k for k in self.card_order if k not in self.suppressed):
            line.columnconfigure(col,weight=1,uniform="metric")
            self.cards[i][0].grid(row=0,column=col,sticky="ew",padx=4)

    def layout_dialog(self):
        win=tk.Toplevel(self)
        win.title("工作台卡片")
        def change(i,delta):
            idx=self.card_order.index(i)
            if delta:
                self.card_order.insert(max(0,idx+delta),self.card_order.pop(idx))
            else:
                self.suppressed.symmetric_difference_update({i})
            self.store.kv_set("card_order",self.card_order)
            self.store.kv_set("hidden_cards",sorted(self.suppressed))
            self.arrange()
            draw()
        def draw():
            for w in win.winfo_children():w.destroy()
            for n,i in enumerate(self.card_order):
                ttk.Label(win,text=self.cards[i][1],padding=8).grid(row=n,column=0,sticky="w")
                for c,(label,d) in enumerate([("上移",-1),("下移",1),("显示" if i in self.suppressed else "隐藏",0)],1):
                    ttk.Button(win,text=label,command=lambda a=i,b=d:change(a,b)).grid(row=n,column=c)
        draw()

    def activate(self,key):
        app=self._main_window()
        sel=self.tables[key].selection()
        if key in ("recent","favorites") and sel:
            tid=int(sel[0])
            row=app.store.type_by_id(tid)
            if row:
                app.fill_items([dict(row)])
                app.title_label.configure(text=row.get("name") or str(tid))
                app.items.selection_set("t%d"%tid)
                app.items.focus("t%d"%tid)
                app.go("物品")
        elif key=="plans" and sel:
            from .insights import report
            plan=self.store.kv_get(sel[0])
            lines=[f"{r['name']}    × {r['qty']:,}" for r in plan["items"]]
            report(self,"装货记录 · 请在出发前重新核价",lines)
        elif key=="market" and sel:
            app.go("routes")
            routes=app._module_panels["routes"]
            routes.query.delete(0,"end")
            routes.query.insert(0,sel[0])
            routes.scan()
        elif key in ("rank","market","notes"):
            app.go({"rank":"利润排行","market":"routes","notes":"overview"}[key])

    def preferences(self):
        for k,v in [("dash_hidden",self.hidden),("dash_days",self.days),("dash_chart",self.history_visible)]:
            self.store.kv_set(k,v.get())
        if self.data:self.paint(self.data)

    def chart(self):
        if not self.data:return
        cutoff=(date.today()-timedelta(days=self.days.get()-1)).isoformat()
        plot(self.canvas,[x for x in self.data["series"] if x[0]>=cutoff] if not self.hidden.get() else [])

    def refresh(self):
        if self._worker:return
        self.run_async("更新工作台",lambda:summary(self.core),self.paint,lambda e:self.info.configure(text=str(e)[:55]))

    def paint(self,data):
        self.data=data
        self.set_status("工作台已更新 · 数据来自本地缓存")
        hide=self.hidden.get()
        def money(value):
            return "••••" if hide else ("—" if value is None else f"{value:,.0f}")
        self.info.configure(text=f'SDE {data["build"] or "未导入"}  ·  钱包 {data["wallets"]}/{data["personal"]}  ·  '+time.strftime("%H:%M"))
        batch=self._main_window()._module_panels.get("batch")
        for (b,label),value in zip(self.cards,[money(data["total"]),money(data["cash"]),money(getattr(batch,"profit",None)),data["running"],len(data["notes"])]):
            b.configure(text=label+"\n"+str(value))
        self.trend.pack_forget()
        if hide:self.canvas.delete("all")
        if self.history_visible.get() and not hide:
            self.trend.pack(fill="x",before=self.links)
            self.chart()
        for tree in self.tables.values():tree.delete(*tree.get_children())
        self.hints["notes"].configure(text="本地缓存 · 可在角色与军团总览记录资产快照" if data["notes"] else "暂无待办事项")
        for row in data["notes"]:
            self.tables["notes"].insert("","end",values=("—",row[1],"—","—") if hide else row)
        scan=data["rank"]
        self.hints["rank"].configure(text=scan.get("label") or "请在利润排行中扫描产品，按预计利润展示正收益候选")
        for n,c,v,p,m in scan.get("rows",[]):
            self.tables["rank"].insert("","end",values=(n,money(c),money(v),money(p),f"{m:.1f}%"))
        self.hints["market"].configure(text=("当前路线" if hide else data["route"]) + (" · "+data["why"] if not data["market"] else " · 即时成交估算"))
        for row in data["market"]:
            self.tables["market"].insert("","end",iid=str(row["type_id"]),values=(row["name"],money(row["ask"]),money(row["bid"]),row["qty"],money(row["net"])))
        from app.hub_sync import HUBS
        self.hints["owners"].configure(text="资金占用率 =（库存估值 + 在售估值）÷（库存估值 + 在售估值 + 钱包）。无余额记录时留空。")
        for owner in data["owners"]:
            busy=owner["inventory_value"]+owner["orders_value"]
            ratio=f"{busy/(busy+owner['cash']):.1%}" if owner["known_cash"] and busy+owner["cash"]>0 and not hide else "—"
            self.tables["owners"].insert("","end",values=(owner["name"],money(owner["cash"] if owner["known_cash"] else None),
                money(owner["inventory_value"]),money(owner["orders_value"]),owner["open_orders"] if owner["open_orders"] is not None else "—",owner["running"],owner["free"],ratio))
        self.hints["stagnant"].configure(text="自本版首次同步起，比较各次同步的库存总量。列出连续 30 天以上数量未变的前 500 项，期间交易可能未被观测。")
        for values in data["stagnant"]:
            self.tables["stagnant"].insert("","end",values=values)
        self.hints["plans"].configure(text="最近 50 份装货方案 · 双击查看历史清单，出发前请刷新行情")
        for key,plan in data["plans"]:
            when=time.strftime("%m-%d %H:%M",time.localtime(int(key.split("/")[1])))
            route=" → ".join(HUBS[i]["name"] for i in plan["route"])
            items=plan["items"]
            self.tables["plans"].insert("","end",iid=key,values=(when,route,plan.get("mode","—"),len(items),
                money(sum(r["cost"] for r in items)),f"{sum(r['space'] for r in items):,.2f}",money(sum(r["net"] for r in items))))
        for key in ("favorites","recent"):
            self.hints[key].configure(text="在物品页收藏商品或打开蓝图计算，双击此处记录返回物品页")
            ids=list(dict.fromkeys(data[key]))
            types=self.store.types_by_ids(ids) if ids else {}
            for tid in ids:
                row=types.get(tid) or {}
                self.tables[key].insert("","end",iid=str(tid),values=(tid,row.get("name") or "待导入",row.get("name_en") or "—"))

