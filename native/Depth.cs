using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;

namespace Dealer;

internal record Level(decimal Price,long Quantity,long Cumulative,int Orders,long Minimum,decimal Amount)
{
    public decimal? Average=>Cumulative>0?Amount/Cumulative:null;
}
internal record Book(string Name,string Timestamp,List<Level> Asks,List<Level> Bids)
{
    internal decimal? Ask=>Asks.FirstOrDefault()?.Price;
    internal decimal? Bid=>Bids.FirstOrDefault()?.Price;
    internal static string Format(decimal? price)=>price?.ToString("#,0.00##")??"—";
    internal string Summary=>$"{Name}  ·  {Timestamp}\n最低卖 {Format(Ask)}   最高买 {Format(Bid)}   站内价差 {Format(Ask-Bid)}";
}

internal record Depth(Book Origin,Book Destination,string Risk)
{
    internal decimal? Outbound=>Destination.Bid-Origin.Ask;
    internal decimal? Return=>Origin.Bid-Destination.Ask;

    internal static Depth Read(string? file,int type,string from,int a,string to,int b)
    {
        Book Empty(string label)=>new(label,"暂无完整快照",[],[]);
        if(file==null)return new(Empty(from),Empty(to),"请先同步当前路线");
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        List<long> stamps=[];
        var now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        Book Station(string name,int region)
        {
            cmd.Parameters.Clear();
            cmd.Parameters.AddWithValue("$r",region);
            cmd.CommandText="""
                SELECT stamp FROM hub_sync WHERE region=$r AND orders>0
                AND orders=(SELECT count(*) FROM hub_orders WHERE region=$r)
                """;
            if(cmd.ExecuteScalar() is not long stamp)return Empty(name);
            if(stamp<=0 || stamp>now)return new(name,"快照时间异常，请检查系统时钟并重新同步",[],[]);
            stamps.Add(stamp);
            string date=DateTimeOffset.FromUnixTimeSeconds(stamp).ToLocalTime().ToString("yyyy-MM-dd HH:mm");
            if(now-stamp>900)date+=" · 已过期";
            cmd.Parameters.AddWithValue("$t",type);
            List<Level> Side(bool buy)
            {
                cmd.CommandText=$"""
                    SELECT price,sum(qty),count(*),min(min(qty,minimum))
                    FROM hub_orders WHERE region=$r AND type_id=$t AND buy={(buy?1:0)}
                    GROUP BY price ORDER BY price {(buy?"DESC":"ASC")}
                    """;
                using var r=cmd.ExecuteReader();
                long total=0;
                decimal amount=0;
                List<Level> levels=[];
                while(r.Read())
                {
                    long qty=r.GetInt64(1);
                    total=checked(total+qty);
                    decimal price=(decimal)r.GetDouble(0);
                    amount+=price*qty;
                    levels.Add(new(price,qty,total,r.GetInt32(2),r.GetInt64(3),amount));
                }
                return levels;
            }
            return new(name,date,Side(false),Side(true));
        }
        var origin=Station(from,a);
        var destination=Station(to,b);
        string risk=stamps.Count<2?"快照缺失或订单数不符，请同步":
            stamps.Max()-stamps.Min()>300?"两站采集相差超过 5 分钟":"";
        return new(origin,destination,risk);
    }
}

public partial class Shell
{
    Item? SelectedProduct=>Table.SelectedItem switch{Item i=>i,Deal d=>d.Item,_=>null};
    void InspectRow(object sender,MouseButtonEventArgs e)
    {
        if(e.OriginalSource is DependencyObject node && ItemsControl.ContainerFromElement(Table,node) is DataGridRow row)
        {
            Table.SelectedItem=row.Item;
            ShowDepth(sender,e);
        }
    }
    bool readingDepth;
    async void ShowDepth(object sender,RoutedEventArgs e)
    {
        if(readingDepth)return;
        if(SelectedProduct is not Item selected){SyncLabel.Text="请先选择一个物品或交易机会。";return;}
        string from=(string)Origin.SelectedItem,to=(string)Destination.SelectedItem;
        if(from==to){SyncLabel.Text="请选择不同的贸易中心。";return;}
        string? source=path;
        readingDepth=true;
        try
        {
            var data=await Task.Run(()=>Depth.Read(source,selected.Id,from,Hubs[from],to,Hubs[to]));
            if(IsVisible && SelectedProduct?.Id==selected.Id && source==path &&
               from==(string)Origin.SelectedItem && to==(string)Destination.SelectedItem)
                DepthWindow(selected,data,source==Sync.Market?"ESI 站点缓存":source==null?"离线目录":"旧库站点缓存").ShowDialog();
        }
        catch(Exception ex){SyncLabel.Text="商品分析失败 · "+ex.Message;}
        finally{readingDepth=false;}
    }

    internal Window DepthWindow(Item item,Depth depth,string source)
    {
        var panel=new DockPanel{Margin=new Thickness(16)};
        var win=new Window{Owner=this,Title="商品分析 · "+item.Name,Content=panel,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(960,SystemParameters.WorkArea.Width),Height=Math.Min(650,SystemParameters.WorkArea.Height)};
        var header=new StackPanel();
        var top=new ScrollViewer{Content=header,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};
        win.SizeChanged+=(_,_)=>top.MaxHeight=win.ActualHeight*.45;
        DockPanel.SetDock(top,Dock.Top);
        panel.Children.Add(top);
        void Label(string text,bool highlight=false)=>header.Children.Add(new TextBlock{
            Text=text,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,8),FontSize=highlight?17:14});
        Label($"{item.Name}  ·  {item.English}  ·  #{item.Id}",true);
        Label($"{item.Group}   ·   体积 {(item.Size>0?item.Size.ToString("#,0.####")+" m³":"未知")}   ·   {source}");
        Label(depth.Origin.Summary);
        Label(depth.Destination.Summary);
        Label($"去程单件毛价差 {Book.Format(depth.Outbound)} ISK    返程 {Book.Format(depth.Return)} ISK   {depth.Risk}",true);
        Label("毛价差未扣税费、滑点和运费。累计金额与加权均价按最优价向外逐档计算，未扣费用，未考虑起订限制，仅表示挂单深度。最低起订取该档最小有效门槛。");
        var side=new ComboBox{ItemsSource=new[]{depth.Origin.Name+" · 卖单",depth.Origin.Name+" · 买单",
            depth.Destination.Name+" · 卖单",depth.Destination.Name+" · 买单"},Height=34,Margin=new Thickness(0,6,0,8)};
        DockPanel.SetDock(side,Dock.Top);
        panel.Children.Add(side);
        var table=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,HeadersVisibility=DataGridHeadersVisibility.Column,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,
            RowHeight=Table.RowHeight,GridLinesVisibility=DataGridGridLinesVisibility.None,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (label,key,width) in new[]{("价格 ISK","Price",130),("该档数量","Quantity",108),("累计数量","Cumulative",110),
            ("累计金额 ISK","Amount",158),("加权均价 ISK","Average",140),
            ("订单数","Orders",82),("最低起订","Minimum",100)})
            table.Columns.Add(new DataGridTextColumn{Header=label,Binding=new Binding(key){StringFormat=key is "Price" or "Average"?"#,0.00##":key=="Amount"?"N2":"N0"},Width=width});
        panel.Children.Add(table);
        List<Level>[] books=[depth.Origin.Asks,depth.Origin.Bids,depth.Destination.Asks,depth.Destination.Bids];
        side.SelectionChanged+=(_,_)=>table.ItemsSource=books[side.SelectedIndex];
        side.SelectedIndex=Math.Max(0,Array.FindIndex(books,b=>b.Count>0));
        return win;
    }
}
