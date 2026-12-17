using Microsoft.Data.Sqlite;
using Microsoft.Win32;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record Balance(long Id,string Owner,decimal? Cash,string Source,string Updated);
internal record Wealth(long Id,string Owner,DateOnly Day,decimal? Total,decimal? Inventory,decimal? Production,decimal? Listed,decimal? Cash);
internal record Listing(long Id,string Owner,long Order,string Name,bool Buy,decimal? Price,long Remaining,string Updated)
{
    public string Side=>Buy?"买入":"卖出";
    public decimal? Amount=>Price*Remaining;
}

internal record Finance(List<Balance> Wallets,List<Wealth> History,List<Listing> Orders)
{
    internal static Finance Read(string file)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        void Each(string sql,Action<SqliteDataReader> read)
        {
            cmd.CommandText=sql;
            using var r=cmd.ExecuteReader();
            while(r.Read())read(r);
        }
        static decimal? Money(SqliteDataReader r,int i)=>r.IsDBNull(i)?null:(decimal)r.GetDouble(i);
        static string Stamp(SqliteDataReader r,int i)=>r.IsDBNull(i)||r.GetInt64(i)<=0?"未知":
            DateTimeOffset.FromUnixTimeSeconds(r.GetInt64(i)).LocalDateTime.ToString("yyyy-MM-dd HH:mm");
        Finance data=new([],[],[]);
        Each("""
            SELECT c.character_id,coalesce(c.name,'未知'),w.cash,coalesce(w.source,'无记录'),w.updated_at
            FROM characters c LEFT JOIN wallet_balances w ON w.scope='char:'||c.character_id
            ORDER BY c.name,c.character_id
            """,r=>data.Wallets.Add(new(r.GetInt64(0),r.GetString(1),Money(r,2),r.GetString(3),Stamp(r,4))));
        Each("""
            SELECT c.character_id,coalesce(c.name,'未知'),a.snapshot_date,a.total_value,a.inventory_value,
                   a.production_value,a.orders_value,a.cash FROM asset_snapshots a
            JOIN characters c ON a.scope='char:'||c.character_id ORDER BY a.snapshot_date DESC
            """,r=>data.History.Add(new(r.GetInt64(0),r.GetString(1),DateOnly.ParseExact(r.GetString(2),"yyyy-MM-dd",
                System.Globalization.CultureInfo.InvariantCulture),Money(r,3),Money(r,4),Money(r,5),Money(r,6),Money(r,7))));
        Each("""
            SELECT c.character_id,coalesce(c.name,'未知'),o.order_id,coalesce(t.name,t.name_en,cast(o.type_id AS TEXT)),
                   o.is_buy_order,o.price,o.volume_remain,o.fetched_at FROM character_orders o
            JOIN characters c ON c.character_id=o.character_id LEFT JOIN types t ON o.type_id=t.type_id
            WHERE o.state='active' AND o.is_corporation=0 AND o.volume_remain>0 ORDER BY o.fetched_at DESC
            """,r=>data.Orders.Add(new(r.GetInt64(0),r.GetString(1),r.GetInt64(2),r.GetString(3),r.GetBoolean(4),
                Money(r,5),r.GetInt64(6),Stamp(r,7))));
        return data;
    }

    internal static string Change(IEnumerable<Wealth> rows,int owners)
    {
        var days=rows.GroupBy(x=>x.Day).Where(g=>g.Count()==owners && g.All(x=>x.Total.HasValue))
            .OrderBy(g=>g.Key).ToList();
        if(days.Count<2)return "不足两天完整快照，无法计算资产变化";
        return $"{days.First().Key:yyyy-MM-dd} 至 {days.Last().Key:yyyy-MM-dd}  ·  资产变化 {days.Last().Sum(x=>x.Total)-days.First().Sum(x=>x.Total):N2} ISK（含估值变化）";
    }
}

public partial class Shell
{
    async void ShowFinance(object sender,RoutedEventArgs e)
    {
        string? file=path;
        if(file==null||file==Sync.Market)
        {
            var choose=new OpenFileDialog{Title="选择原版 industry.db 读取个人财务",Filter="SQLite|*.db;*.sqlite;*.sqlite3"};
            if(choose.ShowDialog(this)!=true)return;
            file=choose.FileName;
        }
        FinanceButton.IsEnabled=false;
        try
        {
            var data=await Task.Run(()=>Finance.Read(file));
            if(IsVisible)FinanceWindow(data).ShowDialog();
        }
        catch(Exception ex){MessageBox.Show(this,"无法读取财务快照，请选择完整旧库。\n"+ex.Message,"个人财务");}
        finally{FinanceButton.IsEnabled=true;}
    }

    internal Window FinanceWindow(Finance data)
    {
        var panel=new DockPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Title="个人财务 · 旧版只读快照",Content=panel,Background=Background,
            Foreground=Foreground,FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1160,SystemParameters.WorkArea.Width),Height=Math.Min(680,SystemParameters.WorkArea.Height)};
        var bar=new WrapPanel();
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        ComboBox Choices(string[] labels,int width)
        {
            var combo=new ComboBox{ItemsSource=labels,SelectedIndex=0,Width=width,Height=34,Margin=new Thickness(0,0,10,0)};
            bar.Children.Add(combo);
            return combo;
        }
        var page=Choices(["钱包余额","资产历史","个人挂单"],140);
        var owner=Choices(["全部角色",..data.Wallets.Select(w=>$"{w.Owner} #{w.Id}")],230);
        int[] ranges=[0,7,30,90];
        var period=Choices(["全部日期","最近 7 天","最近 30 天","最近 90 天"],150);
        var summary=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,13,0,13)};
        DockPanel.SetDock(summary,Dock.Top);
        panel.Children.Add(summary);
        var table=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,HeadersVisibility=DataGridHeadersVisibility.Column,
            Background=Table.Background,Foreground=Table.Foreground,RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,
            RowHeight=Table.RowHeight,GridLinesVisibility=DataGridGridLinesVisibility.None,EnableRowVirtualization=true,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        panel.Children.Add(table);
        void Column(string name,string key,int width=155,string? format=null)
        {
            table.Columns.Add(new DataGridTextColumn{Header=name,Width=width,SortMemberPath=key,
                Binding=new Binding(key){TargetNullValue="缺失",StringFormat=format}});
        }
        static string Sum(IEnumerable<decimal?> values)
        {
            var all=values.ToArray();
            return all.Length==0?"无记录":all.Any(x=>x==null)?"数据不完整":all.Sum().GetValueOrDefault().ToString("N2")+" ISK";
        }
        void RefreshPage()
        {
            bool Include(long id)=>owner.SelectedIndex==0||data.Wallets[owner.SelectedIndex-1].Id==id;
            var wallets=data.Wallets.Where(w=>Include(w.Id)).ToList();
            period.Visibility=page.SelectedIndex==1?Visibility.Visible:Visibility.Collapsed;
            table.ItemsSource=null;
            table.Columns.Clear();
            Column("角色","Owner",185); Column("角色 ID","Id",135);
            switch(page.SelectedIndex)
            {
                case 0:
                    Column("余额 ISK","Cash",205,"N2");Column("来源","Source");Column("更新时间","Updated",185);
                    table.ItemsSource=wallets;
                    summary.Text=$"钱包合计  {Sum(wallets.Select(w=>w.Cash))}   ·   各角色最近记录，可能包含手工余额。";
                    break;
                case 1:
                    int days=ranges[period.SelectedIndex];
                    var today=DateOnly.FromDateTime(DateTime.Today);
                    var history=data.History.Where(h=>Include(h.Id)&&h.Day<=today&&(days==0||h.Day>today.AddDays(-days))).ToList();
                    Column("快照日期","Day",135,"yyyy-MM-dd");
                    Column("总估值","Total",175,"N2");Column("库存","Inventory",155,"N2");Column("在产","Production",155,"N2");
                    Column("挂单","Listed",155,"N2");Column("现金","Cash",155,"N2");
                    table.ItemsSource=history;
                    summary.Text=Finance.Change(history,wallets.Count)+"   ·   只比较所选角色都齐全的日期，金额单位 ISK。";
                    break;
                default:
                    var orders=data.Orders.Where(o=>Include(o.Id)).ToList();
                    Column("物品","Name",215);Column("方向","Side",85);Column("单价","Price",135,"N2");
                    Column("剩余数量","Remaining",115,"N0");Column("剩余金额","Amount",170,"N2");
                    Column("更新时间","Updated",185);Column("订单 ID","Order",165);
                    table.ItemsSource=orders;
                    summary.Text=$"未成交买单  {Sum(orders.Where(o=>o.Buy).Select(o=>o.Amount))}   ·   未成交卖单  {Sum(orders.Where(o=>!o.Buy).Select(o=>o.Amount))}   ·   不计入已实现利润。";
                    break;
            }
        }
        foreach(var combo in new[]{page,owner,period})combo.SelectionChanged+=(_,_)=>RefreshPage();
        RefreshPage();
        return win;
    }
}
