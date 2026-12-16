import tkinter as tk
from tkinter import ttk,filedialog
from .base import DealerWindow
from app.batch import quote

class Batch(DealerWindow):
    def __init__(self,parent,core,config,initial_character_id=None):
        super().__init__(parent,core,config,"批量采购",initial_character_id)
        self.add_status_bar(self)
        self.profit=None
        self.plans=[]
        self.lines=[]
        self.serial=0
        ttk.Label(self,text="批量采购    ·    先在生产规划中生成计划并加入批次。按完整配方合并，仅抵扣基础材料，工单费用沿用计划。",padding=8).pack(anchor="w")
        bar=ttk.Frame(self)
        bar.pack(fill="x")
        self.scope=tk.StringVar(value="不抵扣")
        self.location=tk.StringVar()
        self.freight=tk.StringVar(value="0")
        self.scopes=ttk.Combobox(bar,textvariable=self.scope,width=18,state="readonly",postcommand=self.options)
        self.scopes.pack(side="left")
        for label,v in [("直属地点 ID（可空）",self.location),("总运费 ISK",self.freight)]:
            ttk.Label(bar,text=label).pack(side="left",padx=4)
            ttk.Entry(bar,textvariable=v,width=14).pack(side="left")
        ttk.Button(bar,text="重新核算",command=self.calculate).pack(side="left",padx=6)
        ttk.Button(bar,text="移除所选",command=self.remove).pack(side="left")
        self.listbox=tk.Listbox(self,height=4)
        self.listbox.pack(fill="x",pady=6)
        self.label=ttk.Label(self,text="尚未加入计划",padding=6)
        self.label.pack(anchor="w")
        actions=ttk.Frame(self)
        actions.pack(fill="x")
        ttk.Button(actions,text="复制 EVE 多买",command=self.copy).pack(side="left")
        ttk.Button(actions,text="导出采购清单",command=self.export).pack(side="left")
        from .insights import planning
        ttk.Button(actions,text="分层成本与异地销售",command=lambda:planning(self)).pack(side="left")
        ttk.Button(actions,text="当前角色排程",command=lambda:planning(self,True)).pack(side="left")
        box,self.table=self.make_tree(self,[(k,k,w,"w") for k,w in zip(["材料","需求","抵扣","采购","单价","价源"],[230,90,90,90,110,140])])
        box.pack(fill="both",expand=True)
        for v in (self.scope,self.location,self.freight):
            v.trace_add("write",lambda *_:self.invalidate())

    def options(self):
        self.scopes["values"]=["不抵扣"]+[r["scope"] for r in self.store.q("SELECT DISTINCT scope FROM assets ORDER BY scope")]

    def invalidate(self):
        self.profit=None
        self.serial+=1
        self.table.delete(*self.table.get_children())
        self.lines=[]
        self.label.configure(text="参数已更改，请重新核算")

    def add(self,p):
        self.plans.append(p)
        self.listbox.insert("end",f'{p["root_name"]} × {p["runs"]} 流程    ME {p["me"]} / TE {p["te"]}')
        self.calculate()

    def remove(self):
        if self.listbox.curselection():
            i=self.listbox.curselection()[0]
            self.plans.pop(i)
            self.listbox.delete(i)
            self.calculate()

    def calculate(self):
        self.invalidate()
        if not self.plans:
            self.label.configure(text="尚未加入计划")
            return
        args=(list(self.plans),None if self.scope.get()=="不抵扣" else self.scope.get(),self.location.get().strip(),self.freight.get())
        serial=self.serial
        def work():
            return quote(self.core,*args[:3],float(args[3] or 0))
        def done(r):
            if serial!=self.serial:return
            for t,n,u,b,p in r["rows"]:
                name=r["names"].get(t) or str(t)
                self.table.insert("","end",values=(name,n,u,b,f"{p:,.2f}" if p else "缺价",r["sources"][t,"material"]))
                if b:self.lines.append(f"{name} {b}")
            if r["missing"]:
                self.label.configure(text="缺少报价，暂停利润估算 · "+", ".join(r["names"].get(t) or str(t) for t in sorted(r["missing"])[:8]))
                return
            self.profit=r["profit"]
            hourly=f'{r["hourly"]:,.0f}' if r["hourly"] is not None else "—"
            roi=f'{r["roi"]:.1%}' if r["roi"] is not None else "—"
            self.label.configure(text=f'现金需求 {r["cash"]:,.0f}    库存机会成本 {r["cost"]-r["cash"]:,.0f}    工单 {r["job"]:,.0f}    销售费用 {r["tax"]:,.0f}\n预计净利 {r["profit"]:,.0f}    ROI {roi}    每槽时 {hourly}    保本销售额 {r["breakeven"]:,.0f}    缓存星域 {r["region"]}',
                                 foreground="#29a875" if r["profit"]>=0 else "#ef6262")
        self.run_async("合并采购清单",work,done,lambda e:self.label.configure(text=str(e)))

    def copy(self):
        if self.lines:
            self.clipboard_clear()
            self.clipboard_append("\n".join(self.lines))
            self.set_status("已复制 %d 项"%len(self.lines))

    def export(self):
        if not self.lines:return
        path=filedialog.asksaveasfilename(parent=self,defaultextension=".txt",initialfile="采购清单.txt")
        if path:
            with open(path,"w",encoding="utf8") as f:f.write("\n".join(self.lines))
            self.set_status("已导出采购清单")

