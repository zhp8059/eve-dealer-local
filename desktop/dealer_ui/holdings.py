import tkinter as tk
from tkinter import ttk
from app.holdings import holdings
from .base import DealerWindow

class Holdings(DealerWindow):
    blueprint=True
    def __init__(self,parent,core,config,initial_character_id=None):
        super().__init__(parent,core,config,"实物明细",initial_character_id)
        self.add_status_bar(self)
        self.rows=[]
        self.view=[]
        self.page=0
        self.sort_keys=[]
        self.sort_key=None
        self.desc=False
        bar=ttk.Frame(self,padding=6)
        bar.pack(fill="x")
        self.query=tk.StringVar()
        self.mode=tk.StringVar(value="全部")
        ttk.Label(bar,text="搜索名称、角色、军团、位置或 ID").pack(side="left")
        e=ttk.Entry(bar,textvariable=self.query,width=24)
        e.pack(side="left",padx=6)
        e.bind("<Return>",lambda _:self.filter())
        if self.blueprint:
            b=ttk.Combobox(bar,textvariable=self.mode,values=["全部","原图 BPO","拷贝 BPC","未知"],state="readonly",width=11)
            b.pack(side="left")
            b.bind("<<ComboboxSelected>>",lambda _:self.filter())
            ttk.Button(bar,text="加入生产规划",command=self.plan).pack(side="right")
        ttk.Button(bar,text="筛选",command=self.filter).pack(side="left")
        ttk.Button(bar,text="重读缓存",command=self.reload).pack(side="left")
        pager=ttk.Frame(self,padding=4)
        pager.pack(fill="x")
        for text,delta in [("上一页",-1),("下一页",1)]:
            ttk.Button(pager,text=text,command=lambda d=delta:self.show(self.page+d)).pack(side="left")
        self.summary=ttk.Label(pager)
        self.summary.pack(side="left",padx=10)
        cols=[("name","物品名称",195),("owner","所属角色 / 军团",145)]
        if self.blueprint:
            cols.extend([("kind","类型",90),("material_efficiency","ME",48),("time_efficiency","TE",48),("runs","剩余流程",85),("job","工业状态",106)])
        else:
            cols.append(("quantity","数量",84))
        cols.extend([("place","星系 / 位置 / 容器 / 机库",380),("item_id","实例 ID",135)])
        self.keys=[x[0] for x in cols]
        box,self.table=self.make_tree(self,[(k,label,w,"w") for k,label,w in cols])
        box.pack(fill="both",expand=True)
        self.table.sort_model=self.sort
        for key in self.keys:
            self.table.heading(key,command=lambda k=key:self.sort(k))
        self.table.tag_configure("原图 BPO",foreground="#409ee0")
        self.table.tag_configure("拷贝 BPC",foreground="#dc8726")
        if self.blueprint:self.table.bind("<Double-1>",lambda _:self.plan())
        self.reload()

    def reload(self):
        def done(rows):
            self.rows=rows
            self.filter()
            self.set_status("数据来自本地 ESI 缓存。如需更新请先刷新角色数据，再重读缓存。")
        self.run_async("正在定位资产",lambda:holdings(self.store,self.blueprint),done)

    def filter(self):
        q=self.query.get().strip().casefold()
        self.view=[r for r in self.rows if self.mode.get() in ("全部",r["kind"]) and
                   (not q or any(q in str(r[k]).casefold() for k in self.keys))]
        if self.sort_key:self.order()
        self.show(0)

    def sort(self,key,append=False,descending=None):
        last=dict(self.sort_keys).get(key)
        self.sort_keys=[x for x in self.sort_keys if x[0]!=key] if append else []
        if descending is not None or last is not True:
            self.sort_keys.append((key,descending if descending is not None else last is False))
        self.sort_key=key
        self.filter()

    def order(self):
        from desktop.widgets import ordered
        def value(i,key):
            r=self.view[i]
            return "无限" if key=="runs" and r["kind"]=="原图 BPO" else r[key]
        self.view=[self.view[i] for i in ordered(range(len(self.view)),self.sort_keys,value)]
        if hasattr(self.table,"sortable"):
            self.table.sortable.keys=self.sort_keys
            self.table.sortable.indicate()

    def show(self,page):
        last=max(0,(len(self.view)-1)//100)
        self.page=min(last,max(0,page))
        start=self.page*100
        self.table.delete(*self.table.get_children())
        for i,r in enumerate(self.view[start:start+100],start):
            vals=["无限" if k=="runs" and r["kind"]=="原图 BPO" else r[k] if r[k]!=None else "—" for k in self.keys]
            self.table.insert("","end",iid=str(i),values=vals,tags=(r["kind"],))
        self.summary.configure(text=f"第 {self.page+1} / {last+1} 页 · {len(self.view)} 条记录" if self.view else "没有匹配记录，请检查筛选条件和 ESI 同步状态")

    def plan(self):
        selected=self.table.selection()
        if not selected:
            self.set_status("请选择一张蓝图")
            return
        r=self.view[int(selected[0])]
        main=self._main_window()
        main.clear_instance()
        main.plan_instance=(r["scope"],r["item_id"],r["type_id"])
        main.plan_target.set("")
        main.plan_runs.set("1")
        main.instance_label.configure(text=f'{r["kind"]} · {r["name"]} · {r["owner"]} · #{r["item_id"]}')
        main.go("生产规划")

class Assets(Holdings):
    blueprint=False
