using System.Globalization;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record Valuation(string Name,long? Qty,decimal? Space,decimal? Purchase,decimal? Sale,string Note,string Output="");

internal record Appraisal(List<Valuation> Rows,string Source,decimal? Refined=null)
{
    internal static decimal? Total(IEnumerable<decimal?> amounts)
    {
        decimal? sum=null;
        foreach(var value in amounts)
        {
            if(value==null)return null;
            sum=(sum??0)+value;
        }
        return sum;
    }

    internal static Dictionary<int,long> Refine(string file,Dictionary<int,long> quantities,decimal yieldPercent,
        Dictionary<int,string> details,CancellationToken stop)
    {
        if(yieldPercent<=0||yieldPercent>100)throw new ArgumentException("实际产率应大于 0 且不超过 100%。");
        Dictionary<int,long> output=[];
        void Add(int id,long n)
        {
            if(n>0)output[id]=checked(output.GetValueOrDefault(id)+n);
        }
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name='type_materials'";
        if(cmd.ExecuteScalar()==null)throw new InvalidOperationException("请先重新导入 SDE 以补齐精炼配方。");
        HashSet<int> random=[];
        cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name='random_refining'";
        if(cmd.ExecuteScalar()!=null)
        {
            cmd.CommandText="SELECT type_id FROM random_refining";
            using var randomRows=cmd.ExecuteReader();
            while(randomRows.Read())random.Add(randomRows.GetInt32(0));
        }
        cmd.CommandText="""
            SELECT t.portion_size,m.material_type_id,m.quantity,coalesce(p.name,p.name_en,cast(m.material_type_id AS TEXT))
            FROM type_materials m JOIN types t ON t.type_id=m.type_id
            LEFT JOIN types p ON p.type_id=m.material_type_id WHERE m.type_id=$id
            """;
        var key=cmd.Parameters.Add("$id",Microsoft.Data.Sqlite.SqliteType.Integer);
        foreach(var (id,count) in quantities)
        {
            stop.ThrowIfCancellationRequested();
            key.Value=id;
            using var reader=cmd.ExecuteReader();
            long left=count;
            List<string> products=[];
            while(reader.Read())
            {
                long size=reader.GetInt64(0);
                if(size<=0)throw new InvalidOperationException("精炼份量无效");
                left=count%size;
                if(count<size)break;
                long amount=checked((long)decimal.Floor(reader.GetInt64(2)*yieldPercent/100)*(count/size));
                Add(reader.GetInt32(1),amount);
                products.Add($"{reader.GetString(3)} × {amount:N0}");
            }
            Add(id,left);
            if(random.Contains(id))products.Add("随机产出");
            if(left>0)products.Add($"原物保留 × {left:N0}");
            details[id]=string.Join("，",products);
        }
        return output;
    }

    internal static Appraisal Calculate(Item[] items,string text,string? file,int origin,int destination,CancellationToken stop,
        string? recipes=null,decimal? yieldPercent=null)
    {
        static string Normalize(string name)=>string.Join(" ",name.Trim().TrimEnd('*').Split((char[]?)null,StringSplitOptions.RemoveEmptyEntries));
        Dictionary<string,Item?> names=new(StringComparer.OrdinalIgnoreCase);
        var ids=items.ToDictionary(x=>x.Id);
        foreach(var item in items)
        {
            foreach(var raw in new[]{item.Name,item.English})
            {
                var key=Normalize(raw);
                if(key.Length==0)continue;
                if(names.TryGetValue(key,out var existing)&&existing?.Id!=item.Id)names[key]=null;
                else names[key]=item;
            }
        }
        Dictionary<int,long> quantities=[];
        List<Valuation> rows=[];
        var simple=new Regex(@"^(.+?)(?:\s+|[xX×])\s*([0-9,]+)$",RegexOptions.NonBacktracking);
        int line=0;
        foreach(string raw in text.Split('\n'))
        {
            stop.ThrowIfCancellationRequested();
            line++;
            string input=raw.TrimStart('\uFEFF').Trim(' ','\r');
            if(string.IsNullOrWhiteSpace(input))continue;
            string[] fields=input.Split('\t');
            string name=fields[0],quantity="";
            if(fields.Length>=2)quantity=fields[1].Trim();
            else if(simple.Match(input) is {Success:true} m)
            {
                name=m.Groups[1].Value;
                quantity=m.Groups[2].Value;
            }
            name=Normalize(name);
            if(!Regex.IsMatch(quantity,@"^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$")||
                !long.TryParse(quantity.Replace(",",""),NumberStyles.None,CultureInfo.InvariantCulture,out long n)||n<=0)
            {
                rows.Add(new(input,null,null,null,null,$"第 {line} 行 · 请输入正整数数量"));
                continue;
            }
            Item? found;
            bool known=int.TryParse(name,out var id)?ids.TryGetValue(id,out found):names.TryGetValue(name,out found);
            if(found==null)
            {
                rows.Add(new(name,n,null,null,null,$"第 {line} 行 · "+(known?"重名，请改用类型 ID":"未识别物品")));
                continue;
            }
            quantities[found.Id]=checked(quantities.GetValueOrDefault(found.Id)+n);
        }
        if(rows.Count+quantities.Count==0)throw new ArgumentException("请粘贴物品清单。");
        Dictionary<int,decimal> Quote(Dictionary<int,long> basket,int region,bool buy,out string stamp)
        {
            Dictionary<int,decimal> costs=[];
            stamp="无完整快照";
            if(file==null||basket.Count==0)return costs;
            using var db=Data.Open(file);
            using var tx=db.BeginTransaction(deferred:true);
            using var cmd=db.CreateCommand();
            cmd.Transaction=tx;
            cmd.Parameters.AddWithValue("$region",region);
            cmd.CommandText="SELECT stamp FROM hub_sync WHERE region=$region AND orders>0 AND orders=(SELECT count(*) FROM hub_orders WHERE region=$region)";
            if(cmd.ExecuteScalar() is not long time)return costs;
            var age=DateTimeOffset.UtcNow.ToUnixTimeSeconds()-time;
            stamp=DateTimeOffset.FromUnixTimeSeconds(time).ToLocalTime().ToString("yyyy-MM-dd HH:mm")+
                (age<0?" 时间异常":age>900?" 已过期":"");
            cmd.CommandText=$"""
                SELECT price,qty,minimum FROM hub_orders WHERE region=$region AND buy={(buy?1:0)} AND type_id=$id
                ORDER BY price {(buy?"DESC":"ASC")},minimum
                """;
            var key=cmd.Parameters.Add("$id",Microsoft.Data.Sqlite.SqliteType.Integer);
            foreach(var (id,requested) in basket)
            {
                stop.ThrowIfCancellationRequested();
                key.Value=id;
                using var r=cmd.ExecuteReader();
                decimal amount=0;
                long left=requested;
                while(left>0&&r.Read())
                {
                    decimal price=(decimal)r.GetDouble(0);
                    long available=r.GetInt64(1),minimum=r.GetInt64(2);
                    if(price<=0||available<=0||minimum<=0)throw new InvalidOperationException("订单数据异常，请重新同步。");
                    long take=Math.Min(left,available);
                    if(take<Math.Min(available,minimum))continue;
                    amount+=price*take;
                    left-=take;
                }
                if(left==0)costs[id]=amount;
            }
            return costs;
        }
        var asks=Quote(quantities,origin,false,out var a);
        var bids=Quote(quantities,destination,true,out var b);
        Dictionary<int,string> details=[];
        decimal? refined=null;
        if(yieldPercent is decimal rate)
        {
            if(recipes==null)throw new InvalidOperationException("请先导入 SDE 或打开旧版数据库。");
            var output=Refine(recipes,quantities,rate,details,stop);
            var sale=Quote(output,destination,true,out var stamp);
            if(rows.Count==0 && stamp==b && sale.Count==output.Count && quantities.Count>0)
                refined=sale.Values.Sum();
        }
        foreach(var (id,count) in quantities)
        {
            var item=ids[id];
            List<string> notes=[];
            if(!asks.ContainsKey(id))notes.Add("采购不足");
            if(!bids.ContainsKey(id))notes.Add("收购不足");
            if(item.Size<=0)notes.Add("缺体积");
            rows.Add(new(item.Name,count,item.Size>0?item.Size*count:null,
                asks.TryGetValue(id,out var purchase)?purchase:null,bids.TryGetValue(id,out var sale)?sale:null,string.Join(" · ",notes),details.GetValueOrDefault(id,"")));
        }
        return new(rows,$"起点 {a}    终点 {b}",refined);
    }
}

public partial class Shell
{
    void ShowAppraisal(object sender,RoutedEventArgs e)
    {
        string from=(string)Origin.SelectedItem,to=(string)Destination.SelectedItem;
        var catalog=items;
        string? source=path;
        var panel=new DockPanel{Margin=new Thickness(16)};
        var win=new Window{Owner=this,Title=$"物资估价 · {from} 采购 → {to} 出售",Content=panel,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1040,SystemParameters.WorkArea.Width),Height=Math.Min(690,SystemParameters.WorkArea.Height)};
        var bar=new DockPanel();
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        var run=new Button{Content="估价",Padding=new Thickness(16,8,16,8)};
        DockPanel.SetDock(run,Dock.Right);
        bar.Children.Add(run);
        bar.Children.Add(new TextBlock{Text="每行输入名称或类型 ID 和数量，例如 Tritanium 100。支持机库制表符清单。\n按缓存订单逐档计算，未扣税费、运费及滑点。",TextWrapping=TextWrapping.Wrap});
        var controls=new WrapPanel{Margin=new Thickness(0,6,0,0)};
        var refine=new CheckBox{Content="模拟精炼全部有配方的物品 · 统一实际产率 %",Foreground=Foreground,VerticalAlignment=VerticalAlignment.Center};
        var rate=new TextBox{Text="50",Width=85,Margin=new Thickness(8,0,0,0),Padding=new Thickness(5)};
        controls.Children.Add(refine);
        controls.Children.Add(rate);
        DockPanel.SetDock(controls,Dock.Top);
        panel.Children.Add(controls);
        var input=new TextBox{AcceptsReturn=true,AcceptsTab=true,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
            Height=120,Margin=new Thickness(0,8,0,8),Background=Table.Background,Foreground=Table.Foreground,CaretBrush=Table.Foreground};
        DockPanel.SetDock(input,Dock.Top);
        panel.Children.Add(input);
        var status=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,4,0,10)};
        DockPanel.SetDock(status,Dock.Top);
        panel.Children.Add(status);
        var grid=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,HeadersVisibility=DataGridHeadersVisibility.Column,RowHeight=Table.RowHeight,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (label,key,width,format) in new[]{("物品","Name",220,""),("数量","Qty",115,"N0"),("体积 m³","Space",125,"N3"),
            ("采购 ISK","Purchase",160,"N2"),("出售 ISK","Sale",160,"N2"),("精炼产出与余料","Output",340,""),("提示","Note",245,"")})
            grid.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key){StringFormat=format,TargetNullValue="—"}});
        panel.Children.Add(grid);
        var outputColumn=grid.Columns.Single(c=>c.Header.ToString()=="精炼产出与余料");
        void Reset()
        {
            grid.ItemsSource=null;status.Text="";
            rate.IsEnabled=refine.IsChecked==true;
            outputColumn.Visibility=rate.IsEnabled?Visibility.Visible:Visibility.Collapsed;
        }
        Reset();
        refine.Click+=(_,_)=>Reset();
        rate.TextChanged+=(_,_)=>Reset();
        input.TextChanged+=(_,_)=>Reset();
        CancellationTokenSource? active=null;
        win.Closed+=(_,_)=>active?.Cancel();
        run.Click+=async (_,_)=>{
            if(active!=null){active.Cancel();return;}
            using var job=active=new();
            var text=input.Text;
            input.IsReadOnly=true;
            controls.IsEnabled=false;
            run.Content="取消";
            grid.ItemsSource=null;
            status.Text="正在逐档计算…";
            try
            {
                var recipes=source!=null && source!=Sync.Market?source:System.IO.File.Exists(Sync.StaticFile)?Sync.StaticFile:null;
                decimal? percent=refine.IsChecked==true?decimal.Parse(rate.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture):null;
                var result=await Task.Run(()=>Appraisal.Calculate(catalog,text,source,Hubs[from],Hubs[to],job.Token,recipes,percent));
                job.Token.ThrowIfCancellationRequested();
                grid.ItemsSource=result.Rows;
                string Sum(Func<Valuation,decimal?> selector,string unit)=>Appraisal.Total(result.Rows.Select(selector)) is decimal n?$"{n:N2} {unit}":"数据不完整";
                status.Text=$"{result.Source}\n采购 {Sum(x=>x.Purchase,"ISK")}    出售 {Sum(x=>x.Sale,"ISK")}    体积 {Sum(x=>x.Space,"m³")}";
                if(percent!=null)
                {
                    var direct=Appraisal.Total(result.Rows.Select(x=>x.Sale));
                    status.Text+=result.Refined is decimal value
                        ? $"\n精炼后含余料 {value:N2} ISK"+(direct is decimal initial?$" · 差额 {value-initial:N2} ISK":" · 直接售价不完整")
                        : "\n精炼后估价不完整，请核对清单和收购深度。";
                }
            }
            catch(OperationCanceledException){status.Text="估价已取消";}
            catch(Exception ex){status.Text="估价失败 · "+ex.Message;}
            finally{controls.IsEnabled=true;active=null;run.Content="估价";input.IsReadOnly=false;}
        };
        win.ShowDialog();
    }
}
