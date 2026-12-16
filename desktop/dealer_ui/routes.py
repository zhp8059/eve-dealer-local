import time,tkinter as tk
from tkinter import ttk,simpledialog
from app.config import REGIONS
from app.dealer.routes import opportunities,history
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
        from app.hub_sync import pair, HUBS
        saved=pair(self.store)
        self.regions={v["name"]:v["id"] for v in REGIONS.values()}
        self.rows={}
        self.days=tk.StringVar(value="30")
        self.points=[]
        self.watch=self.store.kv_get("route_watch",{}) or {}
        bar=ttk.Frame(self,padding=5)
        bar.pack(fill="x")
        self.pair=[]
        for i,label in enumerate(("买入星域","卖出星域")):
            ttk.Label(bar,text=label).pack(side="left")
            b=ttk.Combobox(bar,state="readonly",width=23,values=list(self.regions))
            b.current(list(self.regions.values()).index(saved[i]))
            b.pack(side="left",padx=4)
            self.pair.append(b)
        ttk.Button(bar,text="读取缓存",command=self.scan).pack(side="left")
        ttk.Button(bar,text="同步指定物品",command=lambda:self.scan(True)).pack(side="left",padx=5)
        ttk.Button(bar,text="同步整条路线",command=self.sync_route).pack(side="left")
        bar=ttk.Frame(self,padding=5)
        bar.pack(fill="x")
        self.fields=[]
        for k,v in (("物品名或 ID",""),("资金 ISK","100000000"),("货舱 m³","10000"),("运费 / m³","0"),("单侧滑点 %","1")):
            ttk.Label(bar,text=k).pack(side="left")
            t=ttk.Entry(bar,width=14 if len(self.fields)<2 else 8)
            t.insert(0,v)
            t.pack(side="left",padx=4)
            self.fields.append(t)
        ttk.Label(self,text="即时买卖 · 按整星域最优价估算，含销售税，不计挂单费。盘口总量是上限，成交前请核对具体站点与深度。").pack(anchor="w")
        cols=[("name","物品",160),("ask","采购",95),("bid","卖出",95),("qty","数量上限",84),("net","预计净利",112),("roi","ROI %",75),("density","利润 / m³",95),("daily","日均量",78),("days","占成交天数",95),("note","提示",145)]
        box,self.table=self.make_tree(self,[(k,n,w,"w") for k,n,w in cols],height=8)
        box.pack(fill="both",expand=True,pady=5)
        for k,_,_ in cols:self.table.heading(k,command=lambda col=k:self.sort(col))
        self.table.bind("<<TreeviewSelect>>",self.details)
        for tag,color in [("gain","#30ac83"),("loss","#ea6262"),("warn","#db9229")]:
            self.table.tag_configure(tag,foreground=color)
        bar=ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar,text="目的星域成交均价").pack(side="left")
        for n in ("7","30","90"):
            ttk.Radiobutton(bar,text=n+" 天",value=n,variable=self.days,command=self.details).pack(side="left")
        ttk.Button(bar,text="目标买单价提醒",command=self.alert).pack(side="left",padx=8)
        self.note=ttk.Label(bar)
        self.note.pack(side="left")
        self.canvas=tk.Canvas(self,height=145,bg="#122334",highlightthickness=0)
        self.canvas.pack(fill="x",pady=6)
        self.canvas.bind("<Configure>",lambda e:plot(self.canvas,self.points))
        self.scan()

    def sync_route(self):
        from app.hub_sync import HUBS
        ids=[self.regions[w.get()] for w in self.pair]
        if len(set(ids))<2 or not all(i in HUBS for i in ids):
            return self.set_status("请选择两个不同的贸易中心")
        main=self.core._main_window
        if main.sync_job:
            return self.set_status("正在同步，请稍后重试")
        self.store.kv_set("hub_pair",ids)
        main.sync_public(force=True)
        self.set_status("后台下载两地订单，完成后自动扫描")

    def scan(self,refresh=False):
        a,b=[self.regions[w.get()] for w in self.pair]
        query=self.fields[0].get().strip()
        try:
            cash,cargo,freight,slip=[float(x.get()) for x in self.fields[1:]]
        except ValueError:
            self.set_status("请检查数字格式")
            return
        def work():
            warning=""
            if a==b:raise ValueError("请选择不同星域")
            if refresh:
                found=self.store.q("SELECT type_id FROM types WHERE type_id=? OR name=? OR name_en=? COLLATE NOCASE LIMIT 2",(query,query,query))
                if not query or len(found)!=1:raise ValueError("同步需要输入唯一物品全名或类型 ID")
                tid=found[0][0]
                for region in (a,b):
                    result=self.market.ensure_market_stats([tid],region,force=True)
                    if result.get("errors"):warning="盘口刷新失败，显示缓存。"
                if not self.market.ensure_history(tid,b).get("ok"):warning+="历史更新失败。"
            return opportunities(self.store,a,b,cash,cargo,freight,slip/100,float(self.config.get("market_sales_tax",0.015)),{k.split("/")[1]:v for k,v in self.watch.items() if k.startswith(str(b)+"/")},query),warning
        def done(result):
            rows,warning=result
            self.dest=b
            self.rows={str(r["type_id"]):r for r in rows}
            self.sort("net")
            self.set_status(warning+f"{len(rows)} 项 · 达标 {sum('已达目标' in r['note'] for r in rows)} 项 · 取前 300 项" if rows else warning+"没有符合条件的双边报价，请输入物品全名后同步")
        self.run_async("读取跨星域行情",work,done,lambda e:self.set_status(str(e)))

    def sort(self,key):
        self.table.delete(*self.table.get_children())
        self.points=[]
        self.note.configure(text="")
        plot(self.canvas,[])
        order=sorted(self.rows.items(),key=lambda x:(x[1][key] is not None,x[1][key]),reverse=True)
        for iid,r in order[:300]:
            vals=[r[k] for k in self.table["columns"]]
            tag="warn" if r["note"] else "gain" if r["net"]>0 else "loss"
            self.table.insert("","end",iid=iid,values=[f"{v:,.2f}" if isinstance(v,float) else "—" if v is None else v for v in vals],tags=(tag,))
        if order:self.table.selection_set(order[0][0])

    def alert(self):
        if not self.table.selection():return
        key=f"{self.dest}/{self.table.selection()[0]}"
        n=simpledialog.askfloat("目标价","目的星域买单达到此价时标记，填 0 删除",parent=self,minvalue=0)
        if n is None:return
        if n:self.watch[key]=n
        else:self.watch.pop(key,None)
        self.store.kv_set("route_watch",self.watch)
        self.scan()

    def details(self,event=None):
        if not self.table.selection():return
        r=self.rows[self.table.selection()[0]]
        self.points=[(v["date"],v["average"]) for v in history(self.store,r["type_id"],self.dest,self.days.get())]
        plot(self.canvas,self.points)
        stamp=time.strftime("%m-%d %H:%M",time.localtime(r["stamp"])) if r["stamp"] else "未知"
        self.note.configure(text=f'{r["name"]} · 较早报价 {stamp} · {r["src"]} / {r["dst"]}')

