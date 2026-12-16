"""Read-only planning views for historical market data and production."""
import tkinter as tk
from tkinter import ttk
import time
from app.dealer import insights
from app.hub_sync import pair,HUBS
from app.dealer.trade import preferences
from app.batch import compare


def report(parent,title,lines):
    win=tk.Toplevel(parent)
    win.title(title)
    box=tk.Text(win,width=86,height=25,padx=16,pady=14,wrap="word")
    bar=ttk.Scrollbar(win,command=box.yview)
    bar.pack(side="right",fill="y")
    box.configure(yscrollcommand=bar.set)
    box.pack(expand=True,fill="both")
    box.insert("end","\n".join(lines))
    box.configure(state="disabled")
    return win


def route_details(panel):
    if not panel.table.selection():
        return panel.set_status("请先选择商品")
    row=panel.rows[panel.table.selection()[0]]
    db=panel.store
    a,b=pair(db)
    p=panel.options
    samples=insights.replay(db,a,b,row["type_id"],row["size"],p,int(panel.days.get()))
    lines=[row["name"]+" · 当前方案",f"投入 {row['cost']:,.2f} ISK   货舱 {row['space']:,.2f} m³   净利 {row['net']:,.2f} ISK",
           f"运输 {row['space']*p['freight']:,.2f} ISK   税 {p['tax']:g}%   双边各预留滑点 {p['slip']:g}%",
           f"挂单费 {p['broker']:g}% · 挂单估算受星域日均量限制，实际成交时间未知" if row["listing"] else "仅计算两地空间站内的可见订单",
           "",f"目的星域成交均价波动率（相邻记录收益率标准差） {insights.volatility(panel.averages)}",
           f"近 {panel.days.get()} 天即时成交回测 · {len(samples)} 份本地盘口 · 按当前参数逐份重算"]
    if samples:
        lines.append(f"正收益样本 {sum(net>0 for _,net in samples)} 份 · 单次平均净利 {sum(n for _,n in samples)/len(samples):,.2f} ISK")
        lines.extend(time.strftime("%m-%d %H:%M",time.localtime(t))+f"    {n:,.2f} ISK" for t,n in samples[-15:])
    else:
        lines.append("暂无盘口样本。设置目标买价后，后续同步会记录该物品。")
    lines.extend(["","逐档成交 · 数量 / 采购价 / 售出价 / 净利"])
    lines.extend(f"{n:,}    {ask:,.2f}    {bid:,.2f}    {n*profit:,.2f}" for n,cost,profit,ask,bid in row["fills"])
    report(panel,"订单深度与历史回测",lines)


def logistics(panel):
    db=panel.store
    a,b=pair(db)
    def done(path):
        lines=[HUBS[a]["name"]+" → "+HUBS[b]["name"]]
        if path:
            lines.append(f"星门最短路线 · {len(path)-1} 跳 · 实时危险情况未知")
            lines.extend(f"{i:2}   {name}   "+("安等未知" if ss is None else f"{ss:.2f} "+("⚠ 低安或零安" if ss<.45 else "")) for i,(name,ss) in enumerate(path))
        else:
            lines.append("缺少星门路线数据，请在设置中重新导入新版 SDE。")
        win=report(panel,"物流与运费比较",lines)
        controls=ttk.Frame(win,padding=8)
        controls.pack(fill="x",side="bottom")
        fields=[]
        for label,val in [("体积 m³",panel.options["cargo"]),("自运总成本",0),("委托单价 / m³",panel.options["freight"])]:
            ttk.Label(controls,text=label).pack(side="left")
            var=tk.StringVar(value=str(val))
            fields.append(var)
            ttk.Entry(controls,textvariable=var,width=10).pack(side="left")
        msg=ttk.Label(win,padding=8)
        msg.pack(side="bottom")
        def update(*args):
            try:
                space,own,rate=map(lambda v:float(v.get()),fields)
                if min(space,own,rate)<0:raise ValueError
                msg.configure(text=f"委托总价 {space*rate:,.2f} ISK · 相对自运多支出 {space*rate-own:+,.2f} ISK")
            except ValueError:
                msg.configure(text="请填写非负数")
        for var in fields:var.trace_add("write",update)
        update()
    panel.run_async("读取星门路线",lambda:insights.path(db,a,b),done)


def planning(panel,schedule=False):
    plans=list(panel.plans)
    if not plans:return panel.set_status("请先加入生产计划")
    cid=panel._main_window().current_character_id()
    if schedule and not cid:return panel.set_status("请先选择生产角色")
    def work():
        if schedule:
            return ["按当前角色技能、可用蓝图、空闲槽位和原计划工时估算。单个计划按依赖顺序串行。",""]+insights.schedule(panel.store,plans,cid)
        return compare(panel.core,plans,preferences(panel.store,panel.config))
    panel.run_async("核对生产计划",work,lambda lines:report(panel,"排程建议" if schedule else "分层成本与异地销售",lines),
                    lambda e:panel.set_status(str(e)))

