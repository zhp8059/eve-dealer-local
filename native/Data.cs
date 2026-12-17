using Microsoft.Data.Sqlite;
using System.IO;
using System.IO.Compression;
using System.Text.Json;
using System.Windows.Media.Imaging;

namespace Dealer;

internal static class Icons
{
    static readonly ZipArchive Pack = new(typeof(Icons).Assembly.GetManifestResourceStream("icons.pack")!);
    static readonly Dictionary<int,string> Index = ReadIndex();
    static readonly Dictionary<string,BitmapImage> Cache = new();

    static Dictionary<int,string> ReadIndex()
    {
        using var stream = Pack.GetEntry("index.json")!.Open();
        return JsonSerializer.Deserialize<Dictionary<int,string>>(stream)!;
    }

    public static BitmapImage? Get(int id)
    {
        if (!Index.TryGetValue(id, out var key)) return null;
        if (Cache.TryGetValue(key, out var image)) return image;
        using var stream = Pack.GetEntry(key)!.Open();
        using var buffer = new MemoryStream();
        stream.CopyTo(buffer);
        buffer.Position = 0;
        image = new();
        image.BeginInit();
        image.StreamSource = buffer;
        image.CacheOption = BitmapCacheOption.OnLoad;
        image.EndInit();
        image.Freeze();
        if (Cache.Count >= 512) Cache.Remove(Cache.Keys.First());
        return Cache[key] = image;
    }
}

internal record Snapshot(List<Deal> Deals, string Status);

internal static class Data
{
    internal static SqliteConnection Open(string path)
    {
        var db = new SqliteConnection(new SqliteConnectionStringBuilder {
            DataSource = path, Mode = SqliteOpenMode.ReadOnly, Pooling = false, DefaultTimeout = 3
        }.ToString());
        db.Open();
        return db;
    }

    internal static Item[] ReadCatalog(Stream stream)
    {
        using var gz = new GZipStream(stream,CompressionMode.Decompress);
        return JsonSerializer.Deserialize<Item[]>(gz)!;
    }

    public static Item[] Catalog(string? path)
    {
        if (path == null)
        {
            using var file = typeof(Data).Assembly.GetManifestResourceStream("catalog")!;
            using var gz = new GZipStream(file, CompressionMode.Decompress);
            return JsonSerializer.Deserialize<Item[]>(gz)!;
        }
        using var db = Open(path);
        using var cmd = db.CreateCommand();
        cmd.CommandText = """
            SELECT type_id,coalesce(nullif(t.name,''),t.name_en,cast(type_id as text)),
              coalesce(t.name_en,''),coalesce(g.name,''),coalesce(nullif(packaged_volume,0),volume,0)
            FROM types t LEFT JOIN groups g USING(group_id)
            """;
        using var r = cmd.ExecuteReader();
        List<Item> items = [];
        while (r.Read()) items.Add(new(r.GetInt32(0),r.GetString(1),r.GetString(2),r.GetString(3),(decimal)r.GetDouble(4)));
        if (items.Count == 0) throw new InvalidDataException("所选库没有物品，请先在原版导入 SDE。");
        return items.ToArray();
    }

    public static Snapshot Scan(string path, Item[] items, int a, int b, Limits limits, bool old, CancellationToken token,int strategy=0,ListingPlan? listing=null)
    {
        limits.Check();
        listing?.Check(limits);
        if(listing!=null && strategy!=0)throw new ArgumentException("挂单估算不参与即时装货。");
        if (a == b) throw new ArgumentException("请选两个不同的贸易中心。");
        using var db = Open(path);
        using var tx = db.BeginTransaction(deferred:true);
        using var cmd = db.CreateCommand();
        cmd.Transaction = tx;
        cmd.CommandText = "SELECT region, stamp, orders FROM hub_sync WHERE region IN ($a,$b)";
        cmd.Parameters.AddWithValue("$a",a);
        cmd.Parameters.AddWithValue("$b",b);
        Dictionary<int,long> stamps = [];
        Dictionary<int,long> counts = [];
        using (var r = cmd.ExecuteReader())
            while (r.Read()) { stamps[r.GetInt32(0)] = r.GetInt64(1); counts[r.GetInt32(0)] = r.GetInt64(2); }
        if (stamps.Count != 2) return new([], "缺少双站快照，请先同步所选路线，再重新计算。");
        long now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        if(stamps.Values.Any(t=>t<=0 || t>now))
            return new([], "快照时间异常，请检查系统时钟并重新同步。");
        var first = DateTimeOffset.FromUnixTimeSeconds(stamps[a]).ToLocalTime();
        var last = DateTimeOffset.FromUnixTimeSeconds(stamps[b]).ToLocalTime();
        bool stale = now - stamps.Values.Min() > 900;
        string status = $"{first:yyyy-MM-dd HH:mm} → {last:yyyy-MM-dd HH:mm}";
        if (Math.Abs((last-first).TotalMinutes)>5) status += " · 采集相差超过 5 分钟";
        if(strategy!=0 && (stale || Math.Abs((last-first).TotalMinutes)>5))
            return new([],status+" · 报价过期或两站不同步，请同步后再装货");
        if (stale && !old) return new([], status + " · 已过期，勾选历史回放后重新计算");
        if (stale) status = "已过期 · 仅供回放   " + status;
        Dictionary<int,List<Order>> Book(int region, bool buy)
        {
            cmd.Parameters.Clear();
            cmd.Parameters.AddWithValue("$region", region);
            cmd.CommandText = "SELECT count(*) FROM hub_orders WHERE region=$region";
            if ((long)cmd.ExecuteScalar()! != counts[region] || counts[region] <= 0)
                throw new InvalidDataException("订单数量与快照不一致，请重新同步。");
            cmd.CommandText = $"""
                SELECT type_id,price,qty,minimum FROM hub_orders WHERE region=$region AND buy={(buy?1:0)}
                ORDER BY type_id,price {(buy?"DESC":"ASC")},minimum
                """;
            using var r = cmd.ExecuteReader();
            Dictionary<int,List<Order>> book = [];
            while (r.Read())
            {
                token.ThrowIfCancellationRequested();
                int id = r.GetInt32(0);
                var o = new Order((decimal)r.GetDouble(1),r.GetInt64(2),r.GetInt64(3));
                if (o.Price <= 0 || o.Qty <= 0 || o.Minimum <= 0) throw new InvalidDataException("订单数据无效。");
                if (!book.TryGetValue(id, out var list)) book[id] = list = [];
                list.Add(o);
            }
            return book;
        }
        var asks = Book(a,false);
        var bids = Book(b,listing==null);
        Dictionary<int,long> monthly = [];
        Dictionary<int,decimal> averages = [];
        cmd.Parameters.Clear();
        cmd.Parameters.AddWithValue("$dest", b);
        HashSet<int>? validHistory=null;
        int skippedHistory=0;
        if(listing!=null)
        {
            cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_sync'";
            if(cmd.ExecuteScalar()!=null)
            {
                validHistory=[];
                cmd.CommandText="SELECT type_id FROM history_sync WHERE region=$dest AND fetched>0 AND fetched<=$now AND expires>fetched AND (expires>$now OR $replay)";
                cmd.Parameters.AddWithValue("$now",DateTimeOffset.UtcNow.ToUnixTimeSeconds());
                cmd.Parameters.AddWithValue("$replay",old);
                using var history=cmd.ExecuteReader();
                while(history.Read())validHistory.Add(history.GetInt32(0));
            }
            else status+=" · 旧库成交历史时效未核验";
            if(old)status+=" · 回放允许过期成交历史";
        }
        cmd.CommandText = """
            SELECT type_id,SUM(volume*average)/NULLIF(SUM(volume),0),SUM(volume) FROM market_history
            WHERE region_id=$dest AND date BETWEEN date('now','-29 days') AND date('now') GROUP BY type_id
            """;
        using (var r = cmd.ExecuteReader())
            while (r.Read()) if (!r.IsDBNull(1))
            {
                int type=r.GetInt32(0);
                if(validHistory!=null && !validHistory.Contains(type))
                {
                    if(asks.ContainsKey(type) && bids.ContainsKey(type))skippedHistory++;
                    continue;
                }
                averages[type] = (decimal)r.GetDouble(1);
                monthly[r.GetInt32(0)] = r.GetInt64(2);
            }
        Deal? MatchAgain(Item item,Limits left,long after)
        {
            decimal avg=averages.GetValueOrDefault(item.Id);
            long volume=monthly.GetValueOrDefault(item.Id);
            var result=listing==null?Trade.Match(item,asks[item.Id],bids[item.Id],left,avg,after,token):
                listing.Estimate(item,asks[item.Id],bids[item.Id][0].Price,left,avg,volume);
            if(result==null || result.Net<left.MinNet || result.Roi<left.MinRoi/100m || result.Density<left.MinDensity)return null;
            return volume>0?result with {Daily=volume/30m}:result;
        }
        List<Deal> deals = [];
        foreach (var item in items)
        {
            token.ThrowIfCancellationRequested();
            if (asks.ContainsKey(item.Id) && bids.ContainsKey(item.Id) && MatchAgain(item,limits,strategy==4?0:-1) is Deal deal)
                deals.Add(deal);
        }
        if(strategy!=0)
        {
            var load=strategy==4 ? Trade.Marginal(deals,limits,MatchAgain,token) :
                Trade.Load(deals,limits,strategy,(item,left)=>MatchAgain(item,left,-1),token);

            if(DateTimeOffset.UtcNow.ToUnixTimeSeconds()-stamps.Values.Min()>900)
                return new([],status+" · 计算期间报价已过期，请同步");
            return new(load,$"{status} · 整单投入 {load.Sum(d=>d.Cost):N2} ISK · 货舱 {load.Sum(d=>d.Space):N2} m³ · 预计净利润 {load.Sum(d=>d.Net):N2} ISK");
        }
        if(listing!=null)
        {
            int covered=monthly.Count(x=>x.Value>=30 && asks.ContainsKey(x.Key) && bids.ContainsKey(x.Key));
            status+=$" · 挂单估算 · 双站有报价且日均量达标 {covered:N0} 种";
            if(skippedHistory>0)status+=$" · 已排除成交历史过期或时间异常 {skippedHistory:N0} 种";
            if(covered==0 || skippedHistory>0)status+=" · 请选品并点击星域成交更新";
        }
        return new(deals.OrderByDescending(d=>d.Net).ToList(),status);
    }
}

