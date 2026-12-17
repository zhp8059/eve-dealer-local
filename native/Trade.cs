namespace Dealer;

internal record Item(int Id, string Name, string English, string Group, decimal Size)
{
    public int GroupId {get;init;}
    public int CategoryId {get;init;}
    public int Portion {get;init;}=1;
    public bool Matches(string q) => q.Length == 0 || Id.ToString() == q ||
        Name.Contains(q, StringComparison.OrdinalIgnoreCase) ||
        English.Contains(q, StringComparison.OrdinalIgnoreCase) ||
        Group.Contains(q, StringComparison.OrdinalIgnoreCase);
    [System.Text.Json.Serialization.JsonIgnore]
    public System.Windows.Media.ImageSource? Icon => Icons.Get(Id);
}

internal readonly record struct Order(decimal Price, long Qty, long Minimum = 1);
internal record Limits(decimal Cash, decimal Cargo, decimal Tax, decimal Slip, decimal Freight,
    decimal MinNet=0, decimal MinRoi=0, decimal MinDensity=0)
{
    public void Check()
    {
        if(MinNet<0 || MinRoi<0 || MinDensity<0)throw new ArgumentException("筛选下限不能为负。");
        if (Cash <= 0 || Cargo <= 0 || Freight < 0 || Tax is < 0 or >= 100 || Slip is < 0 or >= 100)
            throw new ArgumentException("资金及货舱必须大于零，运费不能为负，税率和滑点应在 0 至 100% 之间。");
    }
}

internal record ListingPlan(decimal Broker,int Days,decimal Share)
{
    internal void Check(Limits p)
    {
        if(Broker<0 || Broker+p.Tax>=100 || Days is <1 or >30 || Share is <=0 or >100)
            throw new ArgumentException("销售税与中介费合计须低于 100%，天数为 1 至 30，份额须大于 0 且不超过 100%。");
    }
    internal Deal? Estimate(Item item,List<Order> asks,decimal target,Limits limits,decimal average,long monthly)
    {
        if(monthly<30 || average<=0)return null;
        var max=(long)decimal.Floor((decimal)monthly*Days*Share/3000);
        if(max<1)return null;
        var result=Trade.Match(item,asks,[new Order(target,max)],limits with {Tax=limits.Tax+Broker},average);
        return result==null?null:result with {Note="挂单估算",SellDays=result.Qty*3000m/monthly/Share};
    }
}

internal record Deal(Item Item, long Qty, decimal Ask, decimal Bid, decimal Cost, decimal Net, string Note)
{
    public System.Windows.Media.ImageSource? Icon => Item.Icon;
    public decimal? SellDays {get; init;}
    public decimal? Daily {get; init;}
    public decimal Roi => Net / Cost;
    public decimal Space => Qty * Item.Size;
    public decimal Density => Net / Space;
}

internal static class Trade
{
    internal static List<Deal> Load(List<Deal> candidates,Limits remaining,int strategy,
        Func<Item,Limits,Deal?> quote,CancellationToken token)
    {
        List<Deal> load=[];
        foreach(var row in candidates.OrderByDescending(d=>strategy switch {2=>d.Density,3=>d.Roi,_=>d.Net}).ThenBy(d=>d.Item.Id))
        {
            token.ThrowIfCancellationRequested();
            if(remaining.Cash<=0 || remaining.Cargo<=0)break;
            if(quote(row.Item,remaining) is not Deal buy)continue;
            load.Add(buy);
            remaining=remaining with {Cash=remaining.Cash-buy.Cost,Cargo=remaining.Cargo-buy.Space};
        }
        return load;
    }

    internal static List<Deal> Marginal(IEnumerable<Deal> first,Limits remaining,
        Func<Item,Limits,long,Deal?> quote,CancellationToken token)
    {
        Dictionary<int,Deal> loaded=[];
        PriorityQueue<Deal,(decimal,int)> queue=new();
        foreach(var d in first)
        {
            token.ThrowIfCancellationRequested();
            queue.Enqueue(d,(-d.Density,d.Item.Id));
        }
        while(remaining.Cash>0 && remaining.Cargo>0 && queue.TryDequeue(out var row,out _))
        {
            token.ThrowIfCancellationRequested();
            int id=row.Item.Id;
            var prior=loaded.GetValueOrDefault(id);
            decimal cash=remaining.Cash+(prior?.Cost??0),room=remaining.Cargo+(prior?.Space??0);
            if(row.Cost<=cash && row.Space<=room)
            {
                loaded[id]=prior=row;
                remaining=remaining with {Cash=cash-row.Cost,Cargo=room-row.Space};
                if(remaining.Cash<=0 || remaining.Cargo<=0)break;
            }
            // Requote the entire prefix so partial fills still respect both order minimums.
            var next=quote(row.Item,remaining with {Cash=cash,Cargo=room},prior?.Qty??0);
            if(next==null || next.Qty<=(prior?.Qty??0) || next.Net<=(prior?.Net??0))continue;
            decimal gain=(next.Net-(prior?.Net??0))/(next.Space-(prior?.Space??0));
            queue.Enqueue(next,(-gain,id));
        }
        return loaded.Values.ToList();
    }

    // Both books arrive in execution order. Roll back the whole bid if its minimum cannot be met.
    public static Deal? Match(Item item, List<Order> asks, List<Order> bids, Limits p, decimal avg,long after=-1,CancellationToken token=default)
    {
        if (item.Size <= 0 || asks.Count == 0) return null;
        decimal room = decimal.Floor(p.Cargo / item.Size), slip = p.Slip / 100;
        decimal cost = 0, net = 0, purchases = 0, sales = 0;
        long qty = 0, left = asks[0].Qty;
        int i = 0;
        foreach (var bid in bids)
        {
            token.ThrowIfCancellationRequested();
            var before = (i, left, qty, cost, net, purchases, sales);
            long need = bid.Qty;
            while (need > 0 && room > qty && i < asks.Count)
            {
                token.ThrowIfCancellationRequested();
                var ask = asks[i];
                decimal unit = ask.Price * (1 + slip) + item.Size * p.Freight;
                decimal gain = bid.Price * (1 - slip) * (1 - p.Tax / 100) - unit;
                if (gain <= 0) break;
                long n = (long)Math.Min(Math.Min(need, left), Math.Min(room - qty, decimal.Floor((p.Cash - cost) / unit)));
                if (n < Math.Min(left, ask.Minimum)) break;
                qty += n;
                need -= n;
                cost += n * unit;
                net += n * gain;
                purchases += n * ask.Price;
                sales += n * bid.Price;
                left -= n;
                if (left == 0 && ++i < asks.Count) left = asks[i].Qty;
                if(after>=0 && qty>after && qty-before.qty>=Math.Min(bid.Qty,bid.Minimum) &&
                   net>=p.MinNet && (avg<=0 || sales/qty/avg is >=0.5m and <=2m))
                    return new(item,qty,purchases/qty,sales/qty,cost,net,avg>0?"":"缺成交历史");
            }
            if (qty - before.qty < Math.Min(bid.Qty, bid.Minimum))
                (i, left, qty, cost, net, purchases, sales) = before;
            if (room <= qty || i == asks.Count) break;
        }
        if (qty == 0 || avg > 0 && (sales / qty / avg is < 0.5m or > 2m)) return null;
        return new(item, qty, purchases / qty, sales / qty, cost, net, avg > 0 ? "" : "缺成交历史");
    }
}

