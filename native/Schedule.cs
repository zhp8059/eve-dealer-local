using System.Globalization;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record Work(Holding Blueprint,int Runs,decimal Facility);
internal record Planned(string Pilot,int Slot,string Name,long Id,int Runs,TimeSpan Start,TimeSpan Finish)
{
    public string Parents {get;init;}="";
    public TimeSpan Duration=>Finish-Start;
}

internal record PilotOption(string Pilot,int Slots,TimeSpan? Duration,string Reason)
{
    public string Status=>Duration.HasValue?"可排程":"受限";
}

internal static class Schedule
{
    sealed record Pilot(long Id,string Name,long Corp,Dictionary<int,int> Skills,long[] Free);

    internal static Dictionary<int,int> Levels(string cache,string profile,bool automatic)
    {
        Dictionary<int,int> result=[];
        void Merge(JsonElement obj)
        {
            if(obj.ValueKind!=JsonValueKind.Object)return;
            foreach(var prop in obj.EnumerateObject())
                if(int.TryParse(prop.Name,out int id)&&int.TryParse(prop.Value.ToString(),out int level))
                    result[id]=Math.Clamp(level,0,5);
        }
        if(automatic)
        {
            using var doc=JsonDocument.Parse(cache);
            if(doc.RootElement.TryGetProperty("levels",out var levels))Merge(levels);
        }
        using var manual=JsonDocument.Parse(profile);
        Merge(manual.RootElement);
        return result;
    }

    internal static List<Planned> Build(string file,IEnumerable<Work> orders,bool dependencies=false,decimal materialFactor=1,bool useStock=false,long? site=null,List<PilotOption>? options=null)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText="""
            SELECT c.character_id,c.name,coalesce(c.corporation_id,0),coalesce(p.auto_skills,1),
            coalesce(p.skills,'{}'),coalesce(k.v,'{}'),
            (SELECT count(distinct job_id) FROM industry_jobs WHERE installer_id=c.character_id
             AND status IN ('active','paused') AND activity_id=1)
            FROM characters c LEFT JOIN character_profiles p ON p.character_id=c.character_id
            LEFT JOIN kv k ON k.k='skills:'||c.character_id ORDER BY c.character_id
            """;
        List<Pilot> pilots=[];
        using(var r=cmd.ExecuteReader())
            while(r.Read())
            {
                var skills=Levels(r.GetString(5),r.GetString(4),r.GetBoolean(3));
                int slots=1+skills.GetValueOrDefault(3387)+skills.GetValueOrDefault(24625)-r.GetInt32(6);
                pilots.Add(new(r.GetInt64(0),r.GetString(1),r.GetInt64(2),skills,new long[Math.Max(slots,0)]));
            }

        Dictionary<(string,long),(long Used,long Free)> instances=[];
        List<Planned> plan=[];
        var jobs=orders.ToList();
        if(options!=null && jobs.Count!=1)throw new ArgumentException("请只选择一张蓝图。");
        var parents=jobs.Select(_=>new HashSet<int>()).ToArray();
        if(dependencies)
        {
            var producers=new Dictionary<(string,int),List<int>>();
            Dictionary<(string Scope,int Id),long> supply=[],demand=[];
            var materials=jobs.Select(_=>new List<int>()).ToArray();
            for(int i=0;i<jobs.Count;i++)
            {
                var bp=jobs[i].Blueprint;
                cmd.Parameters.Clear();
                cmd.Parameters.AddWithValue("$type",bp.Type);
                cmd.Parameters.AddWithValue("$owner",bp.Scope);
                cmd.Parameters.AddWithValue("$item",bp.Id);
                cmd.CommandText="""
                    SELECT product_type_id,1,quantity,NULL FROM activity_products WHERE blueprint_type_id=$type
                        AND activity='manufacturing' AND coalesce(probability,1)=1 AND quantity>0
                    UNION ALL SELECT material_type_id,0,quantity,
                        (SELECT material_efficiency FROM blueprints WHERE scope=$owner AND item_id=$item AND type_id=$type)
                        FROM activity_materials WHERE blueprint_type_id=$type
                        AND activity='manufacturing'
                    """;
                using var r=cmd.ExecuteReader();
                while(r.Read())
                {
                    int id=r.GetInt32(0);
                    var key=(bp.Scope,id);
                    long units=r.GetInt64(2);
                    if(!r.GetBoolean(1))
                    {
                        if(r.IsDBNull(3))throw new InvalidOperationException(bp.Name+" 缺少有效 ME，请重新打开蓝图库。");
                        long required=Materials.Quantity(units,jobs[i].Runs,r.GetInt32(3),materialFactor,false);
                        demand[key]=checked(demand.GetValueOrDefault(key)+required);
                        materials[i].Add(id);
                        continue;
                    }
                    supply[key]=checked(supply.GetValueOrDefault(key)+units*jobs[i].Runs);
                    if(!producers.TryGetValue((bp.Scope,id),out var list))producers[(bp.Scope,id)]=list=[];
                    list.Add(i);
                }
            }
            for(int i=0;i<jobs.Count;i++)
                foreach(int id in materials[i])
                    if(producers.TryGetValue((jobs[i].Blueprint.Scope,id),out var list))parents[i].UnionWith(list);

            Dictionary<string,Dictionary<int,long>> byOwner=[];
            foreach(var (key,required) in demand)
            {
                if(!supply.TryGetValue(key,out long made)||made>=required)continue;
                cmd.Parameters.Clear();
                cmd.Parameters.AddWithValue("$owner",key.Scope);
                cmd.Parameters.AddWithValue("$id",key.Id);
                long stock=0;
                if(useStock)
                {
                    if(!byOwner.TryGetValue(key.Scope,out var balances))byOwner[key.Scope]=balances=Materials.StockAt(tx,key.Scope,site);
                    stock=balances.GetValueOrDefault(key.Id);
                }
                if(stock>=required-made)continue;
                cmd.CommandText="SELECT coalesce(name,name_en) FROM types WHERE type_id=$id";
                throw new InvalidOperationException($"{key.Scope} · {cmd.ExecuteScalar()} #{key.Id} 前置产量不足：需求 {required}，产出 {made}，库存抵扣 {stock}，缺少 {required-made-stock}。请增加前置流程或移除该前置工单改为外购。");
            }
        }
        var completed=new Dictionary<int,long>();
        var pending=Enumerable.Range(0,jobs.Count).ToList();
        while(pending.Count>0)
        {
            var available=pending.Where(i=>parents[i].All(completed.ContainsKey)).ToArray();
            if(available.Length==0)throw new InvalidOperationException("制造配方依赖循环，请检查所选蓝图。");
            pending.RemoveAll(i=>parents[i].All(completed.ContainsKey));
            foreach(int index in available)
            {
                var order=jobs[index];
                var (bp,runs,factor)=order;
                string label=$"{bp.Name} #{bp.Id}";
                if(runs<=0 || factor is <=0 or >10)throw new ArgumentException("流程须为正整数，设施时间倍率须大于零且不超过 10。");
                var key=(bp.Scope,bp.Id);
                var (used,ready)=instances.GetValueOrDefault(key);
                cmd.Parameters.Clear();
                foreach(int parent in parents[index])ready=Math.Max(ready,completed[parent]);
                cmd.Parameters.AddWithValue("$scope",bp.Scope);
                cmd.Parameters.AddWithValue("$id",bp.Id);
                cmd.Parameters.AddWithValue("$type",bp.Type);
                cmd.CommandText="""
                    SELECT b.quantity,b.runs,b.time_efficiency,a.time,
                    EXISTS(SELECT 1 FROM industry_jobs j WHERE j.scope=b.scope AND j.blueprint_id=b.item_id
                           AND j.status IN ('active','ready','paused'))
                    FROM blueprints b JOIN blueprint_activities a ON a.blueprint_type_id=b.type_id AND a.activity='manufacturing'
                    WHERE b.scope=$scope AND b.item_id=$id AND b.type_id=$type
                    """;
                decimal seconds;
                using(var r=cmd.ExecuteReader())
                {
                    if(!r.Read())throw new InvalidOperationException(label+" 蓝图已变更或没有制造配方");
                    if(r.GetBoolean(4))throw new InvalidOperationException(label+" 有未交付项目");
                    long qty=r.IsDBNull(0)?0:r.GetInt64(0);
                    long left=r.IsDBNull(1)?-1:r.GetInt64(1);
                    if(qty==-2||left>=0)
                    {
                        if(used+runs>left)throw new InvalidOperationException(label+" 拷贝流程不足或未知");
                    }
                    else if(qty!=-1&&qty<=0)throw new InvalidOperationException(label+" 蓝图类型未知");
                    if(r.IsDBNull(2)||r.GetInt32(2) is <0 or >20||r.IsDBNull(3)||r.GetInt64(3)<=0)
                        throw new InvalidOperationException(label+" 缺少有效 TE 或工时");
                    seconds=(decimal)r.GetInt64(3)*runs*(1-r.GetInt32(2)/100m)*factor;
                }
                cmd.CommandText="""
                    SELECT s.skill_type_id,s.level,coalesce(t.name,t.name_en,'技能')
                    FROM activity_skills s LEFT JOIN types t ON t.type_id=s.skill_type_id
                    WHERE s.blueprint_type_id=$type AND s.activity='manufacturing' ORDER BY s.skill_type_id
                    """;
                List<(int Id,int Level,string Name)> requirements=[];
                using(var r=cmd.ExecuteReader())
                    while(r.Read())requirements.Add((r.GetInt32(0),r.GetInt32(1),r.GetString(2)));
                Pilot? chosen=null;
                long start=0,end=long.MaxValue;
                int slot=0;
                List<string> reasons=[];
                foreach(var pilot in pilots)
                {
                    if(bp.Scope!=$"char:{pilot.Id}" && !(pilot.Corp>0&&bp.Scope==$"corp:{pilot.Corp}"))continue;
                    var skills=pilot.Skills;
                    var missing=requirements.Where(s=>skills.GetValueOrDefault(s.Id)<s.Level)
                        .Select(s=>$"{s.Name} #{s.Id} {(skills.TryGetValue(s.Id,out int actual)?actual.ToString():"未记录")} → {s.Level} 级").ToList();
                    if(pilot.Free.Length==0)missing.Add("无空闲制造槽");
                    string name=$"{pilot.Name} #{pilot.Id}";
                    if(missing.Count>0)
                    {
                        string reason=string.Join("、",missing);
                        reasons.Add(name+" "+reason);
                        options?.Add(new(name,pilot.Free.Length,null,reason));
                        continue;
                    }
                    long free=pilot.Free.Min();
                    long from=Math.Max(free,ready);
                    decimal duration=seconds*(1-.04m*skills.GetValueOrDefault(3380))*(1-.03m*skills.GetValueOrDefault(3388));
                    long finish=checked(from+Math.Max(1,(long)decimal.Round(duration)));
                    options?.Add(new(name,pilot.Free.Length,TimeSpan.FromSeconds(finish-from),"必需技能满足"));
                    if(finish>=end)continue;
                    chosen=pilot;
                    slot=Array.IndexOf(pilot.Free,free);
                    start=from;
                    end=finish;
                }
                if(chosen==null && options is {Count:>0})return plan;
                if(chosen==null)throw new InvalidOperationException(label+" · "+(reasons.Count==0?"未找到所属角色或军团成员":string.Join(" / ",reasons)));
                chosen.Free[slot]=end;
                instances[key]=(used+runs,end);
                plan.Add(new($"{chosen.Name} #{chosen.Id}",slot+1,bp.Name,bp.Id,runs,TimeSpan.FromSeconds(start),TimeSpan.FromSeconds(end))
                    {Parents=string.Join("、",parents[index].Select(i=>jobs[i].Blueprint.Id))});
                completed[index]=end;
            }
        }
        return plan;
    }
}

public partial class Shell
{
    internal Window ScheduleWindow(Window owner,string file,List<Holding> selected,List<Holding>? holdings=null)
    {
        var panel=new DockPanel{Margin=new Thickness(16)};
        var win=new Window{Owner=owner,Title="制造排程 · 本地模拟",Content=panel,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1080,SystemParameters.WorkArea.Width),Height=Math.Min(660,SystemParameters.WorkArea.Height)};
        var note=new TextBlock{Text="按列表顺序安排，双击流程或设施时间倍率可修改。时间从零开始，按天.时:分:秒显示。依赖排程仅核对所选工单间的供需，不检查外购材料和军团职位。",TextWrapping=TextWrapping.Wrap};
        DockPanel.SetDock(note,Dock.Top);
        panel.Children.Add(note);
        var button=new Button{Content="计算制造排程",Padding=new Thickness(8),Margin=new Thickness(0,8,0,8)};
        var actions=new WrapPanel();
        DockPanel.SetDock(actions,Dock.Top);
        panel.Children.Add(actions);
        actions.Children.Add(button);
        var recommend=new Button{Content="选中蓝图推荐角色",Padding=new Thickness(6)};
        actions.Children.Add(recommend);
        var linked=new CheckBox{Content="依赖排程 / 采购抵扣计划产出",Foreground=Foreground,Margin=new Thickness(6),VerticalAlignment=VerticalAlignment.Center};
        actions.Children.Add(linked);
        actions.Children.Add(new TextBlock{Text="  设施材料倍率 ",VerticalAlignment=VerticalAlignment.Center});
        var factor=new TextBox{Text="1",Width=70,Padding=new Thickness(5),VerticalAlignment=VerticalAlignment.Center};
        actions.Children.Add(factor);
        var inventory=new CheckBox{Content="抵扣库存（含在用）",Foreground=Foreground,
            Margin=new Thickness(8),VerticalAlignment=VerticalAlignment.Center};
        actions.Children.Add(inventory);
        var sites=new ComboBox{Width=200,IsEnabled=false,VerticalAlignment=VerticalAlignment.Center};
        sites.Items.Add(new ComboBoxItem{Content="全部地点"});
        var scopes=selected.Select(x=>x.Scope).ToHashSet();
        foreach(var h in (holdings??selected).Where(h=>h.Kind=="资产" && h.Site>0 && scopes.Contains(h.Scope))
            .DistinctBy(h=>h.Site).OrderBy(h=>h.SiteName).ThenBy(h=>h.Site))
            sites.Items.Add(new ComboBoxItem{Content=$"{h.SiteName} #{h.Site}",Tag=h.Site});
        sites.SelectedIndex=0;
        actions.Children.Add(sites);
        var transfer=new CheckBox{Content="采购模拟异地调拨",IsEnabled=false,Foreground=Foreground,Margin=new Thickness(6),VerticalAlignment=VerticalAlignment.Center};
        actions.Children.Add(transfer);
        var toggle=new Button{Content="查看调拨",IsEnabled=false,Padding=new Thickness(6)};
        actions.Children.Add(toggle);
        var shopping=new Button{Content="批量采购",Padding=new Thickness(8)};
        actions.Children.Add(shopping);
        var copy=new Button{Content="复制多买",Padding=new Thickness(8),IsEnabled=false};
        actions.Children.Add(copy);
        var haul=new Button{Content="运输估算",Padding=new Thickness(6),Visibility=Visibility.Collapsed};
        actions.Children.Add(haul);
        var status=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,MaxHeight=100,
            VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Background=Table.Background,Foreground=Table.Foreground,
            Padding=new Thickness(5),Margin=new Thickness(0,4,0,4)};
        DockPanel.SetDock(status,Dock.Bottom);
        panel.Children.Add(status);
        DataGrid GridOf(params (string Label,string Key,int Width)[] cols)
        {
            var grid=new DataGrid{AutoGenerateColumns=false,CanUserAddRows=false,CanUserDeleteRows=false,
                RowHeight=Table.RowHeight,Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,
                AlternatingRowBackground=Table.AlternatingRowBackground,HeadersVisibility=DataGridHeadersVisibility.Column,
                ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
            foreach(var (label,key,width) in cols)
                grid.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key),
                    IsReadOnly=key!="CountText"&&key!="FactorText"});
            return grid;
        }
        var input=GridOf(("蓝图","Blueprint.Name",230),("所属","Blueprint.Owner",150),("实例","Blueprint.Id",160),
            ("剩余","Blueprint.Remaining",100),("流程","CountText",100),("设施时间倍率","FactorText",150));
        panel.Children.Add(input);
        DockPanel.SetDock(input,Dock.Top);
        win.SizeChanged+=(_,_)=>{
            input.Height=Math.Clamp((win.ActualHeight-360)*.55,68,win.ActualHeight*.32+68);
            status.MaxHeight=Math.Clamp(win.ActualHeight*.15,54,110);
        };
        input.ItemsSource=selected.Select(h=>new ScheduleInput(h)).ToList();
        var output=GridOf(("角色","Pilot",180),("槽","Slot",55),("蓝图","Name",175),("实例","Id",150),
            ("流程","Runs",70),("开始","Start",115),("完成","Finish",115),("工时","Duration",115),("前置实例","Parents",180));
        var cart=GridOf(("材料","Name",215),("类型 ID","Id",90),("总需求","Needed",115),("库存抵扣","Stock",100),("计划抵扣","Planned",100),
            ("拟调入","Incoming",90),("需采购","Buy",115),("缓存均价","Reference",130),("采购金额 ISK","Purchase",170));
        foreach(var column in cart.Columns.OfType<DataGridTextColumn>().Skip(7))
            column.Binding=new Binding(column.Header.ToString()=="缓存均价"?"Reference":"Purchase"){StringFormat="N2",TargetNullValue="缺价"};
        var results=new Grid();
        var routes=GridOf(("所属方","Owner",210),("材料","Name",175),("类型 ID","Type",90),("来源","From",220),
            ("目的地 ID","Destination",150),("调拨数量","Quantity",115));
        routes.Visibility=Visibility.Collapsed;
        var pilots=GridOf(("角色","Pilot",190),("状态","Status",95),("空闲槽","Slots",90),("预计工时","Duration",140),("技能与限制","Reason",480));
        pilots.Visibility=Visibility.Collapsed;
        pilots.SelectionMode=DataGridSelectionMode.Single;
        string recommendation="";
        pilots.SelectionChanged+=(_,_)=>{
            if(pilots.Visibility!=Visibility.Visible)return;
            status.Text=recommendation;
            if(pilots.SelectedItem is PilotOption choice)
                status.Text+=Environment.NewLine+choice.Pilot+" · "+choice.Reason.Replace("、",Environment.NewLine);
            status.ScrollToHome();
        };
        results.Children.Add(pilots);
        results.Children.Add(routes);
        results.Children.Add(output);
        results.Children.Add(cart);
        cart.Visibility=Visibility.Collapsed;
        panel.Children.Add(results);
        void Clear()
        {
            pilots.Visibility=Visibility.Collapsed;
            pilots.ItemsSource=output.ItemsSource=cart.ItemsSource=routes.ItemsSource=null;
            haul.Visibility=routes.Visibility=Visibility.Collapsed;
            toggle.Content="查看调拨";
            copy.Content="复制多买";
            toggle.IsEnabled=false;
            copy.IsEnabled=false;
            status.Text="修改后请重新计算";
        }
        input.BeginningEdit+=(_,_)=>Clear();
        input.Sorting+=(_,_)=>Clear();
        linked.Click+=(_,_)=>Clear();
        void SiteChanged(object? sender,RoutedEventArgs e)
        {
            sites.IsEnabled=inventory.IsChecked==true;
            transfer.IsEnabled=sites.IsEnabled && sites.SelectedIndex>0;
            transfer.IsChecked=false;
            Clear();
        }
        inventory.Click+=SiteChanged;
        sites.SelectionChanged+=SiteChanged;
        transfer.Click+=(_,_)=>Clear();
        toggle.Click+=(_,_)=>{
            bool show=routes.Visibility!=Visibility.Visible;
            haul.Visibility=routes.Visibility=show?Visibility.Visible:Visibility.Collapsed;
            cart.Visibility=show?Visibility.Collapsed:Visibility.Visible;
            toggle.Content=show?"返回采购":"查看调拨";
            copy.IsEnabled=show || cart.Items.Cast<Material>().Any(m=>m.Buy>0);
            copy.Content=show?"复制全部调拨":"复制多买";
            routes.UnselectAll();
        };
        factor.TextChanged+=(_,_)=>Clear();
        routes.SelectionChanged+=(_,_)=>{
            if(routes.Visibility==Visibility.Visible)
                copy.Content=routes.SelectedItems.Count>0?$"复制选中调拨（{routes.SelectedItems.Count}）":"复制全部调拨";
        };
        IEnumerable<Transfer> SelectedMoves()=>routes.SelectedItems.Count>0?routes.SelectedItems.Cast<Transfer>():routes.Items.Cast<Transfer>();
        haul.Click+=(_,_)=>{
            var moves=SelectedMoves().ToArray();
            var ids=moves.Select(m=>m.Type).ToHashSet();
            var sizes=items.Where(i=>ids.Contains(i.Id)).ToDictionary(i=>i.Id,i=>i.Size);
            var body=new DockPanel{Margin=new Thickness(12)};
            var dialog=new Window{Owner=win,Title=$"运输估算 · {moves.Length} 条调拨",Content=body,
                Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14,
                Width=Math.Min(760,SystemParameters.WorkArea.Width),Height=Math.Min(520,SystemParameters.WorkArea.Height),
                WindowStartupLocation=WindowStartupLocation.CenterOwner};
            var fields=new WrapPanel();
            DockPanel.SetDock(fields,Dock.Top);
            body.Children.Add(fields);
            TextBox Field(string label,string value)
            {
                fields.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
                var box=new TextBox{Text=value,Width=115,Padding=new Thickness(5),Margin=new Thickness(6)};
                fields.Children.Add(box);
                return box;
            }
            var capacity=Field("货舱 m³",Cargo.Text);
            var rate=Field("运费 ISK/m³",Freight.Text);
            var outbound=Field("去程 ISK/趟","0");
            var inbound=Field("返程 ISK/趟","0");
            var returnLast=new CheckBox{Content="每条路线末趟也返回",Foreground=Foreground,Margin=new Thickness(6),VerticalAlignment=VerticalAlignment.Center};
            fields.Children.Add(returnLast);
            var hint=new TextBlock{Text="按所属方和路线分开装货，按单件体积降序依次装舱，趟数可能高于最优值。体积费与往返固定费累加，报价已含往返时请将固定费填 0。Ctrl+A、Ctrl+C 可复制。",TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,6,0,8)};
            DockPanel.SetDock(hint,Dock.Top);
            body.Children.Add(hint);
            var report=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
                Background=Table.Background,Foreground=Table.Foreground,Padding=new Thickness(8)};
            body.Children.Add(report);
            void Refresh()
            {
                static bool Read(TextBox box,out decimal value)=>decimal.TryParse(box.Text.Trim(),NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out value);
                if(!Read(capacity,out var limit)||!Read(rate,out var cost)||!Read(outbound,out var go)||
                    !Read(inbound,out var back)||limit<=0){report.Text="请填写正数货舱容量与非负运费。";return;}
                try{report.Text=Transfer.Checklist(moves,sizes,limit,cost,go,back,returnLast.IsChecked==true);}
                catch(OverflowException){report.Text="数值过大，请检查货舱和费率。";}
            }
            capacity.TextChanged+=(_,_)=>Refresh();
            rate.TextChanged+=(_,_)=>Refresh();
            outbound.TextChanged+=(_,_)=>Refresh();
            inbound.TextChanged+=(_,_)=>Refresh();
            returnLast.Click+=(_,_)=>Refresh();
            Refresh();
            dialog.ShowDialog();
        };
        copy.Click+=(_,_)=>{
            if(routes.Visibility!=Visibility.Visible){CopyShopping(cart,message=>status.Text=message);return;}
            var selectedMoves=SelectedMoves();
            try{Clipboard.SetText(Transfer.Checklist(selectedMoves));}
            catch(System.Runtime.InteropServices.ExternalException){status.Text="剪贴板正忙，请稍后重试。";}
        };
        input.SelectionChanged+=(_,_)=>{if(pilots.Visibility==Visibility.Visible)Clear();};
        recommend.Click+=async (_,_)=>{
            input.CommitEdit(DataGridEditingUnit.Cell,true);
            input.CommitEdit(DataGridEditingUnit.Row,true);
            Clear();
            if(input.SelectedItems.Count!=1 || input.SelectedItem is not ScheduleInput selectedJob)
            {status.Text="请在上表选中一张蓝图。";return;}
            actions.IsEnabled=input.IsEnabled=false;
            output.Visibility=cart.Visibility=Visibility.Collapsed;
            status.Text="正在核对角色技能和可用制造槽…";
            try
            {
                var job=selectedJob.Job();
                List<PilotOption> choices=[];
                var plan=await Task.Run(()=>Schedule.Build(file,[job],options:choices));
                pilots.ItemsSource=choices.OrderBy(x=>x.Duration==null).ThenBy(x=>x.Duration).ToList();
                pilots.Visibility=Visibility.Visible;
                recommendation=(plan.Count==0?"暂无可排程角色":$"推荐 {plan[0].Pilot} · {plan[0].Duration}")+
                    " · 单工单模拟，未核对材料和军团职位。选中角色可查看并复制详情。";
                status.Text=recommendation;
                pilots.SelectedIndex=0;
            }
            catch(Exception ex){status.Text=ex.Message;}
            finally{actions.IsEnabled=input.IsEnabled=true;}
        };
        button.Click+=async (_,_)=>await Calculate(false);
        shopping.Click+=async (_,_)=>await Calculate(true);
        async Task Calculate(bool procure)
        {
            input.CommitEdit(DataGridEditingUnit.Cell,true);
            input.CommitEdit(DataGridEditingUnit.Row,true);
            Clear();
            actions.IsEnabled=input.IsEnabled=false;
            output.Visibility=procure?Visibility.Collapsed:Visibility.Visible;
            cart.Visibility=procure?Visibility.Visible:Visibility.Collapsed;
            status.Text="正在检查技能、槽位及蓝图…";
            try
            {
                var jobs=input.Items.Cast<ScheduleInput>().Select(x=>x.Job()).ToList();
                bool dependencies=linked.IsChecked==true;
                bool deduct=inventory.IsChecked==true;
                long? site=deduct?((ComboBoxItem)sites.SelectedItem).Tag as long?:null;
                decimal multiplier=1;
                if((procure||dependencies)&&!decimal.TryParse(factor.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out multiplier))
                    throw new ArgumentException("请填写设施材料倍率，例如 0.98。");
                if(procure)
                {
                    status.Text="正在合并材料需求…";
                    List<Transfer>? moves=transfer.IsChecked==true?[]:null;
                    var rows=await Task.Run(()=>Materials.Shopping(file,jobs,multiplier,deduct,dependencies,site,moves));
                    routes.ItemsSource=moves;
                    toggle.IsEnabled=moves?.Count>0;
                    var total=Appraisal.Total(rows.Where(m=>m.Buy>0).Select(m=>m.Purchase).DefaultIfEmpty(0m));
                    cart.ItemsSource=rows;
                    copy.IsEnabled=rows.Any(m=>m.Buy>0);
                    status.Text=$"{jobs.Count} 张制造蓝图 · 需采购 {rows.Count(m=>m.Buy>0)} 种 · 旧库均价 "+
                        (total is decimal amount?$"{amount:N2} ISK":"缺价，金额不完整")+(dependencies?" · 已扣同所属方确定单产物":"")+(moves==null?"":$" · 拟调拨 {moves.Count} 项（含在用，请核实）")+" · 不含运费和安装费，未检查角色技能";
                    return;
                }
                var plan=await Task.Run(()=>Schedule.Build(file,jobs,dependencies,multiplier,deduct,site));
                output.ItemsSource=plan;
                status.Text=$"{plan.Count} 项 · 预计总历时 {plan.Max(x=>x.Finish)} · 结果仅供参考"+(dependencies?" · 已核对匹配工单供需，未计拟调入、外购与物流":"");
            }
            catch(Exception ex){status.Text=ex.Message;}
            finally{actions.IsEnabled=input.IsEnabled=true;}
        }
        return win;
    }
    internal sealed class ScheduleInput(Holding bp)
    {
        public Holding Blueprint=>bp;
        public string CountText{get;set;}="1";
        public string FactorText{get;set;}="1";
        internal Work Job()
        {
            if(!int.TryParse(CountText,out int n)||!decimal.TryParse(FactorText,System.Globalization.NumberStyles.AllowDecimalPoint,
                System.Globalization.CultureInfo.InvariantCulture,out decimal f))throw new ArgumentException("请填写整数流程和有效倍率，小数请用英文句点。");
            return new(bp,n,f);
        }
    }
}
