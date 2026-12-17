using Microsoft.Data.Sqlite;
using Microsoft.Win32;
using System.IO;
using System.Windows;
using System.Windows.Controls;

namespace Dealer;

internal record DatabaseInfo(string Kind,long Types,long Orders,long Characters,long Bytes,long FreeBytes)
{
    public override string ToString()=>$"{Kind}   ·   物品 {Types:N0}   ·   订单 {Orders:N0}   ·   角色 {Characters:N0}"+
        $"\n逻辑容量 {Bytes/1048576d:N2} MiB   ·   已分配使用 {(Bytes-FreeBytes)/1048576d:N2} MiB   ·   可复用空闲页 {FreeBytes/1048576d:N2} MiB（{(double)FreeBytes/Bytes:P1}）";
}

internal static class Backup
{
    internal static DatabaseInfo Inspect(string file)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText="PRAGMA integrity_check";
        if(cmd.ExecuteScalar() as string!="ok")throw new InvalidDataException("SQLite 完整性检查失败。");
        cmd.CommandText="SELECT name FROM sqlite_master WHERE type='table'";
        HashSet<string> tables=[];
        using(var reader=cmd.ExecuteReader())while(reader.Read())tables.Add(reader.GetString(0));
        long Count(string table,string column)
        {
            if(!tables.Contains(table))return 0;
            cmd.CommandText=$"SELECT count({column}) FROM {table}";
            return (long)cmd.ExecuteScalar()!;
        }
        string kind;
        if(tables.IsSupersetOf(["characters","types","groups","assets","blueprints"]))kind="旧版业务库";
        else if(tables.IsSupersetOf(["catalog","types","activity_materials","solar_systems","gates"]))kind="独立 SDE 库";
        else if(tables.IsSupersetOf(["hub_orders","hub_sync","market_history"]))kind="公开行情库";
        else throw new InvalidDataException("未识别的 EVE 数据库结构。");
        long ReadSize(string pragma)
        {
            cmd.CommandText=pragma;
            return (long)cmd.ExecuteScalar()!;
        }
        long page=ReadSize("PRAGMA page_size");
        return new(kind,Count("types","type_id"),Count("hub_orders","order_id"),Count("characters","character_id"),
            page*ReadSize("PRAGMA page_count"),page*ReadSize("PRAGMA freelist_count"));
    }

    internal static string SaveStatic(string source,Action<string> report)
    {
        var folder=Directory.CreateDirectory(source+".backups");
        if(folder.Attributes.HasFlag(FileAttributes.ReparsePoint))
            throw new IOException("自动备份目录不能是链接。");
        string name=$"auto-{DateTime.UtcNow:yyyyMMddHHmmssfffffff}-{Guid.NewGuid():N}.db";
        string saved=Path.Combine(folder.FullName,name);
        try
        {
            Copy(source,saved,"独立 SDE 库");
        }
        catch(Exception ex)
        {
            throw new IOException("旧 SDE 无法备份或回读，已停止替换。请检查磁盘空间及旧库，必要时先移走旧库。",ex);
        }
        try
        {
            var older=folder.GetFiles("auto-*.db")
                .Where(f=>string.CompareOrdinal(f.Name,name)<0 &&
                    System.Text.RegularExpressions.Regex.IsMatch(f.Name,@"^auto-[0-9]{21}-[a-f0-9]{32}\.db$"))
                .OrderByDescending(f=>f.Name,StringComparer.Ordinal).Skip(6);
            foreach(var old in older)old.Delete();
        }
        catch(Exception ex) when(ex is IOException or UnauthorizedAccessException)
        {
            report("已备份，部分旧自动副本未能清理："+ex.Message);
        }
        return saved;
    }

    internal static DatabaseInfo Copy(string source,string? destination,string expectedKind)
    {
        if(destination!=null && (File.Exists(destination) || new[]{"-wal","-shm","-journal"}.Any(s=>File.Exists(destination+s))))
            throw new IOException("目标或其日志已存在，请使用新文件名。");
        string temp=Path.Combine(Path.GetDirectoryName(Path.GetFullPath(destination??source))!,Path.GetRandomFileName());
        using(File.Open(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){}
        try
        {
            using(var src=Data.Open(source))
            using(var dst=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=temp,Pooling=false,DefaultTimeout=5}.ToString()))
            {
                dst.Open();
                src.BackupDatabase(dst);
                using var cmd=dst.CreateCommand();
                cmd.CommandText="PRAGMA journal_mode=DELETE";
                if(!string.Equals(cmd.ExecuteScalar() as string,"delete",StringComparison.OrdinalIgnoreCase))
                    throw new IOException("无法生成独立数据库文件。");
            }
            var info=Inspect(temp);
            if(info.Kind!=expectedKind)throw new InvalidDataException("来源库类型已改变，请重新检查。");
            if(info.Kind=="独立 SDE 库" && Sync.ReadStatic(temp).Length==0)
                throw new InvalidDataException("物品目录为空。");
            if(destination!=null)File.Move(temp,destination);
            return info;
        }
        finally{File.Delete(temp);}
    }
}

public partial class Shell
{
    void BackupWindow(object sender,RoutedEventArgs e)
    {
        var panel=new StackPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Title="数据库备份与恢复",Content=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},
            Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(700,SystemParameters.WorkArea.Width),Height=Math.Min(480,SystemParameters.WorkArea.Height)};
        TextBlock Label(string text)
        {
            var label=new TextBlock{Text=text,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,8,0,8)};
            panel.Children.Add(label);
            return label;
        }
        Label("选择一个 SQLite 库进行完整性检查。备份和恢复均生成新文件，保留原库。容量按数据库快照统计，不含额外日志文件。空闲页可由 SQLite 复用，不等于磁盘剩余空间。");
        Label("旧版库副本可能包含私人财务、角色和登录信息。请保存在私人目录，切勿上传。此操作不包含外部密钥、配置、图标及 JSON 缓存。");
        var buttons=new WrapPanel();
        panel.Children.Add(buttons);
        Button ActionButton(string text)
        {
            var button=new Button{Content=text,Padding=new Thickness(10,7,10,7),Margin=new Thickness(0,4,6,4)};
            buttons.Children.Add(button);
            return button;
        }
        var select=ActionButton("检查数据库或备份");
        var automatic=ActionButton("查看 SDE 自动备份");
        var drill=ActionButton("恢复演练");
        var save=ActionButton("在线备份");
        var restore=ActionButton("恢复到新文件");
        drill.IsEnabled=save.IsEnabled=restore.IsEnabled=false;
        var status=Label("可选择原版 industry.db 或 data/csharp 下的 sde.db、stations.db。");
        string? source=null;
        DatabaseInfo? info=null;
        bool busy=false;
        win.Closing+=(_,args)=>args.Cancel=busy;
        async Task Perform(Func<Task> work)
        {
            busy=true;
            buttons.IsEnabled=false;
            try{await work();}
            catch(Exception ex){status.Text="操作失败，原库未覆盖。"+ex.Message;}
            finally{busy=false;buttons.IsEnabled=true;}
        }
        async Task SelectFile(bool backups)
        {
            var open=new OpenFileDialog{Filter="SQLite|*.db;*.sqlite;*.sqlite3"};
            if(backups)
            {
                open.InitialDirectory=Sync.StaticFile+".backups";
                if(!Directory.Exists(open.InitialDirectory)){status.Text="尚无 SDE 自动备份目录。";return;}
            }
            if(open.ShowDialog(win)!=true)return;
            source=open.FileName;
            info=null;
            drill.IsEnabled=save.IsEnabled=restore.IsEnabled=false;
            await Perform(async ()=>{
                status.Text="正在核对数据库结构和完整性…";
                info=await Task.Run(()=>Backup.Inspect(source));
                status.Text=$"{source}\n检查通过 · {info}";
                drill.IsEnabled=save.IsEnabled=restore.IsEnabled=true;
            });
        }
        select.Click+=async (_,_)=>await SelectFile(false);
        automatic.Click+=async (_,_)=>await SelectFile(true);
        drill.Click+=async (_,_)=>{
            if(source==null||info==null)return;
            await Perform(async ()=>{
                status.Text="正在同目录生成临时副本并验证，完成后删除临时副本…";
                var result=await Task.Run(()=>Backup.Copy(source,null,info.Kind));
                status.Text=$"{source}\n恢复演练通过 · {result}\n临时副本已删除，当前数据库未切换。";
            });
        };
        async Task Export(bool recovering)
        {
            if(source==null||info==null)return;
            var dialog=new SaveFileDialog{Filter="SQLite|*.db",DefaultExt=".db",
                FileName=$"{Path.GetFileNameWithoutExtension(source)}-{(recovering?"restored":"backup")}-{DateTime.Now:yyyyMMdd-HHmmss}.db"};
            if(dialog.ShowDialog(win)!=true)return;
            string destination=dialog.FileName;
            await Perform(async ()=>{
                status.Text="正在复制并验证，请保持窗口打开…";
                var result=await Task.Run(()=>Backup.Copy(source,destination,info.Kind));
                status.Text=$"副本校验通过 · {result}\n{destination}\n"+
                    (recovering?"已恢复到新文件，未切换当前数据库。旧版业务库可通过主窗口打开。":"请妥善保管副本。");
            });
        }
        save.Click+=async (_,_)=>await Export(false);
        restore.Click+=async (_,_)=>await Export(true);
        win.ShowDialog();
    }
}
