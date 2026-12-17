using Microsoft.Data.Sqlite;

using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Threading;

namespace Dealer;

internal record Holding(string Scope,long Id,int Type,string Name,string Owner,string Kind,
    long Qty,int? Me,int? Te,int? Runs,string Place,string Job,long Stamp)
{
    public long Site {get;init;}
    public string SiteName {get;init;}="";
    public string Remaining=>Kind=="原图 BPO"?"无限":Kind=="资产"?"—":Runs?.ToString()??"未知";
    public string Updated=>Stamp>0?DateTimeOffset.FromUnixTimeSeconds(Stamp).LocalDateTime.ToString("yyyy-MM-dd HH:mm"):"未知";
    public bool Matches(string query)=>query.Length==0 || Name.Contains(query,StringComparison.OrdinalIgnoreCase)
        || Place.Contains(query,StringComparison.OrdinalIgnoreCase)||Owner.Contains(query,StringComparison.OrdinalIgnoreCase)
        || Type.ToString()==query || Id.ToString()==query;
    public static List<Holding> Read(string file,long? characterId=null,bool blueprints=false)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        return Read(tx,characterId,blueprints);
    }

    internal static List<Holding> Read(SqliteTransaction tx,long? characterId=null,bool blueprints=false)
    {
        using var cmd=tx.Connection!.CreateCommand();
        cmd.Transaction=tx;
        if(characterId is <=0)throw new ArgumentOutOfRangeException(nameof(characterId));
        if(blueprints && !characterId.HasValue)throw new ArgumentException("请指定角色");
        cmd.Parameters.AddWithValue("$bp",blueprints);
        cmd.Parameters.AddWithValue("$scope",characterId.HasValue?"char:"+characterId.Value:DBNull.Value);
        void Each(string sql,Action<SqliteDataReader> read)
        {
            cmd.CommandText=sql;
            using var r=cmd.ExecuteReader();
            while(r.Read()) read(r);
        }
        Dictionary<string,string> owners=[];
        Each("SELECT character_id,name,corporation_id,corporation_name FROM characters WHERE $scope IS NULL OR $scope='char:'||character_id",r=>{
            if(!r.IsDBNull(1)) owners["char:"+r.GetInt64(0)]=r.GetString(1);
            if(!r.IsDBNull(2)&&!r.IsDBNull(3)) owners["corp:"+r.GetInt64(2)]="军团 · "+r.GetString(3);
        });
        Dictionary<long,string> places=[];
        Each("""
            SELECT system_id,name FROM solar_systems
            UNION ALL SELECT loc.id,coalesce(s.name||' / ','')||loc.name FROM
             (SELECT structure_id id,name,solar_system_id FROM corp_structures
              UNION ALL SELECT structure_id,name,solar_system_id FROM structures
              UNION ALL SELECT station_id,name,solar_system_id FROM stations) loc
            LEFT JOIN solar_systems s ON s.system_id=loc.solar_system_id
            """,r=>{if(!r.IsDBNull(1)&&r.GetString(1)!="") places[r.GetInt64(0)]=r.GetString(1);});
        Dictionary<(string,long),string> jobs=[];
        Each("""
            SELECT scope,blueprint_id,coalesce(activity,'')||' · '||status FROM industry_jobs
            WHERE ($scope IS NULL OR ($bp=1 AND scope=$scope)) AND blueprint_id IS NOT NULL AND status IN ('active','paused','ready')
            """,r=>jobs[(r.GetString(0),r.GetInt64(1))]=r.GetString(2));
        Dictionary<(string,long),(long Parent,string Label)> containers=[];
        Each("""
            SELECT scope,item_id,coalesce(location_id,0),coalesce(t.name,t.name_en,'容器')||' #'||item_id||' · '||coalesce(location_flag,'—')
            FROM assets a LEFT JOIN types t ON a.type_id=t.type_id
            WHERE $scope IS NULL OR a.scope=$scope
            """,r=>containers[(r.GetString(0),r.GetInt64(1))]=(r.GetInt64(2),r.GetString(3)));
        string Location(string scope,long id,string flag,out long site)
        {
            site=0;
            Stack<string> parts=new();
            if(flag!="") parts.Push(flag);
            HashSet<long> seen=[];
            while(id!=0 && containers.TryGetValue((scope,id),out var parent))
            {
                if(!seen.Add(id)||seen.Count>64){parts.Push($"容器循环或层级异常 #{id}");return string.Join(" / ",parts);}
                parts.Push(parent.Label);
                id=parent.Parent;
            }
            site=id;
            parts.Push(id==0?"未提供地点":places.GetValueOrDefault(id,$"地点未缓存 #{id}"));
            return string.Join(" / ",parts);
        }
        List<Holding> rows=[];
        Each("""
            SELECT scope,item_id,h.type_id,coalesce(t.name,t.name_en,cast(h.type_id AS TEXT)),quantity,me,te,runs,
            coalesce(location_id,0),coalesce(location_flag,''),coalesce(fetched_at,0),bp FROM
            (SELECT scope,item_id,type_id,quantity,material_efficiency me,time_efficiency te,runs,location_id,location_flag,fetched_at,1 bp FROM blueprints WHERE $scope IS NULL OR ($bp=1 AND scope=$scope)
            UNION ALL SELECT scope,item_id,type_id,quantity,NULL,NULL,NULL,location_id,location_flag,fetched_at,0 FROM assets WHERE $scope IS NULL OR ($bp=0 AND scope=$scope)) h
            LEFT JOIN types t ON t.type_id=h.type_id
            """,r=>{
            string scope=r.GetString(0);
            long id=r.GetInt64(1),qty=r.IsDBNull(4)?0:r.GetInt64(4);
            int? Num(int i)=>r.IsDBNull(i)?null:r.GetInt32(i);
            int? runs=Num(7);
            bool bp=r.GetInt32(11)==1;
            string kind=!bp?"资产":qty==-2||runs>=0?"拷贝 BPC":qty==-1||qty>0?"原图 BPO":"未知";
            rows.Add(new(scope,id,r.GetInt32(2),r.GetString(3),owners.GetValueOrDefault(scope,scope),kind,
                bp&&qty<0?1:qty,Num(5),Num(6),runs>=0?runs:null,Location(scope,r.GetInt64(8),r.GetString(9),out long site),
                jobs.GetValueOrDefault((scope,id),bp?"无已知占用":"—"),r.GetInt64(10)){Site=site,SiteName=places.GetValueOrDefault(site,"未缓存地点")});
        });
        return rows;
    }
}

public partial class Shell
{
    async void ShowHoldings(object sender,RoutedEventArgs e)
    {
        var file=ChooseLegacy();
        if(file==null)return;
        HoldingsButton.IsEnabled=false;
        try
        {
            var rows=await Task.Run(()=>Holding.Read(file));
            RememberLegacy(file);
            if(IsVisible) HoldingsWindow(rows,file).ShowDialog();
        }
        catch(Exception ex){MessageBox.Show(this,"读取失败，请选择完整旧库。\n"+ex.Message,"蓝图与资产");}
        finally{HoldingsButton.IsEnabled=true;}
    }

    internal Window HoldingsWindow(List<Holding> rows,string? file=null,Character? personal=null,bool blueprints=false)
    {
        if(blueprints && personal==null)throw new ArgumentException("请指定角色");
        if(personal!=null && rows.Any(h=>h.Scope!="char:"+personal.Id || (h.Kind=="资产")==blueprints))
            throw new System.IO.InvalidDataException("个人快照归属或类型不一致");
        var panel=new DockPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Title="蓝图库与库存  ·  本地只读快照",Content=panel,
            Width=Math.Min(1320,SystemParameters.WorkArea.Width),Height=Math.Min(750,SystemParameters.WorkArea.Height),
            WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14};
        var filters=new WrapPanel();
        DockPanel.SetDock(filters,Dock.Top);
        panel.Children.Add(filters);
        var kind=new ComboBox{ItemsSource=new[]{"全部蓝图","原图 BPO","拷贝 BPC","未知","资产"},SelectedIndex=0,Width=130};
        var owners=new ComboBox{Width=230,Margin=new Thickness(8,0,8,0)};
        owners.Items.Add("所有角色与军团");
        foreach(var h in rows.DistinctBy(h=>h.Scope).OrderBy(h=>h.Owner))
            owners.Items.Add(new ComboBoxItem{Content=$"{h.Owner} · {h.Scope}",Tag=h.Scope});
        owners.SelectedIndex=0;
        var query=new TextBox{Width=245,Padding=new Thickness(6),ToolTip="搜索物品、所属人、地点、类型或实例 ID"};
        filters.Children.Add(kind);filters.Children.Add(owners);filters.Children.Add(query);
        var summary=new TextBlock{Margin=new Thickness(0,10,0,10),TextWrapping=TextWrapping.Wrap};
        DockPanel.SetDock(summary,Dock.Top);
        panel.Children.Add(summary);
        var detail=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,MaxHeight=90,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
            Background=Table.Background,Foreground=Table.Foreground,Padding=new Thickness(8)};
        DockPanel.SetDock(detail,Dock.Bottom);
        panel.Children.Add(detail);
        var view=new ListCollectionView(rows);
        var grid=new DataGrid{ItemsSource=view,AutoGenerateColumns=false,IsReadOnly=true,RowHeight=Table.RowHeight,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,
            HeadersVisibility=DataGridHeadersVisibility.Column,GridLinesVisibility=DataGridGridLinesVisibility.None,EnableRowVirtualization=true,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (label,prop,width) in new[]{("物品","Name",210),("类型","Kind",105),("所属","Owner",155),("数量","Qty",90),
            ("ME","Me",65),("TE","Te",65),("剩余流程","Remaining",95),("位置","Place",340),("占用","Job",150),
            ("更新时间","Updated",170),("实例 ID","Id",160),("类型 ID","Type",95)})
            grid.Columns.Add(new DataGridTextColumn{Header=label,Binding=new Binding(prop),Width=width,
                SortMemberPath=prop=="Remaining"?"Runs":prop=="Updated"?"Stamp":prop});
        grid.FrozenColumnCount=1;
        grid.SelectionChanged+=(_,_)=>detail.Text=grid.SelectedItem is Holding h?$"{h.Name}  ·  {h.Scope}  ·  #{h.Id}\n{h.Place}":"";
        panel.Children.Add(grid);
        var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(130)};
        var calculate=new Button{Content="用选中蓝图计算",Padding=new Thickness(8),IsEnabled=false};
        filters.Children.Add(calculate);
        grid.SelectionChanged+=(_,_)=>calculate.IsEnabled=file!=null && grid.SelectedItem is Holding {Kind:"原图 BPO" or "拷贝 BPC"};
        calculate.Click+=(_,_)=>{
            if(file!=null && grid.SelectedItem is Holding selected) MaterialWindow(win,file,selected).ShowDialog();
        };
        var schedule=new Button{Content="排程所选蓝图",Padding=new Thickness(8),Margin=new Thickness(6,0,0,0)};
        filters.Children.Add(schedule);
        if(personal!=null)
        {
            win.Title=$"{personal.Name} · {personal.Id} · {(blueprints?"个人蓝图与占用":"个人资产")}只读快照";
            kind.SelectedIndex=blueprints?0:4;
            kind.Visibility=owners.Visibility=calculate.Visibility=schedule.Visibility=Visibility.Collapsed;
        }
        schedule.Click+=(_,_)=>{
            if(file==null)return;
            var chosen=grid.SelectedItems.Cast<Holding>().ToList();
            if(chosen.Count==0||chosen.Any(h=>h.Kind is not ("原图 BPO" or "拷贝 BPC")))
            {summary.Text="请用 Ctrl 或 Shift 选择一张或多张实物蓝图。";return;}
            ScheduleWindow(win,file,chosen,rows).ShowDialog();
        };
        void Apply()
        {
            timer.Stop();
            var q=query.Text.Trim();
            string? scope=(owners.SelectedItem as ComboBoxItem)?.Tag as string;
            var selected=(string)kind.SelectedItem;
            bool all=kind.SelectedIndex==0;
            view.Filter=o=>o is Holding h && (all?h.Kind!="资产":h.Kind==selected) && (scope==null||h.Scope==scope) && h.Matches(q);
            summary.Text=$"{view.Count:N0} 条   ·   搜索名称、地点或 ID   ·   选择记录查看完整位置。仅显示同步实例，不包含手工配方。";
            grid.SelectedIndex=view.Count==0?-1:0;
        }
        timer.Tick+=(_,_)=>Apply();
        win.Closed+=(_,_)=>timer.Stop();
        query.TextChanged+=(_,_)=>{timer.Stop();timer.Start();};
        owners.SelectionChanged+=(_,_)=>Apply();
        kind.SelectionChanged+=(_,_)=>Apply();
        Apply();
        return win;
    }
}
