using System.IO;
using System.Text.Json;

namespace Dealer;

internal record PublicPrices(DateTimeOffset Fetched,DateTimeOffset RefreshAfter,Dictionary<int,decimal> Values)
{
    public string Note=>$"ESI 全服均价 · 采集于 {Fetched.LocalDateTime:yyyy-MM-dd HH:mm}"+
        (DateTimeOffset.UtcNow>=RefreshAfter?" · 缓存已过期":"");

    internal static PublicPrices? Read(string path)
    {
        if(!File.Exists(path))return null;
        try
        {
            using var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete);
            var data=JsonSerializer.Deserialize<PublicPrices>(stream);
            return data?.Values is {Count:>=1000} && data.Fetched<=DateTimeOffset.UtcNow &&
                data.RefreshAfter>=data.Fetched && data.Values.All(x=>x.Key>0 && x.Value>0)?data:null;
        }
        catch(Exception e) when(e is IOException or JsonException or UnauthorizedAccessException){return null;}
    }

    internal static PublicPrices Save(string path,JsonElement array,DateTimeOffset? expires,CancellationToken stop)
    {
        Dictionary<int,decimal> values=[];
        HashSet<int> ids=[];
        foreach(var row in array.EnumerateArray())
        {
            stop.ThrowIfCancellationRequested();
            int id=row.GetProperty("type_id").GetInt32();
            if(id<=0 || !ids.Add(id))throw new InvalidDataException("市场均价包含无效或重复的物品编号");
            if(row.TryGetProperty("average_price",out var value) && value.ValueKind!=JsonValueKind.Null)
            {
                decimal price=value.GetDecimal();
                if(price>0)values.Add(id,price);
            }
        }
        if(values.Count<1000)throw new InvalidDataException("均价记录不足，保留原缓存");
        stop.ThrowIfCancellationRequested();
        if(Read(path) is { } previous)
        {
            int retained=previous.Values.Keys.Count(values.ContainsKey);
            if(retained<previous.Values.Count*0.8m)
                throw new InvalidDataException($"新均价只覆盖旧报价 {retained:N0}/{previous.Values.Count:N0}，低于 80%，已保留原缓存。");
        }
        var now=DateTimeOffset.UtcNow;
        var next=now.AddHours(1);
        var data=new PublicPrices(now,expires>next?expires.Value:next,values);
        string tmp=path+"."+Path.GetRandomFileName();
        try
        {
            using(var stream=File.Create(tmp))JsonSerializer.Serialize(stream,data);
            stop.ThrowIfCancellationRequested();
            File.Move(tmp,path,true);
            return data;
        }
        finally{File.Delete(tmp);}
    }
}

internal sealed partial class Sync
{
    internal static string PriceFile=>Path.Combine(Root,"prices.json");

    internal async Task UpdatePrices()
    {
        var previous=PublicPrices.Read(PriceFile);
        if(previous!=null && previous.RefreshAfter>DateTimeOffset.UtcNow)return;
        report("同步 ESI 全服市场均价");
        using var response=await Get("https://esi.evetech.net/markets/prices/");
        using var deadline=CancellationTokenSource.CreateLinkedTokenSource(stop);
        deadline.CancelAfter(TimeSpan.FromSeconds(60));
        using var doc=await JsonDocument.ParseAsync(await response.Content.ReadAsStreamAsync(deadline.Token),cancellationToken:deadline.Token);
        PublicPrices.Save(PriceFile,doc.RootElement,response.Content.Headers.Expires,stop);
    }
}
