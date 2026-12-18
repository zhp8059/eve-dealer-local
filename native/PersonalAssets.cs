using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Data.Sqlite;
using Microsoft.Win32;

namespace Dealer;

internal record AssetRow(long item_id,int type_id,long quantity,long location_id,string location_flag);
internal record PersonalAssets(long character_id,string name,long fetched_at,AssetRow[] assets)
{
    internal static PersonalAssets Parse(Stream stream)
    {
        var data=JsonSerializer.Deserialize<PersonalAssets>(stream);
        if(data==null || data.character_id<=0 || string.IsNullOrWhiteSpace(data.name) ||
           data.fetched_at<=0 || data.fetched_at>DateTimeOffset.UtcNow.ToUnixTimeSeconds() || data.assets==null)
            throw new InvalidDataException("角色、采集时间或资产列表无效。");
        HashSet<long> seen=[];
        foreach(var row in data.assets)
            if(row==null || row.item_id<=0 || row.type_id<=0 || row.quantity<=0 || row.location_id<=0 ||
               string.IsNullOrWhiteSpace(row.location_flag) || !seen.Add(row.item_id))
                throw new InvalidDataException("资产字段无效或实例 ID 重复。");
        return data;
    }

    internal static List<PersonalAssets> Read(string file)
    {
        if(!File.Exists(file))return [];
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="SELECT pilot,payload FROM personal_assets ORDER BY stamp DESC,pilot";
        using var r=cmd.ExecuteReader();
        List<PersonalAssets> result=[];
        while(r.Read())
        {
            using var stream=r.GetStream(1);
            var data=Parse(stream);
            if(data.character_id!=r.GetInt64(0))throw new InvalidDataException("角色归属不一致。");
            result.Add(data);
        }
        return result;
    }

    internal void Save(string file)
    {
        using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString());
        db.Open();
        using var cmd=db.CreateCommand();
        cmd.CommandText="CREATE TABLE IF NOT EXISTS personal_assets(pilot INTEGER PRIMARY KEY,stamp INTEGER NOT NULL,payload BLOB NOT NULL)";
        cmd.ExecuteNonQuery();
        cmd.CommandText="""
            INSERT INTO personal_assets VALUES($pilot,$stamp,$payload)
            ON CONFLICT(pilot) DO UPDATE SET stamp=excluded.stamp,payload=excluded.payload
            WHERE excluded.stamp>personal_assets.stamp
            """;
        cmd.Parameters.AddWithValue("$pilot",character_id);
        cmd.Parameters.AddWithValue("$stamp",fetched_at);
        cmd.Parameters.AddWithValue("$payload",JsonSerializer.SerializeToUtf8Bytes(this));
        if(cmd.ExecuteNonQuery()!=1)throw new InvalidDataException("已有同一时间或更新的快照，已保留原记录。");
    }

    internal List<Holding> Rows(Item[] catalog)
    {
        var names=catalog.ToDictionary(x=>x.Id,x=>x.Name);
        string Label(int id)=>names.GetValueOrDefault(id,$"类型 #{id}");
        var index=assets.ToDictionary(x=>x.item_id);
        List<Holding> rows=[];
        foreach(var row in assets)
        {
            var site=row.location_id;
            Stack<string> path=new();
            path.Push(row.location_flag);
            HashSet<long> seen=[];
            while(index.TryGetValue(site,out var parent))
            {
                if(!seen.Add(site) || seen.Count>64)throw new InvalidDataException("资产容器循环或层级过深。");
                path.Push($"{Label(parent.type_id)} #{site} · {parent.location_flag}");
                site=parent.location_id;
            }
            path.Push($"地点 #{site}");
            rows.Add(new("char:"+character_id,row.item_id,row.type_id,Label(row.type_id),name,"资产",row.quantity,
                null,null,null,string.Join(" / ",path),"—",fetched_at){Site=site});
        }
        return rows;
    }

    public override string ToString()=>$"{name} · {character_id} · {assets.Length:N0} 条 · {DateTimeOffset.FromUnixTimeSeconds(fetched_at).LocalDateTime:g}";
}

public partial class Shell
{
    async void PersonalInventory(object sender,RoutedEventArgs e)
    {
        string file=Path.Combine(Sync.Root,"personal.db");
        var panel=new StackPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Title="独立个人资产 · 本地快照",Content=panel,Width=570,Height=320,
            Background=Background,Foreground=Foreground,WindowStartupLocation=WindowStartupLocation.CenterOwner};
        var list=new ComboBox();
        var open=new Button{Content="查看选中角色",IsEnabled=false};
        var import=new Button{Content="导入完整资产快照 JSON"};
        var note=new TextBlock{Text="本地保存每个角色的最新快照。仅导入可信的完整文件，格式见使用说明。",TextWrapping=TextWrapping.Wrap};
        foreach(var control in new UIElement[]{list,open,import,note})panel.Children.Add(control);
        list.SelectionChanged+=(_,_)=>open.IsEnabled=list.SelectedItem!=null;
        void Display(PersonalAssets data,List<Holding> rows)
        {
            var view=HoldingsWindow(rows,personal:new Character(data.character_id,data.name,"",rows.Count,0,null));
            view.Owner=win;
            view.ShowDialog();
        }
        open.Click+=async (_,_)=>{
            if(list.SelectedItem is not PersonalAssets data)return;
            panel.IsEnabled=false;
            try
            {
                var rows=await Task.Run(()=>data.Rows(items));
                if(win.IsVisible)Display(data,rows);
            }
            catch(Exception){note.Text="无法读取该角色的资产快照。";}
            finally{panel.IsEnabled=true;}
        };
        import.Click+=async (_,_)=>{
            var dialog=new OpenFileDialog{Filter="资产快照|*.json"};
            if(dialog.ShowDialog(win)!=true)return;
            panel.IsEnabled=false;
            try
            {
                var data=await Task.Run(()=>{
                    using var input=File.OpenRead(dialog.FileName);
                    var snapshot=PersonalAssets.Parse(input);
                    snapshot.Rows(items);
                    return snapshot;
                });
                if(!win.IsVisible || MessageBox.Show(win,$"将保存 {data}，替换此角色较早的完整快照。继续吗？","确认角色与数量",MessageBoxButton.YesNo)!=MessageBoxResult.Yes)return;
                var all=await Task.Run(()=>{
                    Directory.CreateDirectory(Sync.Root);
                    data.Save(file);
                    return PersonalAssets.Read(file);
                });
                list.ItemsSource=all;
                list.SelectedItem=all.Single(x=>x.character_id==data.character_id);
                note.Text="快照已保存，可查看当前角色。";
            }
            catch(InvalidDataException ex){note.Text=ex.Message;}
            catch(Exception){note.Text="导入或回读失败，请检查文件格式和本地存储。";}
            finally{panel.IsEnabled=true;}
        };
        try
        {
            list.ItemsSource=await Task.Run(()=>PersonalAssets.Read(file));
            list.SelectedIndex=0;
            if(IsVisible)win.ShowDialog();
        }
        catch(Exception){MessageBox.Show(this,"独立资产库读取失败，未修改原库。");}
    }
}
