
using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record SavedRoute(string Origin,string Destination,string Avoid,bool High,decimal Fee)
{
    public override string ToString()=>$"{Origin} → {Destination} · {(High?"高安优先":"最少跳数")} · {Fee} ISK/跳"+
        (Avoid.Length==0?"":" · 避让 "+Avoid);

    internal static List<SavedRoute> Read(string path)
    {
        if(!File.Exists(path))return [];
        var rows=JsonSerializer.Deserialize<List<SavedRoute>>(File.ReadAllBytes(path));
        if(rows==null || rows.Any(r=>r==null || string.IsNullOrWhiteSpace(r.Origin) ||
            string.IsNullOrWhiteSpace(r.Destination) || r.Avoid==null || r.Fee<0))
            throw new InvalidDataException("常用路线格式错误，已保留原文件。");
        return rows;
    }

    internal List<SavedRoute> Update(string path,bool remove)
    {
        var rows=Read(path);
        rows.RemoveAll(r=>r==this);
        if(!remove)rows.Insert(0,this);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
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

internal record Corporation(long Id,string Name,long Members,long Buildings,long Jobs,long Blueprints,long Assets)
{
    public override string ToString()=>$"{Name} #{Id}";
}
internal record Building(long Corp,long Id,string Name,string SystemName,int SystemId,string State,DateTimeOffset? Expires,string Updated)
{
    public string Expiry=>Expires?.ToLocalTime().ToString("yyyy-MM-dd HH:mm")??"未知";
    public string Fuel=>Warning(Expires,DateTimeOffset.UtcNow);
    internal static string Warning(DateTimeOffset? expiry,DateTimeOffset now)=>(expiry-now)?.TotalDays switch
    {
        null=>"未知",<=0=>"已到期",<=1=>"24 小时内",<=3=>"3 天内",<=7=>"7 天内",_=>"超过 7 天"
    };
}
internal record Hop(int Step,int Id,string Name,double? Security)
{
    internal static bool High(double? value)=>value is >=0.45 and <=1;
    public string Zone=>High(Security)?"高安":Security switch
    {
        >0 and <0.45=>"低安", >=-1 and <=0=>"零安", _=>"未知"
    };
}

internal class Operations
{
    internal List<Corporation> Corps=[];
    internal List<Building> Sites=[];
    readonly Dictionary<int,(string Name,string English,double? Security)> systems=[];
    readonly Dictionary<int,List<int>> gates=[];

    internal static Operations Read(string file,bool routesOnly=false)
    {
        Operations data=new();
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText="""
            WITH owners AS (SELECT corporation_id id FROM characters UNION SELECT corporation_id FROM corp_structures)
            SELECT id,coalesce((SELECT max(nullif(corporation_name,'')) FROM characters WHERE corporation_id=id),'未命名军团'),
              (SELECT count(*) FROM characters WHERE corporation_id=id),
              (SELECT count(*) FROM corp_structures WHERE corporation_id=id),
              (SELECT count(*) FROM industry_jobs WHERE scope='corp:'||id AND status IN ('active','paused','ready')),
              (SELECT count(*) FROM blueprints WHERE scope='corp:'||id),
              (SELECT count(*) FROM assets WHERE scope='corp:'||id)
            FROM owners WHERE id>0 ORDER BY id
            """;
        if(!routesOnly) using(var r=cmd.ExecuteReader())
            while(r.Read())data.Corps.Add(new(r.GetInt64(0),r.GetString(1),r.GetInt64(2),r.GetInt64(3),r.GetInt64(4),r.GetInt64(5),r.GetInt64(6)));
        cmd.CommandText="SELECT system_id,coalesce(name,name_en,cast(system_id AS TEXT)),coalesce(name_en,''),security_status FROM solar_systems";
        using(var r=cmd.ExecuteReader())
            while(r.Read())data.systems[r.GetInt32(0)]=(r.GetString(1),r.GetString(2),r.IsDBNull(3)?null:r.GetDouble(3));
        cmd.CommandText="""
            SELECT corporation_id,structure_id,coalesce(name,cast(structure_id AS TEXT)),coalesce(solar_system_id,0),
            coalesce(state,'未知'),coalesce(fuel_expires,''),coalesce(fetched_at,0) FROM corp_structures WHERE corporation_id>0
            """;
        if(!routesOnly) using(var r=cmd.ExecuteReader())
            while(r.Read())
            {
                int sys=r.GetInt32(3);
                DateTimeOffset? expiry=DateTimeOffset.TryParse(r.GetString(5),CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal,out var t)?t:null;
                string updated=r.GetInt64(6)>0?DateTimeOffset.FromUnixTimeSeconds(r.GetInt64(6)).LocalDateTime.ToString("yyyy-MM-dd HH:mm"):"未知";
                data.Sites.Add(new(r.GetInt64(0),r.GetInt64(1),r.GetString(2),
                    data.systems.TryGetValue(sys,out var info)?info.Name:$"未知 #{sys}",sys,r.GetString(4),expiry,updated));
            }
        cmd.CommandText="SELECT origin,dest FROM gates ORDER BY origin,dest";
        using(var r=cmd.ExecuteReader())
            while(r.Read())
            {
                int from=r.GetInt32(0);
                if(!data.gates.TryGetValue(from,out var links))data.gates[from]=links=[];
                links.Add(r.GetInt32(1));
            }
        return data;
    }

    int Find(string raw)
    {
        string value=raw.Trim();
        if(int.TryParse(value,out int id)&&systems.ContainsKey(id))return id;
        if(value=="艾玛")value="Amarr";
        var matches=systems.Where(s=>value.Length>0&&(s.Value.Name.Equals(value,StringComparison.OrdinalIgnoreCase)||
            s.Value.English.Equals(value,StringComparison.OrdinalIgnoreCase))).Take(2).ToList();
        if(matches.Count!=1)throw new ArgumentException("星系名称缺失或不唯一，请输入完整中英文名或星系 ID。");
        return matches[0].Key;
    }

    internal HashSet<int> Avoided(string text)
    {
        HashSet<int> ids=[];
        foreach(var value in text.Split(new[]{',','，','、',';','；','\r','\n'},StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries))
        {
            try{ids.Add(Find(value));}
            catch(ArgumentException){throw new ArgumentException($"无法识别避让星系「{value}」，请核对全名或使用星系 ID。");}
        }
        return ids;
    }

    internal List<Hop> Route(string origin,string destination,bool preferHigh=false,HashSet<int>? avoid=null)
    {
        int a=Find(origin),b=Find(destination);
        if(avoid!=null && (avoid.Contains(a)||avoid.Contains(b)))
            throw new ArgumentException("避让列表包含起点或终点，请先移除。");
        Dictionary<int,int> previous=new(){{a,a}};
        Dictionary<int,(int Risk,int Jumps)> best=new(){{a,(0,0)}};
        PriorityQueue<int,(int Risk,int Jumps,int Sequence)> queue=new();
        int sequence=0;
        queue.Enqueue(a,(0,0,sequence++));
        while(queue.TryDequeue(out int current,out var rank))
        {
            if(best[current]!=(rank.Risk,rank.Jumps))continue;
            if(current==b)
            {
                Stack<int> path=new();
                while(current!=a){path.Push(current);current=previous[current];}
                path.Push(a);
                return path.Select((id,i)=>new Hop(i,id,systems[id].Name,systems[id].Security)).ToList();
            }
            if(gates.TryGetValue(current,out var links))
                foreach(var id in links)
                {
                    if(avoid?.Contains(id)==true || !systems.TryGetValue(id,out var system))continue;
                    int risk=rank.Risk+(preferHigh&&!Hop.High(system.Security)?1:0);
                    var next=(risk,rank.Jumps+1);
                    if(best.TryGetValue(id,out var known)&&known.CompareTo(next)<=0)continue;
                    best[id]=next;
                    previous[id]=current;
                    queue.Enqueue(id,(risk,rank.Jumps+1,sequence++));
                }
        }
        return [];
    }
}

public partial class Shell
{
    async void ShowOperations(object sender,RoutedEventArgs e)
    {
        var file=legacyFile??(System.IO.File.Exists(Sync.StaticFile)?Sync.StaticFile:ChooseLegacy());
        if(file==null)return;
        OperationsButton.IsEnabled=false;
        try
        {
            var data=await Task.Run(()=>Operations.Read(file,file==Sync.StaticFile));
            if(file!=Sync.StaticFile)RememberLegacy(file);
            if(IsVisible)OperationsWindow(data).ShowDialog();
        }
        catch(Exception ex){MessageBox.Show(this,"无法读取旧版数据库。\n"+ex.Message,"军团与物流");}
        finally{OperationsButton.IsEnabled=true;}
    }

    internal Window OperationsWindow(Operations data,string? routeFile=null)
    {
        var panel=new DockPanel{Margin=new Thickness(16)};
        var win=new Window{Owner=this,Title="军团与物流 · 本地快照",Content=panel,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1150,SystemParameters.WorkArea.Width),Height=Math.Min(680,SystemParameters.WorkArea.Height)};
        var bar=new WrapPanel();
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        var tab=new ComboBox{ItemsSource=new[]{"军团概览","建筑与燃料","星门路线"},SelectedIndex=0,Width=140,Height=34};
        bar.Children.Add(tab);
        var corp=new ComboBox{ItemsSource=data.Corps,SelectedIndex=0,Width=260,Height=34,Margin=new Thickness(8,0,0,0)};
        bar.Children.Add(corp);
        var route=new WrapPanel();
        bar.Children.Add(route);
        TextBox Field(string label,string value)
        {
            route.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(8,0,4,0)});
            var box=new TextBox{Text=value,Width=125,Padding=new Thickness(6)};
            route.Children.Add(box);
            return box;
        }
        var from=Field("起点","吉他");
        var to=Field("终点","艾玛");
        var cost=Field("每跳 ISK","0");
        var avoid=Field("避让（逗号分隔）","");
        avoid.Width=185;
        avoid.ToolTip="输入星系全名或 ID，支持中英文逗号、顿号和分号。";
        var skip=new Button{Content="避让选中",IsEnabled=false,Padding=new Thickness(6)};
        var reset=new Button{Content="清空避让",Padding=new Thickness(6)};
        route.Children.Add(skip);
        route.Children.Add(reset);
        var strategy=new ComboBox{ItemsSource=new[]{"最少跳数","高安优先"},SelectedIndex=0,Width=118,Height=34,
            ToolTip="优先减少非高安及未知星系，再比较跳数。高安按安全等级原值 0.45 至 1 估算。"};
        route.Children.Add(strategy);
        var run=new Button{Content="计算路线",Padding=new Thickness(8),Margin=new Thickness(8,0,0,0)};
        route.Children.Add(run);
        var supply=new Button{Content="前往选中建筑",Padding=new Thickness(8)};
        bar.Children.Add(supply);
        routeFile??=Path.Combine(Sync.Root,"routes.json");
        var favorites=new WrapPanel{Margin=new Thickness(0,5,0,0)};
        bar.Children.Add(favorites);
        var saved=new ComboBox{Width=265,Height=34,ToolTip="已保存的常用路线"};
        var save=new Button{Content="保存当前路线",Padding=new Thickness(6)};
        var load=new Button{Content="载入",Padding=new Thickness(6)};
        var remove=new Button{Content="删除",Padding=new Thickness(6)};
        favorites.Children.Add(saved);
        favorites.Children.Add(save);
        favorites.Children.Add(load);
        favorites.Children.Add(remove);
        var note=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,12,0,12)};
        DockPanel.SetDock(note,Dock.Top);
        panel.Children.Add(note);
        var grid=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,HeadersVisibility=DataGridHeadersVisibility.Column,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,
            RowHeight=Table.RowHeight,GridLinesVisibility=DataGridGridLinesVisibility.None,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        panel.Children.Add(grid);
        void Col(string name,string key,int width=125,string? sort=null)=>grid.Columns.Add(new DataGridTextColumn{
            Header=name,Binding=new Binding(key){TargetNullValue="未知"},Width=width,SortMemberPath=sort??key});
        void Display()
        {
            int page=tab.SelectedIndex;
            grid.ItemsSource=null;
            grid.Columns.Clear();
            favorites.Visibility=route.Visibility=page==2?Visibility.Visible:Visibility.Collapsed;
            corp.Visibility=supply.Visibility=page==1?Visibility.Visible:Visibility.Collapsed;
            if(page==0)
            {
                Col("军团","Name",210);Col("军团 ID","Id");Col("本地角色","Members");Col("建筑","Buildings");
                Col("未交付任务","Jobs");Col("蓝图实例","Blueprints");Col("资产记录","Assets");
                grid.ItemsSource=data.Corps;
                note.Text=data.Corps.Count==0?"无军团数据，可通过主窗口打开旧版数据库。":"本地缓存按军团 ID 去重。零记录可能表示未同步或缺少权限。";
            }
            else if(page==1)
            {
                Col("建筑","Name",210);Col("星系","SystemName");Col("燃料","Fuel",120,"Expires");
                Col("预计到期","Expiry",175,"Expires");Col("状态","State");Col("缓存时间","Updated",175);Col("建筑 ID","Id",160);
                var rows=data.Sites.Where(x=>x.Corp==(corp.SelectedItem as Corporation)?.Id).OrderBy(x=>x.Expires??DateTimeOffset.MaxValue).ToList();
                grid.ItemsSource=rows;
                note.Text=$"已到期或 7 天内到期 {rows.Count(x=>x.Expires<=DateTimeOffset.UtcNow.AddDays(7))} 座 · 日期未知 {rows.Count(x=>x.Expires==null)} 座。补给前请核对缓存时间。";
            }
            else
            {
                Col("跳数","Step");Col("星系","Name",220);Col("星系 ID","Id");Col("区域","Zone",88);Col("安全等级原值","Security",195);
                note.Text="输入星系中英文全名或 ID。高安优先按原值 0.45 至 1 估算，未知星系按非高安处理。";
            }
        }
        run.Click+=(_,_)=>{
            Display();
            try
            {
                if(!decimal.TryParse(cost.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out decimal fee))
                    throw new ArgumentException("请输入非负每跳费用");
                var excluded=data.Avoided(avoid.Text);
                var shortest=data.Route(from.Text,to.Text,false,excluded);
                bool preferHigh=strategy.SelectedIndex==1;
                var hops=preferHigh?data.Route(from.Text,to.Text,true,excluded):shortest;
                string comparison=preferHigh?$" · 较最短多 {hops.Count-shortest.Count} 跳":"";
                int Count(string zone)=>hops.Count(h=>h.Zone==zone);
                int jumps=hops.Count-1;
                if(excluded.Count>0)comparison+=$" · 避让 {excluded.Count} 个星系";
                note.Text=hops.Count==0?(excluded.Count>0?"避让后无可用星门路径，请调整避让列表。":"未找到可用星门路径，请检查 SDE 数据。"):
                    $"{jumps} 跳{comparison} · 单程 {fee*jumps:N2} ISK · 含起终点：低安 {Count("低安")}，零安 {Count("零安")}，未知 {Count("未知")}。仅静态安等，不保证安全。";
                grid.ItemsSource=hops;
            }
            catch(Exception ex){note.Text=ex.Message;}
        };
        void Bind(List<SavedRoute> rows)
        {
            saved.ItemsSource=rows;
            saved.SelectedIndex=rows.Count>0?0:-1;
            load.IsEnabled=remove.IsEnabled=rows.Count>0;
        }
        saved.SelectionChanged+=(_,_)=>saved.ToolTip=saved.SelectedItem?.ToString()??"已保存的常用路线";
        save.Click+=(_,_)=>{
            run.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            if(grid.Items.Count==0)return;
            try
            {
                var preset=new SavedRoute(from.Text.Trim(),to.Text.Trim(),string.Join(", ",data.Avoided(avoid.Text).Order()),
                    strategy.SelectedIndex==1,decimal.Parse(cost.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture));
                Bind(preset.Update(routeFile,false));
                note.Text="已保存 · "+note.Text;
            }
            catch(Exception ex){note.Text="保存失败 · "+ex.Message;}
        };
        load.Click+=(_,_)=>{
            if(saved.SelectedItem is not SavedRoute preset)return;
            from.Text=preset.Origin;
            to.Text=preset.Destination;
            avoid.Text=preset.Avoid;
            cost.Text=preset.Fee.ToString(CultureInfo.InvariantCulture);
            strategy.SelectedIndex=preset.High?1:0;
            run.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        };
        remove.Click+=(_,_)=>{
            if(saved.SelectedItem is not SavedRoute preset ||
                MessageBox.Show(win,"删除常用路线 "+preset+"？","常用路线",MessageBoxButton.YesNo,MessageBoxImage.Question)!=MessageBoxResult.Yes)return;
            try{Bind(preset.Update(routeFile,true));note.Text="已删除常用路线，当前输入保留。";}
            catch(Exception ex){note.Text="删除失败 · "+ex.Message;}
        };
        supply.Click+=(_,_)=>{
            if(grid.SelectedItem is not Building b || b.SystemId<=0){note.Text="请先选择有星系记录的建筑。";return;}
            tab.SelectedIndex=2;
            to.Text=b.SystemId.ToString();
            run.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        };
        grid.SelectionChanged+=(_,_)=>skip.IsEnabled=grid.SelectedItems.OfType<Hop>().Any(h=>h.Step>0 && h.Step<grid.Items.Count-1);
        skip.Click+=(_,_)=>{
            var ids=grid.SelectedItems.OfType<Hop>().Where(h=>h.Step>0 && h.Step<grid.Items.Count-1).Select(h=>h.Id).ToArray();
            if(ids.Length==0)return;
            avoid.Text=(string.IsNullOrWhiteSpace(avoid.Text)?"":avoid.Text+", ")+string.Join(", ",ids);
            run.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        };
        reset.Click+=(_,_)=>{
            avoid.Clear();
            run.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        };
        foreach(var box in new[]{from,to,cost,avoid})box.TextChanged+=(_,_)=>{grid.ItemsSource=null;note.Text="参数已变更，请重新计算。";};
        strategy.SelectionChanged+=(_,_)=>Display();
        tab.SelectionChanged+=(_,_)=>Display();
        corp.SelectionChanged+=(_,_)=>Display();
        if(data.Corps.Count==0)tab.SelectedIndex=2;
        Display();
        try{Bind(SavedRoute.Read(routeFile));}
        catch(Exception ex){Bind([]);save.IsEnabled=false;save.ToolTip="常用路线读取失败，已禁止覆盖 · "+ex.Message;note.Text=save.ToolTip.ToString();}
        return win;
    }
}
