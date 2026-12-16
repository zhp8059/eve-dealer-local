"""Unified desktop routes and task strip."""
import time
import tkinter as tk
from tkinter import ttk
from desktop.dealer_ui.registry import MODULES

GROUPS = {
    "物品数据库": ["物品"],
    "工业制造": ["蓝图计算","blueprint-library","instances","研究模拟","生产规划","batch","工业项目","refining","planets"],
    "市场贸易": ["routes","product-analysis","利润排行","价格对比","appraisal","contracts","lp-store","macro-economy","custom-prices"],
    "资产管理": ["库存","locations","asset-wealth"],
    "角色管理": ["overview","character-profile"],
    "军团管理": ["corp-director"],
    "数据中心": ["maintenance","设置","secretary"],
}
LABELS = {m["key"]:m["label"] for m in MODULES}

class Navigation:
    def routes(self, parent):
        self.history = []
        self.route = None
        self.links = {}
        frame = ttk.Frame(parent, padding=4)
        frame.pack(side="left",fill="y")
        ttk.Button(frame,text="‹  返回上一页",command=self.back).pack(fill="x",pady=4)
        tree = self.routes_tree = ttk.Treeview(frame,show="tree",selectmode="browse")
        tree.column("#0", width=168,stretch=False)
        sb = ttk.Scrollbar(frame,command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        self.links["首页概览"]="home"
        tree.insert("", "end",iid="home",text="首页概览")
        for group, keys in GROUPS.items():
            node = tree.insert("", "end", text=group, open=group in ("工业制造","物品数据库"))
            for key in keys:
                label = LABELS.get(key,key)
                self.links[label]=key
                tree.insert(node,"end",iid=key,text=label)
        def select(event):
            selected = tree.selection()
            if selected and selected[0]!=self.route and selected[0] in self.links.values():
                self.go(selected[0])
        tree.bind("<<TreeviewSelect>>",select)
        self.root.bind("<Alt-Left>",lambda e:self.back())
        self.root.bind_class("Treeview","<Button-3>",self.table_menu,add="+")
        self.root.bind_class("Treeview","<Control-c>",self.copy_row,add="+")

    def copy_row(self,event):
        tree=event.widget
        lines=[]
        for iid in tree.selection():
            row=tree.item(iid)
            lines.append("\t".join(map(str,[row["text"]]+list(row["values"] or []))).strip())
        if lines:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))

    def table_menu(self,event):
        t=event.widget
        item=t.identify_row(event.y)
        if item and item not in t.selection():
            t.selection_set(item)
        menu=tk.Menu(t,tearoff=False)
        menu.add_command(label="复制选中行",command=lambda:self.copy_row(event))
        cols=list(t["columns"])
        if cols:
            menu.add_command(label="显示所有列",command=lambda:t.configure(displaycolumns="#all"))
            col=t.identify_column(event.x)
            if col and col!="#0":
                key=t.column(col,"id")
                visible=list(t["displaycolumns"])
                if "#all" in visible:
                    visible=cols
                if len(visible)>1:
                    menu.add_command(label="隐藏此列",command=lambda:t.configure(displaycolumns=[v for v in visible if v!=key]))
                def copy_cell():
                    self.root.clipboard_clear()
                    self.root.clipboard_append(t.set(item,key))
                if item:
                    menu.add_command(label="复制单元格",command=copy_cell)
                def sort(reverse):
                    if hasattr(t,"sortable"):
                        t.sortable.sort(key,descending=reverse)
                menu.add_command(label="升序",command=lambda:sort(False))
                menu.add_command(label="降序",command=lambda:sort(True))
        menu.tk_popup(event.x_root,event.y_root)

    def go(self,key,record=True):
        if key!=self.route and record and self.route:
            self.history=(self.history+[self.route])[-50:]
        self.route=key
        if key in LABELS:
            self.open_module(key)
        else:
            self.on_nav(key)
        self.mark_route(key)

    def back(self):
        if self.history:
            self.go(self.history.pop(),False)

    def mark_route(self,key):
        t=self.routes_tree
        if t.exists(key) and t.selection()!=(key,):
            t.selection_set(key)
            t.see(key)

    def theme(self,dark):
        st=ttk.Style(self.root)
        bg,fg,panel,edge=("#101c2d","#e1edf9","#192c42","#34516b") if dark else ("#eef3f8","#19344b","white","#c7d6e2")
        self.root.configure(bg=bg)
        st.configure(".",background=bg,foreground=fg,fieldbackground=panel,bordercolor=edge)
        for name in ("TButton","Treeview.Heading","TNotebook.Tab","Treeview","TEntry","TCombobox","TSpinbox"):
            st.configure(name,background=panel,fieldbackground=panel,foreground=fg,bordercolor=edge)
        st.map("TButton",background=[("active","#096b85")],foreground=[("active","white")])
        st.map("TCombobox",fieldbackground=[("readonly",panel)],foreground=[("readonly",fg)])
        st.configure("Horizontal.TProgressbar",background="#08ac98",troughcolor=edge,thickness=16)
        self.store.kv_set("dark_ui",dark)

    def tick(self):
        jobs=self._progress_jobs
        if jobs:
            j=jobs[-1]
            elapsed=time.monotonic()-j["start"]
            total=j.get("maximum")
            done=j.get("value") or 0
            label=j["text"][:32]
            if total:
                label+=f"    {min(100,100*done/total):.0f}%    {done:,} / {total:,}"
                if done and done<total:
                    label+=f"    预计剩余 {elapsed*(total-done)/done:.0f} 秒"
            self.task_label.configure(text=f"{label}    已用 {elapsed:.0f} 秒")
        else:
            self.task_label.configure(text="就绪")
        self.cancel_button.configure(state="normal" if self.core.sde.busy() or getattr(self,"sync_job",None) else "disabled")
        self._tick_id=self.root.after(300,self.tick)

