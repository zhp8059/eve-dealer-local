using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;



namespace Dealer;

internal record SkillDifference(int Id,string Name,string English,int? Left,int? Right)
{
    public int? Gap=>Right-Left;

    internal static List<SkillDifference> Compare(Dictionary<int,int> left,Dictionary<int,int> right,IEnumerable<Item> items)
    {
        var ids=left.Keys.Union(right.Keys).ToHashSet();
        var names=items.Where(x=>ids.Contains(x.Id)).ToDictionary(x=>x.Id);
        return ids.Order().Select(id=>{
            names.TryGetValue(id,out var item);
            return new SkillDifference(id,item?.Name??$"技能 #{id}",item?.English??"",
                left.TryGetValue(id,out int a)?a:null,right.TryGetValue(id,out int b)?b:null);
        }).ToList();
    }
}

internal record Character(long Id,string Name,string Corporation,long Assets,long Blueprints,string? Scopes)
{
    internal static readonly (string Label,string Scope)[] Permissions=[
        ("个人资产",PersonalAssets.Scope),
        ("个人蓝图",PersonalBlueprints.Scope),
        ("个人工业",PersonalJobs.Scope),
        ("个人技能","esi-skills.read_skills.v1"),
        ("个人订单","esi-markets.read_character_orders.v1"),
        ("个人钱包","esi-wallet.read_character_wallet.v1"),
        ("军团资产","esi-assets.read_corporation_assets.v1"),
        ("军团蓝图","esi-corporations.read_blueprints.v1"),
        ("军团工业","esi-industry.read_corporation_jobs.v1"),
        ("军团建筑","esi-corporations.read_structures.v1"),
        ("军团月矿","esi-industry.read_corporation_mining.v1"),
        ("军团钱包","esi-wallet.read_corporation_wallets.v1")
    ];

    internal string Describe()
    {
        HashSet<string>? granted;
        try { granted=JsonSerializer.Deserialize<HashSet<string>>(Scopes??"null"); }
        catch(JsonException){granted=null;}
        return string.Join(Environment.NewLine,Permissions.Select(p=>
            $"{(granted==null?"未知":granted.Contains(p.Scope)?"已记录":"缺少")}    {p.Label}    {p.Scope}"));
    }

    internal static List<Character> Read(string file)
    {
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="""
            SELECT character_id,coalesce(name,''),coalesce(corporation_name,'—'),
              (SELECT count(*) FROM assets WHERE scope='char:'||c.character_id),
              (SELECT count(*) FROM blueprints WHERE scope='char:'||c.character_id),scopes
            FROM characters c ORDER BY name,character_id
            """;
        using var r=cmd.ExecuteReader();
        List<Character> rows=[];
        while(r.Read()) rows.Add(new(r.GetInt64(0),r.GetString(1),r.GetString(2),r.GetInt64(3),r.GetInt64(4),
            r.IsDBNull(5)?null:r.GetString(5)));
        return rows;
    }
}

internal record IndustryJob(string Scope,long Id,long? Installer,string Activity,string Blueprint,long? Runs,string Status,string End)
{
    public long? BlueprintId {get;init;}
    public string State=>JobRow.StatusName(Status);

    internal static List<IndustryJob> Read(string file,long pilot)
    {
        if(pilot<=0)throw new ArgumentOutOfRangeException(nameof(pilot));
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.Parameters.AddWithValue("$pilot",pilot);
        cmd.CommandText="""
            SELECT j.scope,j.job_id,j.installer_id,coalesce(j.activity,cast(j.activity_id AS TEXT),'—'),
                   coalesce(t.name,t.name_en,cast(j.blueprint_type_id AS TEXT),'—'),j.runs,coalesce(j.status,'—'),coalesce(j.end_date,'—')
            FROM industry_jobs j JOIN characters c ON c.character_id=$pilot
            LEFT JOIN types t ON t.type_id=j.blueprint_type_id
            WHERE j.scope='char:'||c.character_id OR (j.scope='corp:'||c.corporation_id AND j.installer_id=c.character_id)
            ORDER BY j.end_date DESC,j.job_id DESC,j.scope
            """;
        using var r=cmd.ExecuteReader();
        List<IndustryJob> jobs=[];
        while(r.Read())jobs.Add(new(r.GetString(0),r.GetInt64(1),r.IsDBNull(2)?null:r.GetInt64(2),
            r.GetString(3),r.GetString(4),r.IsDBNull(5)?null:r.GetInt64(5),r.GetString(6),r.GetString(7)));
        return jobs;
    }
}

public partial class Shell
{
    internal Window SkillWindow(Window owner,Dictionary<string,Dictionary<int,int>> pilots,string first)
    {
        var body=new DockPanel{Margin=new Thickness(14)};
        var win=new Window{Owner=owner,Title="技能对比 · 旧库快照",Content=body,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(900,SystemParameters.WorkArea.Width),Height=Math.Min(580,SystemParameters.WorkArea.Height)};
        var bar=new WrapPanel();
        DockPanel.SetDock(bar,Dock.Top);
        body.Children.Add(bar);
        var names=pilots.Keys.ToArray();
        ComboBox Pick(string label,string selected)
        {
            bar.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
            var box=new ComboBox{ItemsSource=names,SelectedItem=selected,Width=190,Margin=new Thickness(5),IsSynchronizedWithCurrentItem=false};
            bar.Children.Add(box);
            return box;
        }
        var left=Pick("甲",first);
        var right=Pick("乙",names.FirstOrDefault(n=>n!=first)??first);
        bar.Children.Add(new TextBlock{Text="搜索",VerticalAlignment=VerticalAlignment.Center});
        var query=new TextBox{Width=135,Padding=new Thickness(4),Margin=new Thickness(5),ToolTip="中英文技能名或 ID"};
        bar.Children.Add(query);
        var different=new CheckBox{Content="仅差异或缺失",Foreground=Foreground,VerticalAlignment=VerticalAlignment.Center};
        bar.Children.Add(different);
        var note=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,6,0,8)};
        DockPanel.SetDock(note,Dock.Top);
        body.Children.Add(note);
        var grid=new DataGrid{AutoGenerateColumns=false,IsReadOnly=true,HeadersVisibility=DataGridHeadersVisibility.Column,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,
            AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=Table.RowHeight,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (label,key,width) in new[]{("技能","Name",200),("英文","English",220),("技能 ID","Id",100),
            ("甲","Left",85),("乙","Right",85),("乙减甲","Gap",90)})
            grid.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key){TargetNullValue=key=="Gap"?"—":"未记录"}});
        body.Children.Add(grid);
        List<SkillDifference> all=[];
        void Filter()
        {
            string q=query.Text.Trim();
            var shown=all.Where(x=>(different.IsChecked!=true||x.Gap!=0) && (q.Length==0||x.Id.ToString()==q||
                x.Name.Contains(q,StringComparison.OrdinalIgnoreCase)||x.English.Contains(q,StringComparison.OrdinalIgnoreCase))).ToList();
            grid.ItemsSource=shown;
            note.Text=$"显示 {shown.Count} / {all.Count} 项 · "+(all.Count==0?"暂无技能记录。":
                "手工等级优先。未记录的技能不计算等级差，双方都未记录的技能不显示。");
        }
        void Refresh()
        {
            if(left.SelectedItem is not string a || right.SelectedItem is not string b)return;
            all=SkillDifference.Compare(pilots[a],pilots[b],items);
            Filter();
        }
        left.SelectionChanged+=(_,_)=>Refresh();
        right.SelectionChanged+=(_,_)=>Refresh();
        query.TextChanged+=(_,_)=>Filter();
        different.Click+=(_,_)=>Filter();
        Refresh();
        return win;
    }

    internal Window JobsWindow(Window owner,Character pilot,List<IndustryJob> jobs,long? captured=null)
    {
        var panel=new DockPanel{Margin=new Thickness(16)};
        bool personal=captured.HasValue;
        if(personal && jobs.Any(j=>j.Scope!="char:"+pilot.Id))throw new System.IO.InvalidDataException("个人任务归属不一致。");
        var pick=new ComboBox{ItemsSource=new[]{"个人任务","当前军团 · 本人安装"},SelectedIndex=0,Width=220};
        if(personal)pick.Visibility=Visibility.Collapsed;
        var summary=new TextBlock{Margin=new Thickness(10),TextWrapping=TextWrapping.Wrap};
        var bar=new WrapPanel();
        bar.Children.Add(pick);
        bar.Children.Add(summary);
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        var grid=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,HeadersVisibility=DataGridHeadersVisibility.Column,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,
            AlternatingRowBackground=Table.AlternatingRowBackground};
        foreach(var (title,key,width) in new[]{("蓝图","Blueprint",220),("活动","Activity",105),("状态",personal?"State":"Status",100),
            ("流程","Runs",70),(personal?"结束时间（本地）":"结束时间（原值）","End",185),("所属","Scope",145),("安装者 ID","Installer",125),("任务 ID","Id",125)})
            grid.Columns.Add(new DataGridTextColumn{Header=title,Binding=new Binding(key){TargetNullValue="—"},Width=width});
        if(personal)grid.Columns.Add(new DataGridTextColumn{Header="蓝图实例 ID",Binding=new Binding("BlueprintId"),Width=150});
        panel.Children.Add(grid);
        void Apply()
        {
            var rows=jobs.Where(j=>pick.SelectedIndex==0 ? j.Scope=="char:"+pilot.Id :
                j.Scope.StartsWith("corp:",StringComparison.Ordinal) && j.Installer==pilot.Id).ToList();
            grid.ItemsSource=rows;
            summary.Text=$"{rows.Count} 条 · 未交付 {rows.Count(j=>j.Status is "active" or "paused" or "ready")} 条 · 本地只读快照";
            if(captured is long stamp)
                summary.Text+=$" · {DateTimeOffset.FromUnixTimeSeconds(stamp).LocalDateTime:g}"+
                    (JobRow.Stale(stamp,DateTimeOffset.UtcNow.ToUnixTimeSeconds())?" · 已过期，仅供参考":"");
        }
        pick.SelectionChanged+=(_,_)=>Apply();
        Apply();
        return new Window{Owner=owner,Title=$"{pilot.Name} · {pilot.Id} · 工业任务",Content=panel,
            Width=Math.Min(1080,SystemParameters.WorkArea.Width),Height=Math.Min(650,SystemParameters.WorkArea.Height),
            WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14};
    }

    async void ShowCharacters(object sender,RoutedEventArgs e)
    {
        var file=ChooseLegacy();
        if(file==null)return;
        CharactersButton.IsEnabled=false;
        try
        {
            var rows=await Task.Run(()=>Character.Read(file));
            RememberLegacy(file);
            if(!IsVisible) return;
            var panel=new DockPanel{Margin=new Thickness(18)};
            var win=new Window{Owner=this,Title="角色管理  ·  只读快照",Content=panel,
                Width=Math.Min(880, SystemParameters.WorkArea.Width),Height=Math.Min(660,SystemParameters.WorkArea.Height),
                WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Background,Foreground=Foreground,
                FontFamily=FontFamily,FontSize=14};
            var note=new TextBlock{Text=rows.Count==0?"此库没有角色记录。请先在原版登录并同步。":
                $"共 {rows.Count} 个角色   ·   选择角色查看已记录权限。实际授权有效性和军团职位尚未在线核验。",
                TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,12)};
            DockPanel.SetDock(note,Dock.Top);
            panel.Children.Add(note);
            var table=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,ItemsSource=rows,SelectionMode=DataGridSelectionMode.Single,
                Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,
                AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=34,HeadersVisibility=DataGridHeadersVisibility.Column,
                GridLinesVisibility=DataGridGridLinesVisibility.None,MaxHeight=220};
            win.SizeChanged+=(_,_)=>table.Height=Math.Clamp(win.ActualHeight*0.32,70,220);
            table.ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader));
            foreach(var (label,key,width) in new[]{("角色","Name",180),("角色 ID","Id",140),("军团","Corporation",220),
                ("资产记录","Assets",120),("蓝图实例","Blueprints",120)})
                table.Columns.Add(new DataGridTextColumn{Header=label,Binding=new Binding(key),Width=width});
            DockPanel.SetDock(table,Dock.Top);
            panel.Children.Add(table);
            var snapshots=new WrapPanel{IsEnabled=rows.Count>0};
            DockPanel.SetDock(snapshots,Dock.Top);
            panel.Children.Add(snapshots);
            var assets=new Button{Content="个人资产",Padding=new Thickness(6)};
            var prints=new Button{Content="个人蓝图与任务占用",Padding=new Thickness(6)};
            snapshots.Children.Add(assets);
            snapshots.Children.Add(prints);
            var jobs=new Button{Content="工业任务",Padding=new Thickness(6)};
            snapshots.Children.Add(jobs);
            jobs.Click+=OpenSnapshot;
            assets.Click+=OpenSnapshot;
            prints.Click+=OpenSnapshot;
            async void OpenSnapshot(object sender,RoutedEventArgs args)
            {
                if(table.SelectedItem is not Character selected)return;
                bool blueprints=sender==prints;
                snapshots.IsEnabled=false;
                try
                {
                    if(sender==jobs)
                    {
                        var records=await Task.Run(()=>IndustryJob.Read(file,selected.Id));
                        if(win.IsVisible && (table.SelectedItem as Character)?.Id==selected.Id)
                            JobsWindow(win,selected,records).ShowDialog();
                        return;
                    }
                    var inventory=await Task.Run(()=>Holding.Read(file,selected.Id,blueprints));
                    if(!win.IsVisible || (table.SelectedItem as Character)?.Id!=selected.Id)return;
                    var snapshot=HoldingsWindow(inventory,personal:selected,blueprints:blueprints);
                    snapshot.Owner=win;
                    snapshot.ShowDialog();
                }
                catch(Exception ex){if(win.IsVisible)note.Text="无法读取个人快照 · "+ex.Message;}
                finally{snapshots.IsEnabled=true;}
            }
            var compare=new Button{Content="查看与对比技能",Padding=new Thickness(6),IsEnabled=rows.Count>0};
            DockPanel.SetDock(compare,Dock.Top);
            panel.Children.Add(compare);
            compare.Click+=async (_,_)=>{
                if(table.SelectedItem is not Character selected)return;
                compare.IsEnabled=false;
                try
                {
                    var pilots=await Task.Run(()=>Refining.Pilots(file));
                    if(!win.IsVisible)return;
                    string first=$"{selected.Name} · {selected.Id}";
                    if(!pilots.ContainsKey(first))throw new InvalidOperationException("角色已变更，请重新打开角色管理。");
                    SkillWindow(win,pilots,first).ShowDialog();
                }
                catch(Exception ex){if(win.IsVisible)note.Text="无法读取技能档案 · "+ex.Message;}
                finally{compare.IsEnabled=true;}
            };
            var details=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
                Margin=new Thickness(0,12,0,0),Background=Table.Background,Foreground=Table.Foreground,Padding=new Thickness(12)};
            panel.Children.Add(details);
            table.SelectionChanged+=(_,_)=>details.Text=(table.SelectedItem as Character)?.Describe()??"";
            if(rows.Count>0)table.SelectedIndex=0;
            win.ShowDialog();
        }
        catch(Exception ex){MessageBox.Show(this,"无法查看角色，请选择旧版完整数据库。\n"+ex.Message,"角色管理");}
        finally{CharactersButton.IsEnabled=true;}
    }
}
