import tkinter as tk
from tkinter import ttk
from .base import DealerWindow
from .routes import plot
from app.dealer.overview import overview
from app.dealer.wealth import WealthData

class Overview(DealerWindow):
    def __init__(self,parent,core,config,initial_character_id=None):
        super().__init__(parent,core,config,"角色与军团总览",initial_character_id)
        self.add_status_bar(self)
        self.rows={}
        self.points=[]
        bar=ttk.Frame(self,padding=5)
        bar.pack(fill="x")
        for text,fn in [("重读缓存",self.refresh),("记录所选对象今日快照",self.snapshot),("资产定位",lambda:self._main_window().go("locations")),("军团明细",lambda:self._main_window().go("corp-director"))]:
            ttk.Button(bar,text=text,command=fn).pack(side="left",padx=3)
        ttk.Label(self,text="按角色与军团分开估值 · 缺失钱包显示 — · 资产采用缓存均价及基础价，拷贝估值可能偏高").pack(anchor="w")
        box,self.people=self.make_tree(self,[(s,s,w,"w") for s,w in zip(["对象","范围","总估值","钱包","卖单","生产中","未见占用蓝图","工业理论","批量生产学","高级量产"],[140,70,125,115,110,68,106,76,85,76])],height=4)
        box.pack(fill="both",expand=True)
        self.people.bind("<<TreeviewSelect>>",self.detail)
        self.canvas=tk.Canvas(self,bg="#102337",height=124,highlightthickness=0)
        self.canvas.pack(fill="x",pady=4)
        self.canvas.bind("<Configure>",lambda e:plot(self.canvas,self.points))
        self.skill=ttk.Label(self,text="")
        self.skill.pack(anchor="w")
        ttk.Label(self,text="待办 · 工业交付与 72 小时内燃料预警（缓存时间为 UTC）").pack(anchor="w",pady=5)
        box,self.todo=self.make_tree(self,[(s,s,w,"w") for s,w in zip(["所属","事项","对象","时间"],[148,160,260,190])],height=3)
        box.pack(fill="both",expand=True)
        self.refresh()

    def refresh(self):
        self.run_async("汇总角色和军团",lambda:overview(self.core),self.render)

    def render(self,data):
        rows,notes=data
        self.rows={r["scope"]:r for r in rows}
        for table in (self.people,self.todo):table.delete(*table.get_children())
        self.points=[]
        plot(self.canvas,[])
        self.skill.configure(text="")
        for r in rows:
            self.people.insert("","end",iid=r["scope"],values=(r["name"],"军团" if r["scope"].startswith("corp:") else "角色",f'{r["total_value"]:,.0f}',f'{r["cash"]:,.0f}' if r["known_cash"] else "—",f'{r["orders_value"]:,.0f}',r["running"],r["free"],*[r["skills"].get(k,"—") for k in (3380,3387,24625)]))
        for note in notes:self.todo.insert("","end",values=note)
        if rows:self.people.selection_set(rows[0]["scope"])
        self.set_status(f"{len(rows)} 个对象 · {len(notes)} 项待办" if rows else "暂无账户数据，请登录并刷新角色数据")

    def detail(self,event=None):
        if not self.people.selection():return
        key=self.people.selection()[0]
        self.points=[(r["snapshot_date"],r["total_value"]) for r in self.store.asset_snapshots(key) if r["total_value"] is not None][-90:]
        plot(self.canvas,self.points)
        trained=self.rows[key]["skills"]
        text=[f'{name} {int(trained[s]) if s in trained else "—"}' for s,name in [(3380,"工业理论"),(3387,"批量生产学"),(24625,"高级量产技术")]]
        self.skill.configure(text="个人档案与技能缓存    "+"    ".join(text) if key.startswith("char:") else "军团 · 同一军团仅汇总一次")

    def snapshot(self):
        if not self.people.selection():return
        key=self.people.selection()[0]
        service=WealthData(self.store,self.market,self.config)
        self.run_async("记录快照",lambda:service.save_snapshot(key),lambda result:self.detail())

