import time,tkinter as tk
from tkinter import ttk,simpledialog
from app.hub_sync import HUBS,pair
from app.dealer import trade
from app.dealer.routes import history
from .base import DealerWindow


def plot(canvas, points, unit="ISK"):
    canvas.delete("all")
    w=max(300,canvas.winfo_width())
    h=max(90,canvas.winfo_height())
    if not points:
        canvas.create_text(18,30,text="当前周期暂无数据",anchor="w",fill="#aec6de")
        return
    values=[p[1] for p in points]
    hi,lo=max(values),min(values)
    coords=[]
    for i,v in enumerate(values):
        x=18+(w-36)*i/max(1,len(points)-1)
        y=h-28-(h-60)*(v-lo)/(hi-lo or 1)
        coords.extend((x,y))
    if len(points)>1:canvas.create_line(*coords,fill="#42d2bc",width=2)
    x,y=coords[-2:]
    canvas.create_oval(x-3,y-3,x+3,y+3,fill="#42d2bc")
    canvas.create_text(18,14,text=f"{unit}    最新 {values[-1]:,.2f}     最低 {lo:,.2f}     最高 {hi:,.2f}     {len(points)} 个记录日",anchor="w",fill="white")
    for x,anchor,p in [(18,"w",points[0]),(w-18,"e",points[-1])]:
        canvas.create_text(x,h-12,text=p[0],anchor=anchor,fill="#abc5df")


class Routes(DealerWindow):
    def __init__(self,parent,core,config,initial_character_id=None):
        super().__init__(parent,core,config,"跨星域机会",initial_character_id)
        self.add_status_bar(self)
        self.rows={}
        self.points=[]
        self.keys=[("net",True)]
        self.page=0
        self.days=tk.StringVar(value="30")
        self.watch=self.store.kv_get("route_watch",{}) or {}
        self.options=trade.preferences(self.store,config)
        self.regions={v["name"]:v["id"] for v in HUBS.values()}
        def bar():
            row=ttk.Frame(self,padding=(6,3))
            row.pack(fill="x")
            return row
        row=bar()
        self.mode=tk.StringVar(value="即时成交")
        for name in ("即时成交","挂单估算"):
            ttk.Radiobutton(row,text=name,value=name,variable=self.mode,command=self.scan).pack(side="left",padx=6)
        self.pair=[]
        for i,rid in enumerate(pair(self.store)):
            if i:
                ttk.Button(row,text="⇄",width=4,command=self.swap).pack(side="left")
            box=ttk.Combobox(row,state="readonly",width=23,values=list(self.regions))
            box.set(HUBS[rid]["name"])
            box.pack(side="left",padx=5)
            box.bind("<<ComboboxSelected>>",lambda e:self.scan())
            self.pair.append(box)
        ttk.Button(row,text="同步整条路线",command=lambda:self.scan(True)).pack(side="left")
        row=bar()
        self.query=ttk.Entry(row,width=18)
        ttk.Label(row,text="物品 / 分类 / ID").pack(side="left")
        self.query.pack(side="left",padx=5)
        self.query.bind("<Return>",lambda e:self.scan())
        self.fields={}
        for k,label in [("cash","资金"),("cargo","货舱 m³"),("freight","运费/m³"),("slip","单侧滑点 %"),
                        ("tax","税 %"),("broker","挂单费 %"),("profit","最低净利"),("roi","ROI %"),
                        ("density","利润/m³"),("daily","日均量"),("orders","目的订单数"),("days","最多天数")]:
            if k in ("tax","daily"): row=bar()
            ttk.Label(row,text=label).pack(side="left")
            var=self.fields[k]=tk.StringVar(value=f"{self.options[k]:,}")
            ttk.Entry(row,textvariable=var,width=15 if k=="cash" else 9).pack(side="left",padx=4)
        self.flags={}
        for label in ("仅收藏","有库存","异常价","旧报价"):
            var=self.flags[label]=tk.BooleanVar()
            ttk.Checkbutton(row,text=label,variable=var,command=self.scan).pack(side="left")
        ttk.Button(row,text="扫描",command=self.scan).pack(side="left")
        self.info=ttk.Label(bar(),foreground="#259caa")
        self.info.pack(anchor="w")
        cols=[("name","物品",155),("ask","采购均价",95),("bid","售出均价",95),("qty","数量",72),
              ("net","净利润",110),("roi","ROI %",76),("density","利润/m³",90),("space","占用 m³",85),
              ("orders","订单数",65),("daily","日均量",70),("days","占用天数",80),("note","提示",145)]
        box,self.table=self.make_tree(self,[(k,n,w,"w") for k,n,w in cols],height=10)
        box.pack(fill="both",expand=True,pady=4)
        self.table.sort_model=self.sort
        for k,_,_ in cols:
            self.table.heading(k,command=lambda col=k:self.sort(col))
        self.table.bind("<<TreeviewSelect>>",self.details)
        self.table.tag_configure("warn",foreground="#db9229")
        row=bar()
        ttk.Button(row,text="上一页",command=lambda:self.turn(-1)).pack(side="left")
        self.counter=ttk.Label(row)
        self.counter.pack(side="left",padx=6)
        ttk.Button(row,text="下一页",command=lambda:self.turn(1)).pack(side="left")
        self.strategy=ttk.Combobox(row,state="readonly",width=11,values=["利润优先","货舱优先","稳健优先"])
        self.strategy.current(0)
        self.strategy.pack(side="left",padx=8)
        ttk.Button(row,text="生成装货清单",command=self.loadout).pack(side="left")
        ttk.Button(row,text="目标买单提醒",command=self.alert).pack(side="left",padx=8)
        ttk.Button(row,text="更新所选历史",command=self.fetch).pack(side="left")
        from .insights import route_details,logistics
        ttk.Button(row,text="深度与回测",command=lambda:route_details(self)).pack(side="left")
        ttk.Button(row,text="星门路线",command=lambda:logistics(self)).pack(side="left")
        row=bar()
        self.chart_mode=tk.StringVar(value="均价")
        for kind in ("均价","成交量"):
            ttk.Radiobutton(row,text=kind,value=kind,variable=self.chart_mode,command=self.details).pack(side="left")
        for n in ("7","30","90"):
            ttk.Radiobutton(row,text=n+" 天",value=n,variable=self.days,command=self.details).pack(side="left")
        self.note=ttk.Label(row)
        self.note.pack(side="left",padx=6)
        self.canvas=tk.Canvas(self,height=120,bg="#122334",highlightthickness=0)
        self.canvas.pack(fill="x",pady=4)
        self.canvas.bind("<Configure>",lambda e:self.draw_chart())
        self.scan()

    def swap(self):
        a,b=self.pair
        first=a.get()
        a.set(b.get())
        b.set(first)
        self.scan()

    def scan(self,refresh=False):
        if getattr(self,"pending_scan",None):
            self.after_cancel(self.pending_scan)
            self.pending_scan=None
        if self._worker:
            self.pending_scan=self.after(180,lambda:self.scan(refresh))
            return
        route=[self.regions[w.get()] for w in self.pair]
        self.previous_selection=self.table.selection()
        self.rows={}
        self.render()
        if route[0]==route[1]:
            return self.info.configure(text="请选择两个不同贸易中心")
        try:
            p={k:float(v.get().replace(",","")) for k,v in self.fields.items()}
            trade.validate(p)
        except ValueError:
            return self.info.configure(text="请检查数值、费率和滑点")
        main=self._main_window()
        if route!=list(pair(self.store)) or p!=trade.preferences(self.store,self.config):
            if main.sync_job:
                return self.info.configure(text="正在同步，完成后将重新扫描当前设置")
            self.store.kv_set("hub_pair",route)
            self.store.kv_set("trade_settings",p)
        if refresh:
            main.sync_public(force=True)
        self.dest=route[1]
        self.options=p
        listing=self.mode.get()=="挂单估算"
        query=self.query.get().strip()
        flags=[k for k,v in self.flags.items() if v.get()]
        self.info.configure(text="正在读取两地空间站订单…")
        def done(result):
            rows,why=result
            self.rows={str(r["type_id"]):r for r in rows}
            time_hint=time.strftime("%m-%d %H:%M",time.localtime(rows[0]["stamp"])) if rows else ""
            self.info.configure(text=f"{len(rows):,} 项 · ESI {time_hint} · "+why,wraplength=900)
            self.page=0
            self.render()
        self.run_async("扫描空间站订单",lambda:trade.scan(self.store,p,listing,query,flags,route),done,
                       lambda e:self.info.configure(text=str(e)))

    def sort(self,key,append=False,descending=None):
        last=dict(self.keys).get(key)
        self.keys=[item for item in self.keys if item[0]!=key] if append else []
        if descending is not None or last is not True:
            self.keys.append((key,descending if descending is not None else last is False))
        self.page=0
        self.render()

    def turn(self,step):
        self.page=max(0,min(self.page+step,(len(self.rows)-1)//100))
        self.render()

    def render(self):
        from desktop.widgets import ordered
        selected=self.table.selection() or getattr(self,"previous_selection",())
        self.table.delete(*self.table.get_children())
        self.points=[]
        self.note.configure(text="")
        plot(self.canvas,[])
        order=ordered(self.rows,self.keys,lambda i,k:self.rows[i][k])
        if getattr(self,"previous_selection",None) and order:
            if self.previous_selection[0] in order:
                self.page=order.index(self.previous_selection[0])//100
            self.previous_selection=None
        self.counter.configure(text=f"{self.page+1} / {max(1,(len(order)+99)//100)}")
        if hasattr(self.table,"sortable"):
            self.table.sortable.keys=self.keys
            self.table.sortable.indicate()
        for iid in order[self.page*100:self.page*100+100]:
            r=self.rows[iid]
            vals=[r[k] for k in self.table["columns"]]
            self.table.insert("","end",iid=iid,values=[f"{v:,.2f}" if isinstance(v,float) else "—" if v is None else v for v in vals],tags=("warn",) if r["note"] else ())
        if order:
            self.table.selection_set(selected[0] if selected and self.table.exists(selected[0]) else order[self.page*100])

    def fetch(self):
        if not self.table.selection():return
        tid=int(self.table.selection()[0])
        dest=self.dest
        self.run_async("补充历史",lambda:self.market.ensure_history(tid,dest),
                       lambda r:self.scan() if r.get("ok") else self.set_status(r["message"]))

    def loadout(self):
        import csv
        from tkinter import filedialog
        items=trade.manifest(self.rows.values(),self.options,self.strategy.get())
        if not items:
            return self.set_status("没有适合装货的有效报价，请刷新或调整筛选")
        win=tk.Toplevel(self)
        win.title("装货建议 · "+self.mode.get())
        summary="   ".join(f"{label} {sum(r[k] for r in items):,.2f}" for label,k in
                           [("含运费投入","cost"),("预计净利","net"),("体积 m³","space")])
        usage=f"资金利用率 {sum(r['cost'] for r in items)/self.options['cash']:.1%}    货舱利用率 {sum(r['space'] for r in items)/self.options['cargo']:.1%}"
        ttk.Label(win,text=summary+"\n"+usage,padding=10).pack()
        lines="\n".join(f"{r['name']}\t{r['qty']}" for r in items)
        box=tk.Text(win,width=64,height=20)
        box.insert("1.0",lines)
        box.configure(state="disabled")
        box.pack(fill="both",expand=True)
        def export():
            path=filedialog.asksaveasfilename(parent=win,defaultextension=".csv")
            if path:
                with open(path,"w",encoding="utf-8-sig",newline="") as stream:
                    writer=csv.writer(stream)
                    writer.writerow(["物品","数量","投入","净利润","体积"])
                    writer.writerows([r[k] for k in ("name","qty","cost","net","space")] for r in items)
        route=pair(self.store)
        mode=self.mode.get()
        def save():
            self.store.kv_set("manifest/"+str(int(time.time())),dict(route=route,mode=mode,items=items))
            win.title("装货建议 · 已保存")
        ttk.Button(win,text="复制多买",command=lambda:(self.clipboard_clear(),self.clipboard_append(lines))).pack(side="left")
        ttk.Button(win,text="导出 CSV",command=export).pack(side="left")
        ttk.Button(win,text="保存计划",command=save).pack(side="left")


    def alert(self):
        if not self.table.selection():return
        key=f"{self.dest}/{self.table.selection()[0]}"
        n=simpledialog.askfloat("目标价","目的星域买单达到此价时标记，填 0 删除",parent=self,minvalue=0)
        if n is None:return
        if n:self.watch[key]=n
        else:self.watch.pop(key,None)
        self.store.kv_set("route_watch",self.watch)
        self.scan()

    def draw_chart(self):
        plot(self.canvas,self.points,"件" if self.chart_mode.get()=="成交量" else "ISK")

    def details(self,event=None):
        if not self.table.selection():return
        r=self.rows[self.table.selection()[0]]
        data=history(self.store,r["type_id"],self.dest,self.days.get())
        self.averages=[v["average"] for v in data]
        metric="volume" if self.chart_mode.get()=="成交量" else "average"
        self.points=[(v["date"],v[metric] or 0) for v in data]
        self.draw_chart()
        stamp=time.strftime("%m-%d %H:%M",time.localtime(r["stamp"])) if r["stamp"] else "未知"
        self.note.configure(text=f'{r["name"]} · 较早报价 {stamp} · {len(r["fills"])} 档 · 含运费投入 {r["cost"]:,.0f} · 目的星域{self.chart_mode.get()}')

