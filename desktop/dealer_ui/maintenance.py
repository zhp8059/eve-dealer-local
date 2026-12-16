import os,webbrowser,json
from pathlib import Path
from tkinter import filedialog
from tkinter import ttk,messagebox
from app import backups,__version__
from .base import DealerWindow

class Maintenance(DealerWindow):
    def __init__(self,parent,core,config,initial_character_id=None):
        super().__init__(parent,core,config,"备份与维护",initial_character_id)
        self.add_status_bar(self)
        self.db=self.store.path
        self.folder=backups.folder(self.db)
        self.folder.mkdir(exist_ok=True)
        ttk.Label(self,text="数据库备份与恢复",font=("Microsoft YaHei UI",14,"bold"),padding=10).pack(anchor="w")
        ttk.Label(self,text="升级、更新已有 SDE 和恢复前自动创建备份。备份含角色数据，仅供本机保管，切勿上传。\n不含程序配置与本机密钥。恢复前请关闭其他运行实例，恢复后可能需要重新授权。",padding=8).pack(anchor="w")
        bar=ttk.Frame(self,padding=6)
        bar.pack(fill="x")
        for name,fn in [("立即备份",self.create),("刷新列表",self.refresh),("打开目录",lambda:os.startfile(self.folder)),("下次启动恢复",self.restore),("取消恢复",self.cancel)]:
            ttk.Button(bar,text=name,command=fn).pack(side="left",padx=3)
        box,self.table=self.make_tree(self,[("file","备份文件",360,"w"),("purpose","原因",150,"w"),("size","大小 MB",100,"e")],height=6)
        box.pack(fill="both",expand=True,padx=8)
        self.stats=ttk.Label(self,padding=8)
        self.stats.pack(anchor="w")
        bar=ttk.Frame(self,padding=6)
        bar.pack(fill="x")
        ttk.Button(bar,text="清理过期 HTTP 缓存",command=self.clean).pack(side="left")
        ttk.Button(bar,text="查看发布页 · 当前 v"+__version__,command=lambda:webbrowser.open("https://github.com/zhp8059/eve-dealer-local/releases")).pack(side="left",padx=8)
        ttk.Button(bar,text="导出本地偏好",command=self.export_prefs).pack(side="left")
        ttk.Button(bar,text="导入本地偏好",command=self.import_prefs).pack(side="left")
        self.refresh()

    def export_prefs(self):
        path=filedialog.asksaveasfilename(parent=self,defaultextension=".json",initialfile="EVE-偏好.json")
        if not path:return
        data={k:self.store.kv_get(k) for k in ("route_watch","dark_ui","favorite_ids","dash_hidden","dash_days","dash_chart")}
        Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
        self.set_status("已导出主题、目标价和工作台偏好，不含角色及授权")

    def import_prefs(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[("偏好设置","*.json")])
        if not path:return
        try:
            import math,re
            data=json.loads(Path(path).read_text(encoding="utf8"))
            checks={
              "route_watch":lambda x:isinstance(x,dict) and all(re.fullmatch(r"[0-9]+/[0-9]+",k) and type(v) in (int,float) and math.isfinite(v) and v>0 for k,v in x.items()),
              "dark_ui":lambda x:type(x)==bool,
              "favorite_ids":lambda x:isinstance(x,list) and all(type(i)==int and i>0 for i in x),
              "dash_chart":lambda x:type(x)==bool,
              "dash_hidden":lambda x:type(x)==bool,
              "dash_days":lambda x:x in (7,30,90)}
            values={k:v for k,v in data.items() if v is not None}
            if not values or not all(k in checks and checks[k](v) for k,v in values.items()):raise ValueError("不支持的偏好文件")
            if not messagebox.askyesno("导入偏好","覆盖文件内列出的偏好？重启程序后全部生效。",parent=self):return
            with self.store.conn() as conn:
                conn.executemany("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",[(k,json.dumps(v)) for k,v in values.items()])
            self.set_status("已导入偏好，请重启")
        except Exception as exc:self.set_status("未导入："+str(exc))

    def refresh(self,*_):
        self.table.delete(*self.table.get_children())
        for f in sorted(self.folder.glob("*.db"),reverse=True):
            reason=next((label for key,label in [("upgrade","升级前"),("before-restore","恢复前"),("manual","手动"),("sde","SDE 更新前")] if f.stem.endswith(key)),"其他")
            self.table.insert("","end",iid=f.name,values=(f.name,reason,f"{f.stat().st_size/1048576:.2f}"))
        info=self.store.cache_stats()
        pending=self.folder/"pending.txt"
        self.stats.configure(text=f'HTTP 缓存 {info["entries"]} 条 · {info["bytes"]/1048576:.1f} MB    '+("等待恢复 "+pending.read_text(encoding="utf8") if pending.exists() else "未安排恢复"))

    def create(self):
        self.run_async("正在备份数据库",lambda:backups.backup(self.db),self.refresh)

    def restore(self):
        if not self.table.selection():return
        name=self.table.selection()[0]
        if messagebox.askyesno("安排恢复",f"下次正常启动时将用 {name} 替换本机数据库，当前库会先备份。确认恢复？",parent=self):
            self.run_async("验证备份",lambda:backups.schedule(self.db,name),self.refresh)

    def cancel(self):
        if self._worker:return
        (self.folder/"pending.txt").unlink(missing_ok=True)
        self.refresh()

    def clean(self):
        self.run_async("清理过期缓存",lambda:self.store.x("DELETE FROM http_cache WHERE expires>0 AND expires<strftime('%s','now')"),self.refresh)

