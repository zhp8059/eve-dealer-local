using System.Globalization;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;


namespace Dealer;

internal record Transfer(string Owner,string Name,int Type,string From,long Destination,long Quantity)
{
    internal static decimal Trips(IEnumerable<(decimal Size,long Quantity)> stacks,decimal capacity)
    {
        if(capacity<=0)throw new ArgumentException("货舱容量必须大于零。");
        decimal trips=0,free=0;
        foreach(var (size,quantity) in stacks.OrderByDescending(s=>s.Size))
        {
            if(quantity<=0 || size<=0 || size>capacity)throw new ArgumentException("请检查物品数量、体积与货舱。");
            decimal remaining=quantity;
            decimal take=Math.Min(remaining,decimal.Floor(free/size));
            remaining-=take;
            free-=take*size;
            if(remaining==0)continue;
            decimal perTrip=decimal.Floor(capacity/size);
            decimal extra=decimal.Ceiling(remaining/perTrip);
            trips+=extra;
            free=capacity-(remaining-(extra-1)*perTrip)*size;
        }
        return trips;
    }

    internal static string Checklist(IEnumerable<Transfer> rows,Dictionary<int,decimal>? sizes=null,decimal capacity=0,decimal rate=0,
        decimal outbound=0,decimal inbound=0,bool returnLast=false)
    {
        if(sizes!=null && (capacity<=0 || rate<0 || outbound<0 || inbound<0))throw new ArgumentException("货舱须大于零，运费不能为负。");
        decimal volume=0,trips=0,returns=0;
        string Estimate(decimal space,decimal count,decimal back)
        {
            decimal byVolume=space*rate,goFee=count*outbound,backFee=back*inbound;
            return $"{space:N3} m³ · {count:N0} 趟 · 运费 {byVolume+goFee+backFee:N2} ISK"+
                $" · 体积费 {byVolume:N2} + 去程固定费 {goFee:N2} + 返程 {back:N0} 趟 {backFee:N2}";
        }
        bool complete=true;
        var lines=new List<string>();
        foreach(var route in rows.GroupBy(x=>(x.Owner,x.From,x.Destination)))
        {
            if(lines.Count>0)lines.Add("");
            lines.Add($"{route.Key.Owner} · {route.Key.From} → #{route.Key.Destination}");
            if(sizes!=null)
            {
                var invalid=route.FirstOrDefault(x=>sizes.GetValueOrDefault(x.Type)<=0 || sizes[x.Type]>capacity);
                if(invalid!=null)
                {
                    complete=false;
                    lines.Add(invalid.Name+(sizes.GetValueOrDefault(invalid.Type)<=0?" 缺少体积":" 单件超出货舱")+"，此路线无法估算");
                }
                else
                {
                    decimal space=route.Sum(x=>sizes[x.Type]*x.Quantity);
                    decimal count=Trips(route.Select(x=>(sizes[x.Type],x.Quantity)),capacity);
                    volume+=space;
                    trips+=count;
                    decimal back=returnLast?count:count-1;
                    returns+=back;
                    lines.Add(Estimate(space,count,back));
                }
            }
            foreach(var item in route.OrderBy(x=>x.Name).ThenBy(x=>x.Type))
                lines.Add($"{item.Name} × {item.Quantity}  [类型 {item.Type}]");
        }
        if(sizes!=null)lines.Insert(0,complete
            ?"合计 "+Estimate(volume,trips,returns)
            :"部分路线无法估算，暂不汇总。");
        return string.Join(Environment.NewLine,lines);
    }
}

internal record LibraryEntry(int Id,string Name,int Me,int Te,int Runs,string Source,string Note)
{
    public override string ToString()=>$"{Name} #{Id} · {Source} · ME {Me} / TE {Te} · 流程 {(Runs==-1?"不限":Runs.ToString())} · {Note}";

    internal void Check(int count)
    {
        if(Me is <0 or >10 || Te is <0 or >20 || Runs< -1)throw new ArgumentException("ME 须为 0–10，TE 须为 0–20，流程须至少为 -1。");
        if(Runs>=0 && count>Runs)throw new ArgumentException($"档案剩余 {Runs} 流程，无法安排 {count} 流程。");
    }

    internal static List<LibraryEntry> Read(string file)
    {
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name='my_blueprints'";
        if(cmd.ExecuteScalar()==null)return [];
        cmd.CommandText="""
            SELECT b.blueprint_type_id,coalesce(t.name,t.name_en,'未知蓝图'),b.material_efficiency,
                   b.time_efficiency,b.runs,coalesce(b.source,'manual'),coalesce(b.note,'')
            FROM my_blueprints b LEFT JOIN types t ON t.type_id=b.blueprint_type_id
            ORDER BY 2,1
            """;
        using var r=cmd.ExecuteReader();
        List<LibraryEntry> rows=[];
        while(r.Read())rows.Add(new(r.GetInt32(0),r.GetString(1),r.GetInt32(2),r.GetInt32(3),r.GetInt32(4),
            r.GetString(5)=="manual"?"手工":"导入档案",r.GetString(6)));
        return rows;
    }
}

internal record Material(int Id,string Name,long Base,long Needed,decimal? Reference,long Stock=0)
{
    public long Planned {get;init;}
    public long Incoming {get;init;}
    public long Buy=>Needed-Stock-Planned-Incoming;
    public decimal? Purchase=>Buy==0?0:Reference*Buy;
    public decimal? Value=>Reference*Needed;
}

internal record Batch(List<Material> Rows,string Product,long Output,string Source="旧库缓存均价")
{
    internal int ProductId {get;init;}
    internal string Estimate(decimal? sale,decimal fees,decimal installation,decimal freight)
    {
        string summary=Source+" · "+Materials.Summary(Rows);
        if(Output<=0)return summary+" · 无唯一确定产物，仅计算材料。";
        string title=$"{Product} × {Output:N0} · {summary}";
        if(Rows.Any(x=>x.Reference==null)) return title;
        decimal stock=Rows.Sum(m=>m.Stock*m.Reference!.Value);
        decimal cost=Rows.Sum(m=>m.Value!.Value)+installation+freight;
        decimal keep=1-fees/100;
        title+=$"\n生产前现金 {cost-stock:N2} · 库存机会成本 {stock:N2} · 销售前总成本 {cost:N2} · 保本单价 {cost/Output/keep:N2} ISK";
        if(sale==null)return title+" · 填写售价计算利润";
        decimal revenue=sale.Value*Output;
        decimal net=revenue*keep-cost;
        return title+$"\n销售费用 {revenue*(1-keep):N2} · 预计净利润 {net:N2} · 单件 {net/Output:N2} ISK · 利润率 {net/revenue:P2} · 回报率 {net/cost:P2}";
    }
}

internal static partial class Materials
{
    internal static string Summary(List<Material> rows)
    {
        int missing=rows.Count(m=>m.Reference==null);
        return missing>0?$"{missing} 种材料缺价，无法估算总额。":$"缓存均价参考总额 {rows.Sum(m=>m.Value):N2} ISK · 不含税费、安装及运输";
    }
    internal static long Quantity(long units,int runs,int me,decimal factor,bool reaction)
    {
        if(units<=0 || runs<=0 || me is <0 or >10 || factor is <=0 or >10)
            throw new ArgumentException("流程必须为正整数，ME 为 0 到 10，设施倍率须大于 0 且不超过 10。");
        return Math.Max(runs,checked((long)decimal.Ceiling((decimal)units*runs*(reaction?1m:1m-me/100m)*factor)));
    }

    internal static Batch Read(string file,int blueprint,int runs,int me,decimal factor,bool reaction,Holding? instance,bool useStock=false,string? priceFile=null)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        bool independent=file==Sync.StaticFile || priceFile!=null;
        return Recipe(tx,file,blueprint,runs,me,factor,reaction,instance,useStock,independent,
            independent?PublicPrices.Read(priceFile??Sync.PriceFile):null);
    }

    internal static Dictionary<int,long> StockAt(Microsoft.Data.Sqlite.SqliteTransaction tx,string scope,long? site)
    {
        using var cmd=tx.Connection!.CreateCommand();
        cmd.Transaction=tx;
        cmd.Parameters.AddWithValue("$owner",scope);
        cmd.CommandText="SELECT type_id,sum(quantity) FROM assets WHERE scope=$owner AND quantity>0 GROUP BY type_id";
        if(site.HasValue)
        {
            if(site<=0)throw new ArgumentException("地点 ID 必须为正数。");
            cmd.Parameters.AddWithValue("$site",site.Value);
            cmd.CommandText="""
                WITH RECURSIVE locations(id) AS (
                    SELECT $site UNION
                    SELECT a.item_id FROM assets a JOIN locations l ON a.location_id=l.id WHERE a.scope=$owner
                )
                SELECT type_id,sum(quantity) FROM assets WHERE scope=$owner AND quantity>0
                AND location_id IN (SELECT id FROM locations) GROUP BY type_id
                """;
        }
        Dictionary<int,long> stock=[];
        using var r=cmd.ExecuteReader();
        while(r.Read())stock[r.GetInt32(0)]=r.GetInt64(1);
        return stock;
    }

    internal static List<Material> Shopping(string file,IEnumerable<Work> jobs,decimal factor,bool useStock,bool useOutput=false,long? site=null,List<Transfer>? transfers=null)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        Dictionary<string,Dictionary<int,long>> byOwner=[];
        Dictionary<(string Scope,int Id),Material> needs=[];
        Dictionary<(string Scope,int Id),long> supply=[];
        Dictionary<(string Scope,int Id),HashSet<int>> inputs=[];
        HashSet<(string,long)> seen=[];
        foreach(var (bp,runs,_) in jobs)
        {
            if(!seen.Add((bp.Scope,bp.Id)))throw new ArgumentException("同一蓝图实例请合并流程后计算。");
            if(bp.Me is not int me)throw new ArgumentException(bp.Name+" 缺少 ME。");
            var batch=Recipe(tx,file,bp.Type,runs,me,factor,false,bp,false,false,null);
            if(useOutput && batch.Output>0)
            {
                var product=(bp.Scope,batch.ProductId);
                supply[product]=checked(supply.GetValueOrDefault(product)+batch.Output);
                if(!inputs.TryGetValue(product,out var materials))inputs[product]=materials=[];
                materials.UnionWith(batch.Rows.Select(m=>m.Id));
            }
            foreach(var row in batch.Rows)
            {
                var key=(bp.Scope,row.Id);
                if(!needs.TryGetValue(key,out var previous))needs[key]=row;
                else needs[key]=row with {Needed=checked(previous.Needed+row.Needed),Stock=0};
            }
        }
        if(useStock)
            foreach(var key in needs.Keys.ToArray())
            {
                if(!byOwner.TryGetValue(key.Scope,out var stock))byOwner[key.Scope]=stock=StockAt(tx,key.Scope,site);
                var row=needs[key];
                needs[key]=row with {Stock=Math.Min(row.Needed,stock.GetValueOrDefault(key.Id))};
            }
        while(inputs.Count>0)
        {
            var ready=inputs.Keys.Where(k=>!inputs[k].Any(id=>inputs.ContainsKey((k.Scope,id)))).ToArray();
            if(ready.Length==0)throw new InvalidOperationException("计划产出存在循环依赖，请调整工单或关闭计划抵扣。");
            foreach(var key in ready)
            {
                inputs.Remove(key);
                if(needs.TryGetValue(key,out var row))
                    needs[key]=row with {Planned=Math.Min(row.Buy,supply[key])};
            }
        }
        if(transfers!=null)
        {
            if(!useStock || site is not >0)throw new ArgumentException("调拨模拟需要指定库存目的地。");
            var sources=Holding.Read(tx).Where(h=>h.Kind=="资产" && h.Qty>0 && h.Site>0 && h.Site!=site &&
                needs.ContainsKey((h.Scope,h.Type)))
                .GroupBy(h=>(h.Scope,h.Type,h.Site))
                .Select(g=>(Asset:g.First(),Available:g.Sum(h=>h.Qty)))
                .OrderByDescending(x=>x.Available).ThenBy(x=>x.Asset.Site);
            foreach(var (asset,available) in sources)
            {
                var key=(asset.Scope,asset.Type);
                var row=needs[key];
                long take=Math.Min(row.Buy,available);
                if(take==0)continue;
                transfers.Add(new($"{asset.Owner} · {asset.Scope}",row.Name,row.Id,
                    $"{asset.SiteName} #{asset.Site}",site.Value,take));
                needs[key]=row with {Incoming=row.Incoming+take};
            }
        }
        return needs.Values.GroupBy(m=>m.Id).Select(g=>g.First() with
            {Base=0,Needed=g.Sum(m=>m.Needed),Stock=g.Sum(m=>m.Stock),Planned=g.Sum(m=>m.Planned),Incoming=g.Sum(m=>m.Incoming)}).OrderBy(m=>m.Id).ToList();
    }

    static Batch Recipe(Microsoft.Data.Sqlite.SqliteTransaction tx,string file,int blueprint,int runs,int me,
        decimal factor,bool reaction,Holding? instance,bool useStock,bool independent,PublicPrices? prices)
    {
        using var cmd=tx.Connection!.CreateCommand();
        cmd.Transaction=tx;
        cmd.Parameters.AddWithValue("$id",blueprint);
        if(instance!=null)
        {
            cmd.Parameters.AddWithValue("$owner",instance.Scope);
            cmd.Parameters.AddWithValue("$item",instance.Id);
            cmd.CommandText="""
                SELECT quantity,runs,material_efficiency,EXISTS(
                  SELECT 1 FROM industry_jobs WHERE scope=$owner AND blueprint_id=$item AND status IN ('active','paused','ready'))
                FROM blueprints WHERE scope=$owner AND item_id=$item AND type_id=$id
                """;
            using var r=cmd.ExecuteReader();
            if(!r.Read()||r.IsDBNull(2)||r.GetInt32(2)!=me) throw new InvalidOperationException("蓝图已变更，请重新打开库存。");
            if(r.GetBoolean(3)) throw new InvalidOperationException("这张蓝图尚有未交付项目。");
            long qty=r.IsDBNull(0)?0:r.GetInt64(0);
            int left=r.IsDBNull(1)?-1:r.GetInt32(1);
            if(qty==-2||left>=0)
            {
                if(left<runs) throw new InvalidOperationException("拷贝剩余流程不足或未知。");
            }
            else if(qty!=-1&&qty<=0) throw new InvalidOperationException("无法判断蓝图类型。");
        }
        cmd.Parameters.AddWithValue("$activity",reaction?"reaction":"manufacturing");
        cmd.CommandText="""
            SELECT m.material_type_id,coalesce(t.name,t.name_en,cast(m.material_type_id as text)),m.quantity,p.average_price
            FROM activity_materials m LEFT JOIN types t ON t.type_id=m.material_type_id
            LEFT JOIN prices p ON p.type_id=m.material_type_id
            WHERE m.blueprint_type_id=$id AND m.activity=$activity ORDER BY m.material_type_id
            """;
        string recipe=cmd.CommandText;
        cmd.CommandText="""
            SELECT coalesce(t.name,t.name_en,cast(p.product_type_id AS TEXT)),p.quantity,coalesce(p.probability,1),p.product_type_id
            FROM activity_products p LEFT JOIN types t ON t.type_id=p.product_type_id
            WHERE p.blueprint_type_id=$id AND p.activity=$activity
            """;
        int productId=0;
        string product="";
        long output=0;
        using(var r=cmd.ExecuteReader())
        {
            if(r.Read() && r.GetDouble(2)==1)
            {
                productId=r.GetInt32(3);
                product=r.GetString(0);
                output=checked(r.GetInt64(1)*runs);
                if(r.Read())output=0;
            }
        }
        Dictionary<int,long> stock=[];
        if(useStock && instance!=null)
        {
            cmd.CommandText="""
                SELECT type_id,sum(quantity) FROM assets WHERE scope=$owner AND quantity>0
                AND type_id IN (SELECT material_type_id FROM activity_materials WHERE blueprint_type_id=$id AND activity=$activity)
                GROUP BY type_id
                """;
            using var r=cmd.ExecuteReader();
            while(r.Read())stock[r.GetInt32(0)]=r.GetInt64(1);
        }
        cmd.CommandText=recipe;
        using var reader=cmd.ExecuteReader();
        List<Material> rows=[];
        while(reader.Read())
        {
            long units=reader.GetInt64(2);
            decimal? price=reader.IsDBNull(3)?null:(decimal)reader.GetDouble(3);
            int id=reader.GetInt32(0);
            if(independent)price=prices?.Values.GetValueOrDefault(id);
            long needed=Quantity(units,runs,me,factor,reaction);
            rows.Add(new(id,reader.GetString(1),units,needed,price>0?price:null,Math.Min(needed,stock.GetValueOrDefault(id))));
        }
        if(rows.Count==0) throw new ArgumentException("无对应材料配方，请检查蓝图类型 ID 和活动。");
        return new(rows,product,output,independent?(prices?.Note??"暂无全服均价，请同步当前路线"):"旧库缓存均价"){ProductId=productId};
    }
}

public partial class Shell
{
    static void CopyShopping(DataGrid grid,Action<string> error)
    {
        try{Clipboard.SetText(string.Join(Environment.NewLine,grid.Items.Cast<Material>().Where(m=>m.Buy>0).Select(m=>$"{m.Name} {m.Buy}")));}
        catch(System.Runtime.InteropServices.ExternalException){error("剪贴板正忙，请稍后重试。");}
    }

    async void ShowMaterials(object sender,RoutedEventArgs e)
    {
        var file=legacyFile??(File.Exists(Sync.StaticFile)?Sync.StaticFile:ChooseLegacy());
        if(file==null)return;
        try
        {
            if(file!=legacyFile && file!=Sync.StaticFile)
            {
                await Task.Run(()=>{using var db=Data.Open(file);using var cmd=db.CreateCommand();
                    cmd.CommandText="SELECT 1 FROM activity_materials LIMIT 1";
                    if(cmd.ExecuteScalar()==null)throw new InvalidDataException("缺少配方，请在原版导入 SDE。");});
                RememberLegacy(file);
            }
            if(IsVisible)MaterialWindow(this,file,null).ShowDialog();
        }
        catch(Exception ex){MessageBox.Show(this,ex.Message,"无法打开配方库");}
    }

    internal Window MaterialWindow(Window owner,string file,Holding? instance,string? libraryPath=null)
    {
        var panel=new DockPanel{Margin=new Thickness(16)};
        var win=new Window{Owner=owner,Title="工业材料计算 · "+(instance?.Name??"配方模拟"),
            WindowStartupLocation=WindowStartupLocation.CenterOwner,Width=Math.Min(940,SystemParameters.WorkArea.Width),
            Height=Math.Min(600,SystemParameters.WorkArea.Height),Background=Background,Foreground=Foreground,FontFamily=FontFamily,FontSize=14,Content=panel};
        var inputs=new WrapPanel();
        DockPanel.SetDock(inputs,Dock.Top);
        panel.Children.Add(inputs);
        var result=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,10,0,10)};
        DockPanel.SetDock(result,Dock.Top);
        panel.Children.Add(result);
        var grid=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,Background=Table.Background,Foreground=Table.Foreground,
            RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,HeadersVisibility=DataGridHeadersVisibility.Column,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader)),RowHeight=Table.RowHeight};
        foreach(var (label,key,width) in new[]{("材料","Name",250),("单流程基数","Base",130),("总需求","Needed",105),("抵扣","Stock",96),("需采购","Buy",100),
            ("缓存均价","Reference",150),("参考金额 ISK","Value",180)})
            grid.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key){TargetNullValue="缺价",StringFormat=key is "Value" or "Reference"?"N2":null}});
        panel.Children.Add(grid);
        var copy=new Button{Content="复制多买",IsEnabled=false,Padding=new Thickness(8)};
        int revision=0;
        void Clear()
        {
            revision++;
            copy.IsEnabled=false;
            grid.ItemsSource=null;
            result.Text="按整批向上取整，每流程至少 1 件。反应不计 ME。均价仅供参考，不含安装费和税费。";
        }
        TextBox Field(string label,string value,bool locked=false)
        {
            inputs.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
            var field=new TextBox{Text=value,IsReadOnly=locked,Width=85,Padding=new Thickness(6),Margin=new Thickness(5)};
            field.TextChanged+=(_,_)=>Clear();
            inputs.Children.Add(field);
            return field;
        }
        var id=Field("蓝图类型 ID",instance?.Type.ToString()??(Table.SelectedItem as Item)?.Id.ToString()??"",instance!=null);
        var runs=Field("流程","1");
        var me=Field("ME",instance?.Me?.ToString()??"0",instance!=null);
        var factor=Field("设施倍率","1");
        var mode=new ComboBox{ItemsSource=new[]{"制造","反应"},SelectedIndex=0,Width=78,Margin=new Thickness(5)};
        mode.SelectionChanged+=(_,_)=>Clear();
        inputs.Children.Add(mode);
        var sale=Field("成品单价","");
        var fees=Field("销售总费率 %","0");
        var install=Field("整批安装费","0");
        var freight=Field("整批运费","0");
        var inventory=new CheckBox{Content="抵扣该所属方全地点库存（含在用物品）",IsEnabled=instance!=null,
            Foreground=Foreground,VerticalAlignment=VerticalAlignment.Center};
        inventory.Click+=(_,_)=>Clear();
        inputs.Children.Add(inventory);
        var calculate=new Button{Content="计算",Padding=new Thickness(8),Margin=new Thickness(5)};
        inputs.Children.Add(calculate);
        inputs.Children.Add(copy);
        var compare=new Button{Content="多层自产对比",Padding=new Thickness(8)};
        inputs.Children.Add(compare);
        var research=new Button{Content="研究工时与费用",Padding=new Thickness(8),Margin=new Thickness(4)};
        inputs.Children.Add(research);
        var invent=new Button{Content="发明对比",Padding=new Thickness(8)};
        inputs.Children.Add(invent);
        invent.Click+=async (_,_)=>{
            if(!int.TryParse(id.Text,out int type)||type<=0){result.Text="请输入来源蓝图类型 ID。";return;}
            int current=revision;
            invent.IsEnabled=false;
            try
            {
                var data=await Task.Run(()=>Invention.Read(file,type));
                if(win.IsVisible && current==revision)InventionWindow(win,data,file==Sync.StaticFile?legacyFile:file).ShowDialog();
            }
            catch(Exception ex){if(current==revision)result.Text=ex.Message;}
            finally{invent.IsEnabled=true;}
        };
        var library=new ComboBox{Width=250,Margin=new Thickness(4),VerticalAlignment=VerticalAlignment.Center,
            IsTextSearchEnabled=true};
        if(instance==null)
        {
            libraryPath??=Path.Combine(Sync.Root,"blueprints.json");
            var manage=new Button{Content="新增档案",Padding=new Thickness(6),IsEnabled=false};
            inputs.Children.Add(manage);
            TextSearch.SetTextPath(library,"Name");
            library.Items.Add("正在加载蓝图档案");
            library.SelectedIndex=0;
            inputs.Children.Add(library);
            List<LibraryEntry> legacy=[];
            void Bind(List<LibraryEntry> local,int? selected)
            {
                library.SelectionChanged-=SelectEntry;
                library.Items.Clear();
                library.Items.Add($"自由模拟 · 本地 {local.Count} · 旧库 {legacy.Count}");
                foreach(var entry in local.Concat(legacy))library.Items.Add(entry);
                library.SelectedIndex=selected==null?0:local.FindIndex(x=>x.Id==selected)+1;
                library.SelectionChanged+=SelectEntry;
            }
            win.Loaded+=async (_,_)=>{
                List<LibraryEntry> local=[];
                bool writable=false;
                try{local=await Task.Run(()=>ManualLibrary.Read(libraryPath));writable=true;}
                catch(Exception ex){result.Text="本地档案读取失败，已禁止覆盖 · "+ex.Message;}
                if(file!=Sync.StaticFile)
                    try{legacy=await Task.Run(()=>LibraryEntry.Read(file));}
                    catch(Exception ex){result.Text="旧库档案读取失败 · "+ex.Message;}
                if(win.IsVisible){Bind(local,null);manage.IsEnabled=writable;}
            };
            manage.Click+=(_,_)=>{
                int.TryParse(id.Text,out int type);
                int.TryParse(me.Text,out int efficiency);
                var seed=library.SelectedItem as LibraryEntry??new LibraryEntry(type,"",efficiency,0,-1,"","");
                LibraryEditor(win,libraryPath,file,seed,(local,selected)=>{
                    Bind(local,selected);
                    ApplyEntry();
                }).ShowDialog();
            };
            void SelectEntry(object sender,SelectionChangedEventArgs args)=>ApplyEntry();
            void ApplyEntry()
            {
                Clear();
                var entry=library.SelectedItem as LibraryEntry;
                manage.Content=entry?.Source=="本地"?"编辑档案":entry==null?"新增档案":"另存本地";
                id.IsReadOnly=me.IsReadOnly=entry!=null;
                library.ToolTip=entry?.ToString()??"选择旧版手工或导入档案，仅供模拟";
                if(entry==null)return;
                id.Text=entry.Id.ToString();
                me.Text=entry.Me.ToString();
                runs.Text="1";
                mode.SelectedIndex=0;
                result.Text=entry+" · 仅供模拟，不代表持有实物。";
            }
        }
        Clear();
        research.Click+=async (_,_)=>{
            if(instance!=null && instance.Kind!="原图 BPO"){result.Text="只有原图可研究。";return;}
            if(!int.TryParse(id.Text,out var type)||type<=0||!int.TryParse(me.Text,out var currentMe)||currentMe is <0 or >10)
            {result.Text="请填写蓝图类型 ID 和 0 至 10 的 ME。";return;}
            int currentTe=instance?.Te??(library.SelectedItem as LibraryEntry)?.Te??0;
            int originalRevision=revision;
            research.IsEnabled=false;
            try
            {
                var data=await Task.Run(()=>Research.Read(file,type));
                if(win.IsVisible && revision==originalRevision)ResearchWindow(win,type,data,currentMe,currentTe).ShowDialog();
            }
            catch(Exception ex){if(revision==originalRevision)result.Text=ex.Message;}
            finally{research.IsEnabled=true;}
        };
        compare.Click+=async (_,_)=>await Run(true);
        calculate.Click+=async (_,_)=>await Run(false);
        async Task Run(bool expand)
        {
            Clear();
            int current=revision;
            if(!int.TryParse(id.Text,out int type)||type<=0||!int.TryParse(runs.Text,out int count)||count<1||
               !int.TryParse(me.Text,out int efficiency)||!decimal.TryParse(factor.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var multiplier))
            {result.Text="请检查蓝图类型 ID、流程、ME 和倍率。";return;}
            if(library.SelectedItem is LibraryEntry entry)
            {
                try{entry.Check(count);}
                catch(ArgumentException ex){result.Text=ex.Message;return;}
            }
            bool reaction=mode.SelectedIndex==1;
            if(!Money(install,out var installation)||!Money(freight,out var transport))
            {result.Text="安装费和运费必须是非负数。";return;}
            if(expand)
            {
                bool deduct=inventory.IsChecked==true;
                compare.IsEnabled=calculate.IsEnabled=false;
                result.Text="正在合并各层材料需求…";
                try
                {
                    var chain=await Task.Run(()=>Materials.Expand(file,type,count,efficiency,multiplier,reaction,instance,useStock:deduct));
                    if(current==revision && win.IsVisible)
                    {
                        result.Text="多层对比含所填安装费和运费。单层利润请点击计算。";
                        ChainWindow(win,chain,installation,transport).ShowDialog();
                    }
                }
                catch(Exception ex){if(current==revision)result.Text=ex.Message;}
                finally{compare.IsEnabled=calculate.IsEnabled=true;}
                return;
            }
            static bool Money(TextBox box,out decimal n)=>decimal.TryParse(box.Text.Trim(),NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out n)&&n>=0;
            decimal price=0;
            bool quoted=!string.IsNullOrWhiteSpace(sale.Text);
            if((quoted&&(!Money(sale,out price)||price==0))||!Money(fees,out var rate)||rate>=100)
            {result.Text="单价可留空，输入时须大于零。费用不能为负，费率须小于 100%。";return;}
            bool useStock=inventory.IsChecked==true;
            compare.IsEnabled=calculate.IsEnabled=false;
            try
            {
                var batch=await Task.Run(()=>Materials.Read(file,type,count,efficiency,multiplier,reaction,instance,useStock));
                if(current!=revision)return;
                result.Text=batch.Estimate(quoted?price:null,rate,installation,transport);
                grid.ItemsSource=batch.Rows;
                copy.IsEnabled=batch.Rows.Any(m=>m.Buy>0);
            }
            catch(Exception ex){if(current==revision)result.Text=ex.Message;}
            finally{compare.IsEnabled=calculate.IsEnabled=true;}
        }
        copy.Click+=(_,_)=>CopyShopping(grid,message=>result.Text=message);
        return win;
    }
}
