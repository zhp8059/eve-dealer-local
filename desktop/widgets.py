"""Shared scrollable workspace and sortable flat tables."""
import re
import tkinter as tk
from tkinter import ttk


def page(parent, padding=0):
    shell=ttk.Frame(parent)
    shell.rowconfigure(0,weight=1)
    shell.columnconfigure(0,weight=1)
    canvas=tk.Canvas(shell,width=1,height=1,bd=0,highlightthickness=0)
    canvas.grid(row=0,column=0,sticky="nsew")
    vertical=ttk.Scrollbar(shell,command=canvas.yview)
    horizontal=ttk.Scrollbar(shell,orient="horizontal",command=canvas.xview)
    vertical.grid(row=0,column=1,sticky="ns")
    horizontal.grid(row=1,column=0,sticky="ew")
    canvas.configure(xscrollcommand=horizontal.set,yscrollcommand=vertical.set)
    frame=ttk.Frame(canvas,padding=padding)
    frame.shell=shell
    frame.viewport=canvas
    window=canvas.create_window(0,0,anchor="nw",window=frame)
    def layout(event=None):
        width=max(canvas.winfo_width(),frame.winfo_reqwidth())
        height=max(canvas.winfo_height(),frame.winfo_reqheight())
        canvas.itemconfigure(window,width=width,height=height)
        canvas.configure(scrollregion=(0,0,width,height))
        for bar,show in ((horizontal,width>canvas.winfo_width()),(vertical,height>canvas.winfo_height())):
            if show: bar.grid()
            else: bar.grid_remove()
    canvas.bind("<Configure>",layout)
    frame.bind("<Configure>",layout)
    frame.bind("<Map>",layout)
    frame.reflow=layout
    return frame


def wheel(event):
    w=event.widget
    if isinstance(w,(tk.Text,tk.Listbox,ttk.Combobox)):
        return
    if isinstance(w,ttk.Treeview) and w.yview()!=(0.0,1.0):
        return
    while w:
        if hasattr(w,"viewport"):
            scroll=w.viewport.xview_scroll if event.state & 1 else w.viewport.yview_scroll
            scroll(-3 if event.delta>0 else 3,"units")
            return
        w=getattr(w,"master",None)


def typed(value):
    if value is None:
        return None
    s=str(value).strip().replace(",","").upper()
    if s in ("","-","—","未知","缺失","N/A","NONE","--"):
        return None
    if s=="无限":
        return (0,float("inf"))
    match=re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))\s*([KMBT万亿]?)\s*(?:ISK|%|M³|天|小时|件)?",s)
    if match:
        return (0,float(match[1])*{"K":1e3,"M":1e6,"B":1e9,"T":1e12,"万":1e4,"亿":1e8}.get(match[2],1))
    return (1,s)


def ordered(rows,keys,get):
    result=list(rows)
    for key,desc in reversed(keys):
        values={i:typed(get(i,key)) for i in result}
        good=[i for i in result if values[i] is not None]
        result=sorted(good,key=values.get,reverse=desc)+[i for i in result if values[i] is None]
    return result


class SortableTable:
    def __init__(self,tree,store):
        self.tree=tree
        self.keys=[]
        self.original=[]
        self.store=store
        self.names={k:tree.heading(k,"text") for k in tree["columns"]}
        self.key="columns/"+"/".join(self.names.values())
        saved=store.kv_get(self.key,{})
        for k,w in saved.items():
            if k in self.names:
                tree.column(k,width=w)
        for k in self.names:
            if not tree.heading(k,"command"):
                tree.heading(k,command=lambda k=k:self.sort(k))
        tree.bind("<Shift-Button-1>",self.shift,add="+")
        tree.bind("<ButtonRelease-1>",self.save,add="+")
        tree.sortable=self

    def save(self,event):
        t=self.tree
        if t.identify_region(event.x,event.y)=="separator":
            self.store.kv_set(self.key,{k:t.column(k,"width") for k in self.names})

    def shift(self,event):
        t=self.tree
        if t.identify_region(event.x,event.y)=="heading":
            key=t.column(t.identify_column(event.x),"id")
            if (key in self.names or (key=="#0" and hasattr(t,"sort_model"))) and not getattr(t,"custom_sort",False):
                self.sort(key,True)
                return "break"

    def sort(self,key,append=False,descending=None):
        t=self.tree
        if hasattr(t,"sort_model"):
            return t.sort_model(key,append,descending)
        last=dict(self.keys).get(key)
        self.keys=[x for x in self.keys if x[0]!=key] if append else []
        if descending is not None or last is not True:
            self.keys.append((key,descending if descending is not None else last is False))
        rows=t.get_children()
        if set(rows)!=set(self.original):
            self.original=list(rows)
        result=ordered(self.original,self.keys,t.set)
        t.set_children("",*result)
        self.indicate()

    def indicate(self):
        for key,name in self.names.items():
            suffix=next(((" ▼" if desc else " ▲")+str(i+1) for i,(k,desc) in enumerate(self.keys) if k==key),"")
            self.tree.heading(key,text=name+suffix)

