using Microsoft.Data.Sqlite;
using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Media;
using System.Windows.Shapes;

namespace Dealer;

internal record MarketDay(DateOnly Day,long Volume,decimal Average);
internal record HistorySeries(List<MarketDay> Days,DateTimeOffset Fetched,DateTimeOffset Expires)
{
    internal string Plot(Canvas chart,int days,DateOnly today)
    {
        chart.Children.Clear();
        var start=today.AddDays(1-days);
        var sample=Days.Where(d=>d.Day>=start && d.Day<=today && d.Volume>0).OrderBy(d=>d.Day).ToArray();
        if(sample.Length==0)return "所选时段无成交";
        decimal low=sample.Min(d=>d.Average),high=sample.Max(d=>d.Average);
        long peak=sample.Max(d=>d.Volume);
        double step=chart.ActualWidth/days;
        Point? previous=null;
        DateOnly prior=default;
        foreach(var d in sample)
        {
            double x=(d.Day.DayNumber-start.DayNumber+0.5)*step;
            double y=high==low?34:62-56*(double)((d.Average-low)/(high-low));
            double height=Math.Max(1,40d*d.Volume/peak);
            string tip=$"{d.Day:yyyy-MM-dd} UTC · 均价 {d.Average:N2} ISK · 成交 {d.Volume:N0}";
            var bar=new Rectangle{Width=step*.75,Height=height,Fill=Brushes.SteelBlue,ToolTip=tip};
            Canvas.SetLeft(bar,x-bar.Width/2);
            Canvas.SetTop(bar,110-height);
            chart.Children.Add(bar);
            if(previous is Point p && prior.AddDays(1)==d.Day)
                chart.Children.Add(new Line{X1=p.X,Y1=p.Y,X2=x,Y2=y,Stroke=Brushes.DarkOrange,StrokeThickness=2,IsHitTestVisible=false});
            var dot=new Ellipse{Width=6,Height=6,Fill=Brushes.DarkOrange,ToolTip=tip};
            Canvas.SetLeft(dot,x-3);
            Canvas.SetTop(dot,y-3);
            chart.Children.Add(dot);
            prior=d.Day;
            previous=new Point(x,y);
        }
        return $"{start:MM-dd} 至 {today:MM-dd} · 均价 {low:N2}–{high:N2} ISK · 单日峰值 {peak:N0} · 有成交 {sample.Length}/{days} 天";
    }

    internal string Comparison(int days,DateOnly today)
    {
        var current=Summary(days,today);
        var previous=Summary(days,today.AddDays(-days));
        if(current.Price is not decimal price)return $"{days} 天 · 无有效成交";
        string line=$"{days} 天 · 成交 {current.Volume:N0} · 日均 {(decimal)current.Volume/days:N1} · 加权均价 {price:N2} ISK";
        if(previous.Price is not >0)return line+" · 上期无有效成交";
        return line+
            $"\n较前 {days} 天 · 成交量 {(decimal)current.Volume/previous.Volume-1:+0.00%;-0.00%;0.00%} · 均价 {price/previous.Price.Value-1:+0.00%;-0.00%;0.00%}";
    }

    internal (long Volume,decimal? Price) Summary(int days,DateOnly today)
    {
        var sample=Days.Where(d=>d.Day<=today && d.Day>today.AddDays(-days)).ToList();
        long volume=sample.Sum(d=>d.Volume);
        return (volume,volume>0?sample.Sum(d=>d.Volume*d.Average)/volume:null);
    }
}

internal sealed partial class Sync
{
    internal static HistorySeries? CachedHistory(string file,int region,int type)
    {
        if(!File.Exists(file))return null;
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_sync'";
        if(cmd.ExecuteScalar()==null)return null;
        cmd.Parameters.AddWithValue("$r",region);
        cmd.Parameters.AddWithValue("$t",type);
        cmd.CommandText="SELECT fetched,expires FROM history_sync WHERE region=$r AND type_id=$t";
        DateTimeOffset fetched,expires;
        using(var r=cmd.ExecuteReader())
        {
            if(!r.Read())return null;
            fetched=DateTimeOffset.FromUnixTimeSeconds(r.GetInt64(0));
            expires=DateTimeOffset.FromUnixTimeSeconds(r.GetInt64(1));
        }
        cmd.CommandText="SELECT date,volume,average FROM market_history WHERE region_id=$r AND type_id=$t ORDER BY date DESC";
        List<MarketDay> days=[];
        using var reader=cmd.ExecuteReader();
        while(reader.Read())days.Add(new(DateOnly.ParseExact(reader.GetString(0),"yyyy-MM-dd",CultureInfo.InvariantCulture),
            reader.GetInt64(1),(decimal)reader.GetDouble(2)));
        return new(days,fetched,expires);
    }

    internal void SaveHistory(string file,int region,int type,JsonElement array,DateTimeOffset? expiry)
    {
        using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=file,Pooling=false,Mode=SqliteOpenMode.ReadWrite}.ToString());
        db.Open();
        using var tx=db.BeginTransaction();
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.Parameters.AddWithValue("$r",region);
        cmd.Parameters.AddWithValue("$t",type);
        cmd.CommandText="""
            CREATE TABLE IF NOT EXISTS history_sync(region INTEGER,type_id INTEGER,fetched INTEGER,expires INTEGER,PRIMARY KEY(region,type_id));
            CREATE INDEX IF NOT EXISTS history_lookup ON market_history(region_id,type_id,date);
            DELETE FROM market_history WHERE region_id=$r AND type_id=$t;
            """;
        cmd.ExecuteNonQuery();
        cmd.CommandText="INSERT INTO market_history(region_id,type_id,date,volume,average) VALUES($r,$t,$date,$v,$a)";
        var date=cmd.Parameters.Add("$date",SqliteType.Text);
        var volume=cmd.Parameters.Add("$v",SqliteType.Integer);
        var price=cmd.Parameters.Add("$a",SqliteType.Real);
        HashSet<DateOnly> seen=[];
        foreach(var row in array.EnumerateArray())
        {
            stop.ThrowIfCancellationRequested();
            var day=DateOnly.ParseExact(row.GetProperty("date").GetString()!,"yyyy-MM-dd",CultureInfo.InvariantCulture);
            var qty=row.GetProperty("volume").GetInt64();
            var avg=row.GetProperty("average").GetDecimal();
            if(!seen.Add(day)||qty<0||avg<=0||day>DateOnly.FromDateTime(DateTime.UtcNow))
                throw new InvalidDataException("日期重复或成交数据异常");
            date.Value=day.ToString("yyyy-MM-dd",CultureInfo.InvariantCulture);
            volume.Value=qty;
            price.Value=(double)avg;
            cmd.ExecuteNonQuery();
        }
        if(seen.Count==0)throw new InvalidDataException("该星域没有成交记录");
        var now=DateTimeOffset.UtcNow;
        var tomorrow=new DateTimeOffset(now.UtcDateTime.Date.AddDays(1));
        cmd.Parameters.AddWithValue("$now",now.ToUnixTimeSeconds());
        cmd.Parameters.AddWithValue("$expires",(expiry>tomorrow?expiry.Value:tomorrow).ToUnixTimeSeconds());
        cmd.CommandText="INSERT OR REPLACE INTO history_sync VALUES($r,$t,$now,$expires)";
        cmd.ExecuteNonQuery();
        stop.ThrowIfCancellationRequested();
        tx.Commit();
    }

    internal async Task<HistorySeries> DownloadHistory(int region,int type)
    {
        using var response=await Get($"https://esi.evetech.net/markets/{region}/history/?type_id={type}");
        using var doc=await JsonDocument.ParseAsync(await response.Content.ReadAsStreamAsync(stop),cancellationToken:stop);
        SaveHistory(Market,region,type,doc.RootElement,response.Content.Headers.Expires);
        return CachedHistory(Market,region,type)!;
    }
}

internal record RegionalSales(string Hub,long? Volume,decimal? Price,DateTime? Fetched,string State);

public partial class Shell
{
    void ShowHistory(object sender,RoutedEventArgs e)
    {
        var selected=SelectedProduct;
        if(selected==null){SyncLabel.Text="先在物品库或贸易表选择一个商品。";return;}
        if(!File.Exists(Sync.Market)){SyncLabel.Text="请先同步当前路线以建立公开行情库。";return;}
        HistoryWindow(selected,Sync.Market).ShowDialog();
    }

    internal static RegionalSales[] CompareHistory(string file,int type,int days)
    {
        var now=DateTimeOffset.UtcNow;
        var today=DateOnly.FromDateTime(now.UtcDateTime);
        return Hubs.Select(pair=>{
            var data=Sync.CachedHistory(file,pair.Value,type);
            if(data==null)return new RegionalSales(pair.Key,null,null,null,"未缓存");
            if(data.Fetched>now || data.Expires<data.Fetched)
                return new RegionalSales(pair.Key,null,null,null,"时间异常");
            var (volume,price)=data.Summary(days,today);
            string state=data.Expires<=now?"已过期":price==null?"无成交":"有效";
            return new RegionalSales(pair.Key,volume,price,data.Fetched.LocalDateTime,state);
        }).ToArray();
    }

    internal static (string,int,int)[] HistoryRegions(int type)=>Hubs.Select(h=>(h.Key,h.Value,type)).ToArray();

    internal static async Task<int> FillHistory(string file,(string Label,int Region,int Type)[] requests,Func<int,int,Task<HistorySeries>> download,
        Action<string> progress,CancellationToken stop,Action<int,int>? completed=null)
    {
        int updated=0,index=0;
        foreach(var (hub,region,type) in requests)
        {
            stop.ThrowIfCancellationRequested();
            progress($"正在检查 {hub} · {++index}/{requests.Length}");
            var cache=Sync.CachedHistory(file,region,type);
            var now=DateTimeOffset.UtcNow;
            if(cache!=null && cache.Fetched<=now && cache.Expires>now){completed?.Invoke(updated,index-updated);continue;}
            stop.ThrowIfCancellationRequested();
            await download(region,type);
            updated++;
            completed?.Invoke(updated,index-updated);
        }
        return updated;
    }

    internal Window HistoryWindow(Item selected,string file)
    {
        var hubPicker=new ComboBox{ItemsSource=Hubs.Keys.ToArray(),SelectedItem=Destination.SelectedItem,
            HorizontalAlignment=HorizontalAlignment.Left,MinWidth=140,Margin=new Thickness(0,0,0,6)};
        System.Windows.Automation.AutomationProperties.SetName(hubPicker,"成交星域（按贸易中心选择）");
        var panel=new DockPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Content=panel,Title=$"{selected.Name} · 星域成交",Background=Background,
            Foreground=Foreground,FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(730,SystemParameters.WorkArea.Width),Height=Math.Min(820,SystemParameters.WorkArea.Height)};
        DockPanel.SetDock(hubPicker,Dock.Top);
        panel.Children.Add(hubPicker);
        var summary=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,10)};
        var details=new StackPanel();
        details.Children.Add(summary);
        var scroll=new ScrollViewer{Content=details,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};
        win.SizeChanged+=(_,_)=>scroll.MaxHeight=Math.Max(80,win.ActualHeight-250);
        DockPanel.SetDock(scroll,Dock.Top);
        panel.Children.Add(scroll);
        var period=new ComboBox{ItemsSource=new[]{7,30,90},SelectedIndex=1,Width=70};
        var range=new StackPanel{Orientation=Orientation.Horizontal};
        range.Children.Add(new Label{Content="星域对比与趋势图天数",Target=period,Foreground=Foreground});
        range.Children.Add(period);
        var fill=new Button{Content="补齐五大星域",Margin=new Thickness(8,0,0,0),IsEnabled=false};
        range.Children.Add(fill);
        details.Children.Add(range);
        var products=Table.SelectedItems.Cast<object>().Select(row=>row is Deal d ? d.Item : row as Item)
            .OfType<Item>().DistinctBy(x=>x.Id).ToArray();
        var many=new CheckBox{Content=$"仅补齐所选星域的选中商品（{products.Length} 种商品）",
            Foreground=Foreground,Visibility=products.Length>1 ? Visibility.Visible : Visibility.Collapsed};
        many.Checked+=(_,_)=>fill.Content="补齐选中商品";
        many.Unchecked+=(_,_)=>fill.Content="补齐五大星域";
        details.Children.Add(many);
        var comparison=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,Background=Table.Background,Foreground=Table.Foreground,
            RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=Table.RowHeight,
            HeadersVisibility=DataGridHeadersVisibility.Column,ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (title,key,format,width) in new[]{("中心所在星域","Hub","",125),("成交数量","Volume","N0",120),
            ("加权均价 ISK","Price","N2",140),("采集时间","Fetched","MM-dd HH:mm",125),("缓存","State","",95)})
            comparison.Columns.Add(new DataGridTextColumn{Header=title,Binding=new Binding(key){StringFormat=format,TargetNullValue="—"},Width=width});
        var compare=new Expander{Header="五大星域对比 · 仅读本地缓存",Content=comparison,Foreground=Foreground};
        details.Children.Add(compare);
        var batchStatus=new TextBlock{TextWrapping=TextWrapping.Wrap};
        details.Children.Add(batchStatus);
        int revision=0;
        async Task Compare()
        {
            int request=++revision;
            comparison.ItemsSource=null;
            try
            {
                int days=(int)period.SelectedItem;
                var rows=await Task.Run(()=>CompareHistory(file,selected.Id,days));
                if(request==revision)comparison.ItemsSource=rows;
            }
            catch(Exception ex){if(request==revision)summary.Text+="\n对比读取失败："+ex.Message;}
        }
        compare.Expanded+=async (_,_)=>await Compare();
        var chart=new Canvas{Height=114,ClipToBounds=true};
        var legend=new TextBlock{TextWrapping=TextWrapping.Wrap};
        var graphs=new StackPanel();

        graphs.Children.Add(chart);
        graphs.Children.Add(legend);
        var trends=new Expander{Header="成交趋势 · 橙线为日均价，蓝柱为成交量",Content=graphs,IsExpanded=win.Height>=700,Foreground=Foreground};
        details.Children.Add(trends);
        HistorySeries? displayed=null;
        void Draw()
        {
            if(displayed!=null && period.SelectedItem is int days)
                legend.Text=displayed.Plot(chart,days,DateOnly.FromDateTime(DateTime.UtcNow));
        }
        chart.SizeChanged+=(_,_)=>Draw();
        period.SelectionChanged+=async (_,_)=>{
            Draw();
            if(compare.IsExpanded)await Compare();
        };
        var table=new DataGrid{AutoGenerateColumns=false,IsReadOnly=true,Background=Table.Background,Foreground=Table.Foreground,
            RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=Table.RowHeight,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (title,key,format) in new[]{("日期 UTC","Day","yyyy-MM-dd"),("成交数量","Volume","N0"),("平均价格 ISK","Average","N2")})
            table.Columns.Add(new DataGridTextColumn{Header=title,Binding=new Binding(key){StringFormat=format},Width=200});
        panel.Children.Add(table);
        CancellationTokenSource? pending=null;
        win.Closed+=(_,_)=>pending?.Cancel();
        void Render(HistorySeries series)
        {
            displayed=series;
            Draw();
            table.ItemsSource=series.Days;
            summary.Text=$"ESI 星域数据 · 采集于 {series.Fetched.LocalDateTime:yyyy-MM-dd HH:mm} · 非单站成交";
            var today=DateOnly.FromDateTime(DateTime.UtcNow);
            summary.Text+="\n按 UTC 自然日统计，含今日。缺失日期未补值，成交量可能偏低。";
            foreach(int days in new[]{7,30,90})
                summary.Text+="\n"+series.Comparison(days,today);
            if(path!=Sync.Market)summary.Text+="\n当前使用旧库行情，新增历史仅用于独立行情库。";
        }
        async Task LoadHub(bool online=true)
        {
            pending?.Cancel();
            using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(60));
            pending=timeout;
            fill.IsEnabled=false;
            string hub=(string)hubPicker.SelectedItem;
            int region=Hubs[hub];
            win.Title=$"{selected.Name} · {hub} 所在星域成交";
            displayed=null;
            table.ItemsSource=null;
            chart.Children.Clear();
            legend.Text="";
            if(online)scroll.ScrollToTop();
            try
            {
                summary.Text="正在读取历史成交，关闭窗口可取消。";
                var cache=await Task.Run(()=>Sync.CachedHistory(file,region,selected.Id));
                timeout.Token.ThrowIfCancellationRequested();
                if(cache!=null)
                {
                    Render(cache);
                    if(cache.Fetched<=DateTimeOffset.UtcNow && cache.Expires>DateTimeOffset.UtcNow)return;
                    summary.Text+=online?"\n缓存过期，正在刷新…":"\n缓存过期或时间异常。";
                }
                if(!online || file!=Sync.Market)
                {
                    if(cache==null)summary.Text="尚无本地成交记录。";
                    return;
                }
                var sync=new Sync(_=>{},timeout.Token);
                var data=await Task.Run(()=>sync.DownloadHistory(region,selected.Id),timeout.Token);
                timeout.Token.ThrowIfCancellationRequested();
                Render(data);
                if(path==Sync.Market)InvalidateDeals();
                if(compare.IsExpanded)await Compare();
            }
            catch(OperationCanceledException){if(pending==timeout)summary.Text+="\n刷新已取消或超时。";}
            catch(Exception ex){if(pending==timeout)summary.Text+="\n历史成交刷新失败，保留原缓存。"+ex.Message;}
            finally{if(pending==timeout){pending=null;fill.IsEnabled=file==Sync.Market;}}
        }
        fill.Click+=async (_,_)=>{
            if(pending!=null){pending.Cancel();return;}
            using var batch=new CancellationTokenSource(TimeSpan.FromMinutes(5));
            pending=batch;
            many.IsEnabled=false;
            var hub=(string)hubPicker.SelectedItem;
            var requests=many.IsChecked==true
                ? products.Select(x=>(x.Name,Hubs[hub],x.Id)).ToArray()
                : HistoryRegions(selected.Id);
            hubPicker.IsEnabled=false;
            fill.Content="取消补齐";
            compare.IsExpanded=true;
            var progress=new Progress<string>(text=>{if(pending==batch)batchStatus.Text=text;});
            var service=new Sync(_=>{},batch.Token);
            int saved=0,skipped=0;
            string Counts(int failed)=>$"共 {requests.Length} 项 · 成功 {saved} · 跳过 {skipped} · 失败 {failed}";
            try
            {
                await Task.Run(()=>FillHistory(file,requests,service.DownloadHistory,
                    ((IProgress<string>)progress).Report,batch.Token,(n,k)=>(saved,skipped)=(n,k)),batch.Token);
                batchStatus.Text=Counts(0);
            }
            catch(OperationCanceledException){batchStatus.Text=Counts(0)+" · 已取消或超时，保留已完成的记录。";}
            catch(Exception ex){batchStatus.Text=Counts(1)+" · 补齐中断，已完成的记录已保存。"+ex.Message;}
            finally
            {
                pending=null;
                hubPicker.IsEnabled=true;
                many.IsEnabled=true;
                fill.Content=many.IsChecked==true?"补齐选中商品":"补齐五大星域";
            }
            if(!win.IsVisible)return;
            if(path==Sync.Market)InvalidateDeals();
            await Compare();
            if(win.IsVisible && pending==null)await LoadHub(false);
        };
        win.Loaded+=async (_,_)=>await LoadHub();
        hubPicker.SelectionChanged+=async (_,_)=>await LoadHub();
        return win;
    }
}
