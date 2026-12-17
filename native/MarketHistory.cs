using Microsoft.Data.Sqlite;
using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record MarketDay(DateOnly Day,long Volume,decimal Average);
internal record HistorySeries(List<MarketDay> Days,DateTimeOffset Fetched,DateTimeOffset Expires)
{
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

public partial class Shell
{
    void ShowHistory(object sender,RoutedEventArgs e)
    {
        var selected=SelectedProduct;
        if(selected==null){SyncLabel.Text="先在物品库或贸易表选择一个商品。";return;}
        if(!File.Exists(Sync.Market)){SyncLabel.Text="请先同步当前路线以建立公开行情库。";return;}
        string hub=(string)Destination.SelectedItem;
        int region=Hubs[hub];
        var panel=new DockPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Content=panel,Title=$"{selected.Name} · {hub} 所在星域成交",Background=Background,
            Foreground=Foreground,FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(730,SystemParameters.WorkArea.Width),Height=Math.Min(620,SystemParameters.WorkArea.Height)};
        var summary=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,10)};
        DockPanel.SetDock(summary,Dock.Top);
        panel.Children.Add(summary);
        var table=new DataGrid{AutoGenerateColumns=false,IsReadOnly=true,Background=Table.Background,Foreground=Table.Foreground,
            RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=Table.RowHeight,
            ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (title,key,format) in new[]{("日期 UTC","Day","yyyy-MM-dd"),("成交数量","Volume","N0"),("平均价格 ISK","Average","N2")})
            table.Columns.Add(new DataGridTextColumn{Header=title,Binding=new Binding(key){StringFormat=format},Width=200});
        panel.Children.Add(table);
        using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(60));
        win.Closed+=(_,_)=>timeout.Cancel();
        void Render(HistorySeries series)
        {
            table.ItemsSource=series.Days;
            summary.Text=$"ESI 星域数据 · 采集于 {series.Fetched.LocalDateTime:yyyy-MM-dd HH:mm} · 非单站成交";
            var today=DateOnly.FromDateTime(DateTime.UtcNow);
            summary.Text+="\n按 UTC 自然日统计，含今日。缺失日期未补值，成交量可能偏低。";
            foreach(int days in new[]{7,30,90})
                summary.Text+="\n"+series.Comparison(days,today);
            if(path!=Sync.Market)summary.Text+="\n当前使用旧库行情，新增历史仅用于独立行情库。";
        }
        win.Loaded+=async (_,_)=>{
            try
            {
                summary.Text="正在读取历史成交，关闭窗口可取消。";
                var cache=await Task.Run(()=>Sync.CachedHistory(Sync.Market,region,selected.Id));
                if(cache!=null)
                {
                    Render(cache);
                    if(cache.Expires>DateTimeOffset.UtcNow)return;
                    summary.Text+="\n缓存过期，正在刷新…";
                }
                var sync=new Sync(_=>{},timeout.Token);
                var data=await Task.Run(()=>sync.DownloadHistory(region,selected.Id),timeout.Token);
                Render(data);
                if(path==Sync.Market)InvalidateDeals();
            }
            catch(OperationCanceledException){summary.Text+="\n刷新已取消或超时。";}
            catch(Exception ex){summary.Text+="\n历史成交刷新失败，保留原缓存。"+ex.Message;}
        };
        win.ShowDialog();
    }
}
