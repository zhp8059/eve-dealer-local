using System.IO;
using System.IO.Compression;
using System.Net.Http;
using System.Text.Json;
using Microsoft.Data.Sqlite;

namespace Dealer;

internal sealed partial class Sync(Action<string> report, CancellationToken stop)
{
    internal static readonly string Root = Path.Combine(AppContext.BaseDirectory,"data","csharp");
    internal static readonly string Market = Path.Combine(Root,"stations.db");
    internal static readonly string Catalog = Path.Combine(Root,"types.gz");
    static readonly HttpClient Client = new(){Timeout=TimeSpan.FromMinutes(5)};
    static readonly Dictionary<int,long> Stations = new(){
        [10000002]=60003760,[10000043]=60008494,[10000032]=60011866,
        [10000030]=60004588,[10000042]=60005686
    };

    internal static void Identify(HttpRequestMessage request)
    {
        request.Headers.UserAgent.ParseAdd("EVE-Dealer/0.9.69 (+https://github.com/zhp8059/eve-dealer-local)");
        if(request.RequestUri?.Host=="esi.evetech.net")request.Headers.Add("X-Compatibility-Date","2026-08-18");
    }

    async Task<HttpResponseMessage> Get(string url)
    {
        for(int attempt=0;;attempt++)
        {
            using var req = new HttpRequestMessage(HttpMethod.Get,url);
            Identify(req);
            var res = await Client.SendAsync(req,HttpCompletionOption.ResponseHeadersRead,stop);
            if(res.IsSuccessStatusCode) return res;
            using(res)
            {
                if(attempt>=2 || (int)res.StatusCode is not (429 or 502 or 503 or 504)) res.EnsureSuccessStatusCode();
                var delay = res.Headers.RetryAfter?.Delta ?? (res.Headers.RetryAfter?.Date-DateTimeOffset.UtcNow) ?? TimeSpan.FromSeconds(10);
                report($"服务繁忙，等待 {delay.TotalSeconds:N0} 秒");
                if(delay>TimeSpan.Zero) await Task.Delay(delay,stop);
            }
        }
    }

    internal Item[] Parse(string file)
    {
        using var zip=ZipFile.OpenRead(file);
        static string Label(JsonElement r,string lang) =>
            r.TryGetProperty("name",out var n) && n.TryGetProperty(lang,out var v) ? v.GetString()??"" : "";
        Dictionary<int,(string Name,int Category)> groups=[];
        List<Item> items=[];
        HashSet<int> ids=[];
        foreach(var name in new[]{"groups.jsonl","types.jsonl"})
        {
            using var reader=new StreamReader(zip.GetEntry(name)?.Open()??throw new InvalidDataException(name));
            int number=0;
            try
            {
                while(reader.ReadLine() is string line)
                {
                    number++;
                    stop.ThrowIfCancellationRequested();
                    using var doc=JsonDocument.Parse(line);
                    var r=doc.RootElement;
                    int id=r.GetProperty("_key").GetInt32();
                    string en=Label(r,"en"), zh=Label(r,"zh");
                    string title=zh!=""?zh:en!=""?en:id.ToString();
                    if(name=="groups.jsonl"){groups.Add(id,(title,r.GetProperty("categoryID").GetInt32()));continue;}
                    if(!ids.Add(id)) throw new InvalidDataException("物品重复");
                    decimal size=r.TryGetProperty("packagedVolume",out var p)?p.GetDecimal():0;
                    if(size<=0 && r.TryGetProperty("volume",out var v)) size=v.GetDecimal();
                    int group=r.GetProperty("groupID").GetInt32();
                    items.Add(new(id,title,en,groups[group].Name,size){GroupId=group,CategoryId=groups[group].Category,Portion=r.TryGetProperty("portionSize",out var portion)?portion.GetInt32():1});
                }
            }
            catch(JsonException ex)
            {
                throw new InvalidDataException($"SDE {name} 第 {number} 行 JSON 解析失败 · {ex.Message}",ex);
            }
        }
        if(items.Count<50000) throw new InvalidDataException("SDE 物品数量不足");
        return items.ToArray();
    }

    internal async Task<Item[]?> UpdateTypes()
    {
        report("检查 SDE 版本");
        const string root="https://developers.eveonline.com/static-data/";
        using var meta=await Get(root+"tranquility/latest.jsonl");
        long build=0;
        foreach(var line in (await meta.Content.ReadAsStringAsync(stop)).Split('\n',StringSplitOptions.RemoveEmptyEntries))
        {
            using var d=JsonDocument.Parse(line);
            if(d.RootElement.GetProperty("_key").GetString()=="sde") build=d.RootElement.GetProperty("buildNumber").GetInt64();
        }
        if(build<=0) throw new InvalidDataException("SDE 版本未知");
        if(File.Exists(StaticFile))
        {
            try
            {
                var cached=ReadStatic(StaticFile,build);
                if(cached.Length>=50000)return cached;
            }
            catch(Exception ex) when(ex is SqliteException or InvalidDataException or JsonException)
            { report("静态缓存异常，重新下载"); }
        }
        string tmp=Path.Combine(Root,Path.GetRandomFileName());
        try
        {
            using var timeout=CancellationTokenSource.CreateLinkedTokenSource(stop);
            timeout.CancelAfter(TimeSpan.FromMinutes(8));
            using var res=await Get(root+"eve-online-static-data-latest-jsonl.zip");
            await using(var output=File.Create(tmp))
            {
                var input=await res.Content.ReadAsStreamAsync(stop);
                byte[] buf=new byte[131072];
                long last=0;
                while(await input.ReadAsync(buf,timeout.Token) is int n && n>0)
                {
                    await output.WriteAsync(buf.AsMemory(0,n),stop);
                    if(output.Length-last>=1048576){last=output.Length;report($"下载 SDE  {last/1048576} MB");}
                }
            }
            return Import(tmp,StaticFile,build);
        }
        finally { File.Delete(tmp); }
    }

    internal record Row(int Type,bool Buy,double Price,long Qty,long Min);
    internal async Task Station(int region,string label,bool auto)
    {
        if(auto && File.Exists(Market))
        {
            using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=Market,Mode=SqliteOpenMode.ReadOnly,Pooling=false}.ToString());
            db.Open();
            using var q=db.CreateCommand();
            q.CommandText=$"""
                SELECT stamp FROM hub_sync WHERE region={region}
                AND orders=(SELECT count(*) FROM hub_orders WHERE region={region})
                AND EXISTS(SELECT 1 FROM hub_orders WHERE region={region} AND buy=1 AND qty>0)
                AND EXISTS(SELECT 1 FROM hub_orders WHERE region={region} AND buy=0 AND qty>0)
                """;
            if(q.ExecuteScalar() is long t && t>0 && DateTimeOffset.UtcNow.ToUnixTimeSeconds()-t is >=0 and <900) return;
        }
        long stamp=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        Dictionary<long,Row> rows=[];
        int pages=1,changes=0;
        HashSet<long> seen=[];
        async Task<(int count,JsonElement data)> Page(int page)
        {
            using var timeout=CancellationTokenSource.CreateLinkedTokenSource(stop);
            timeout.CancelAfter(TimeSpan.FromSeconds(90));
            using var res=await Get($"https://esi.evetech.net/markets/{region}/orders/?order_type=all&page={page}");
            int count=int.Parse(res.Headers.GetValues("X-Pages").Single());
            var data=await JsonSerializer.DeserializeAsync<JsonElement>(await res.Content.ReadAsStreamAsync(timeout.Token),cancellationToken:timeout.Token);
            return (count,data);
        }
        for(int start=1;start<=pages;start+=start==1?1:4)
        {
            var batch=await Task.WhenAll(Enumerable.Range(start,Math.Min(4,pages-start+1)).Select(Page));
            int page=start;
            foreach(var (count,data) in batch)
            {
                if(count<page || count>3000 || page>1 && count!=pages && (Math.Abs(count-pages)>Math.Max(2,pages/50)||++changes>6))
                    throw new InvalidDataException("分页变化过大，请重试");
                pages=count;
                int prior=seen.Count;
                foreach(var o in data.EnumerateArray())
                {
                    long id=o.GetProperty("order_id").GetInt64();
                    seen.Add(id);
                    if(o.GetProperty("location_id").GetInt64()!=Stations[region]) continue;
                    var row=new Row(o.GetProperty("type_id").GetInt32(),o.GetProperty("is_buy_order").GetBoolean(),
                        o.GetProperty("price").GetDouble(),o.GetProperty("volume_remain").GetInt64(),
                        o.TryGetProperty("min_volume",out var m)?Math.Max(1,m.GetInt64()):1);
                    if(row.Price<=0 || !double.IsFinite(row.Price)||row.Qty<0) throw new InvalidDataException("无效订单");
                    if(rows.TryGetValue(id,out var prev))
                    {
                        if(prev.Type!=row.Type||prev.Buy!=row.Buy) throw new InvalidDataException("订单冲突");
                        row=row with {Qty=Math.Min(row.Qty,prev.Qty),Price=row.Buy?Math.Min(row.Price,prev.Price):Math.Max(row.Price,prev.Price)};
                    }
                    rows[id]=row;
                }
                if(seen.Count==prior) throw new InvalidDataException("空页或重复页");
                report($"{label}  {page}/{pages} 页   {100*page/pages}%");
                page++;
            }
        }
        Save(Market,region,stamp,pages,rows);
    }

    internal void Save(string file,int region,long stamp,int pages,Dictionary<long,Row> rows)
    {
        using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString());
        db.Open();
        using var tx=db.BeginTransaction();
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText=$"""
            CREATE TABLE IF NOT EXISTS hub_orders(region INTEGER,type_id INTEGER,buy INTEGER,price REAL,qty INTEGER,minimum INTEGER,order_id INTEGER,PRIMARY KEY(region,order_id)) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS side ON hub_orders(region,buy,type_id,price);
            CREATE TABLE IF NOT EXISTS hub_sync(region INTEGER PRIMARY KEY,stamp INTEGER,pages INTEGER,orders INTEGER);
            CREATE TABLE IF NOT EXISTS market_history(region_id INTEGER,type_id INTEGER,date TEXT,volume INTEGER,average REAL);
            SELECT stamp FROM hub_sync WHERE region={region};
            """;
        if(cmd.ExecuteScalar() is long prior && prior>stamp && prior<=DateTimeOffset.UtcNow.ToUnixTimeSeconds())
            throw new InvalidDataException("已有更新的市场快照，已忽略较早启动的同步。");
        if(Stations.ContainsKey(region) &&
            (!rows.Values.Any(r=>r.Buy && r.Qty>0) || !rows.Values.Any(r=>!r.Buy && r.Qty>0)))
            throw new InvalidDataException("贸易中心缺少有效买单或卖单，已停止写入。");
        cmd.CommandText=$"DELETE FROM hub_orders WHERE region={region}";
        cmd.ExecuteNonQuery();
        cmd.CommandText=$"INSERT INTO hub_orders VALUES({region},$t,$b,$p,$q,$m,$id)";
        foreach(var key in new[]{"$t","$b","$p","$q","$m","$id"}) cmd.Parameters.AddWithValue(key,0);
        int total=0;
        foreach(var (id,r) in rows)
        {
            stop.ThrowIfCancellationRequested();
            if(r.Qty==0) continue;
            var v=cmd.Parameters;
            v[0].Value=r.Type; v[1].Value=r.Buy; v[2].Value=r.Price;
            v[3].Value=r.Qty; v[4].Value=r.Min; v[5].Value=id;
            cmd.ExecuteNonQuery();
            total++;
        }
        if(total==0) throw new InvalidDataException("没有有效订单");
        cmd.Parameters.Clear();
        cmd.CommandText=$"INSERT OR REPLACE INTO hub_sync VALUES({region},{stamp},{pages},{total})";
        cmd.ExecuteNonQuery();
        stop.ThrowIfCancellationRequested();
        tx.Commit();
    }
}
