using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace Dealer;

internal static class ManualLibrary
{
    internal static List<LibraryEntry> Read(string path)
    {
        if(!File.Exists(path))return [];
        var rows=JsonSerializer.Deserialize<List<LibraryEntry>>(File.ReadAllBytes(path))
            ??throw new InvalidDataException("本地蓝图库格式错误");
        HashSet<int> ids=[];
        foreach(var row in rows)
        {
            if(row==null || row.Id<=0 || !ids.Add(row.Id) || row.Source!="本地" ||
                string.IsNullOrWhiteSpace(row.Name) || row.Note==null)throw new InvalidDataException("本地蓝图库记录异常");
            row.Check(0);
        }
        return rows;
    }

    internal static List<LibraryEntry> Change(string path,string file,LibraryEntry? original,LibraryEntry? next)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        using var gate=new FileStream(path+".lock",FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None,1,FileOptions.DeleteOnClose);
        var rows=Read(path);
        if(original!=null && !rows.Remove(original))throw new InvalidOperationException("档案已变更，请重新打开工业材料。");
        if(next!=null)
        {
            next.Check(0);
            if(next.Id<=0 || next.Source!="本地" || next.Note==null || original!=null && next.Id!=original.Id)
                throw new ArgumentException("请检查蓝图类型与档案来源。");
            if(rows.Any(x=>x.Id==next.Id))throw new InvalidOperationException("已有同类型本地档案，请选中该档案进行编辑。");
            using var db=Data.Open(file);
            using var cmd=db.CreateCommand();
            cmd.CommandText="""
                SELECT coalesce(nullif(name,''),nullif(name_en,''),cast(type_id AS TEXT)) FROM types
                WHERE type_id=$id AND EXISTS(SELECT 1 FROM activity_materials
                    WHERE blueprint_type_id=$id AND activity IN ('manufacturing','reaction'))
                """;
            cmd.Parameters.AddWithValue("$id",next.Id);
            if(cmd.ExecuteScalar() is not string name)throw new ArgumentException("当前配方库未找到该制造或反应蓝图。");
            rows.Insert(0,next with {Name=name});
        }
        string temp=path+"."+Path.GetRandomFileName();
        try
        {
            File.WriteAllBytes(temp,JsonSerializer.SerializeToUtf8Bytes(rows));
            File.Move(temp,path,true);
        }
        finally{File.Delete(temp);}
        return rows;
    }
}

public partial class Shell
{
    internal Window LibraryEditor(Window owner,string path,string file,LibraryEntry seed,Action<List<LibraryEntry>,int?> refresh)
    {
        bool editing=seed.Source=="本地";
        var body=new StackPanel{Margin=new Thickness(14)};
        var win=new Window{Owner=owner,Title=editing?"编辑本地蓝图档案":"新增本地蓝图档案",
            Content=new ScrollViewer{Content=body,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},
            Width=Math.Min(440,SystemParameters.WorkArea.Width),Height=Math.Min(455,SystemParameters.WorkArea.Height),
            WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14};
        TextBox Field(string label,string text)
        {
            body.Children.Add(new TextBlock{Text=label});
            var box=new TextBox{Text=text,Padding=new Thickness(5),Margin=new Thickness(0,2,0,6)};
            body.Children.Add(box);
            return box;
        }
        var id=Field("蓝图类型 ID",seed.Id>0?seed.Id.ToString():"");
        id.IsReadOnly=editing;
        var me=Field("材料效率 ME（0–10）",seed.Me.ToString());
        var te=Field("时间效率 TE（0–20）",seed.Te.ToString());
        var runs=Field("剩余流程（-1 不限，0 已耗尽）",seed.Runs.ToString());
        var note=Field("备注",seed.Note);
        var buttons=new WrapPanel();
        body.Children.Add(buttons);
        var save=new Button{Content="保存本地档案",Padding=new Thickness(7)};
        var delete=new Button{Content="删除本地档案",Padding=new Thickness(7),Margin=new Thickness(8,0,0,0)};
        buttons.Children.Add(save);
        if(editing)buttons.Children.Add(delete);
        var status=new TextBlock{Text="仅用于模拟，不改变实物蓝图。",TextWrapping=TextWrapping.Wrap};
        body.Children.Add(status);
        bool busy=false;
        win.Closing+=(_,e)=>e.Cancel=busy;
        async Task Apply(bool remove)
        {
            if(busy)return;
            LibraryEntry? next=null;
            if(remove)
            {
                if(MessageBox.Show(win,$"删除 {seed.Name} #{seed.Id} 的本地档案？","确认删除",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
            }
            else
            {
                if(!int.TryParse(id.Text,out int type)||!int.TryParse(me.Text,out int m)||!int.TryParse(te.Text,out int t)||!int.TryParse(runs.Text,out int n))
                {status.Text="类型、效率和流程须填写整数。";return;}
                next=new(type,"",m,t,n,"本地",note.Text.Trim());
            }
            body.IsEnabled=false;
            busy=true;
            try
            {
                var rows=await Task.Run(()=>ManualLibrary.Change(path,file,editing?seed:null,next));
                refresh(rows,next?.Id);
                busy=false;
                win.Close();
            }
            catch(Exception ex){status.Text=ex.Message;}
            finally{busy=false;body.IsEnabled=true;}
        }
        save.Click+=async (_,_)=>await Apply(false);
        delete.Click+=async (_,_)=>await Apply(true);
        return win;
    }
}
