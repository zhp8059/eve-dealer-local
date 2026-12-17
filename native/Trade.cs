namespace Dealer;

internal record Item(int Id, string Name, string English, string Group, decimal Size)
{
    public bool Matches(string q) => q.Length == 0 || Id.ToString() == q ||
        Name.Contains(q, StringComparison.OrdinalIgnoreCase) ||
        English.Contains(q, StringComparison.OrdinalIgnoreCase) ||
        Group.Contains(q, StringComparison.OrdinalIgnoreCase);
    [System.Text.Json.Serialization.JsonIgnore]
    public System.Windows.Media.ImageSource? Icon => Icons.Get(Id);
}

internal readonly record struct Order(decimal Price, long Qty, long Minimum = 1);
internal record Limits(decimal Cash, decimal Cargo, decimal Tax, decimal Slip, decimal Freight)
{
    public void Check()
    {
        if (Cash <= 0 || Cargo <= 0 || Freight < 0 || Tax is < 0 or >= 100 || Slip is < 0 or >= 100)
            throw new ArgumentException("资金及货舱必须大于零，运费不能为负，税率和滑点应在 0 至 100% 之间。");
    }
}

internal record Deal(Item Item, long Qty, decimal Ask, decimal Bid, decimal Cost, decimal Net, string Note)
{
    public System.Windows.Media.ImageSource? Icon => Item.Icon;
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

    // Both books arrive in execution order. Roll back the whole bid if its minimum cannot be met.
    public static Deal? Match(Item item, List<Order> asks, List<Order> bids, Limits p, decimal avg)
    {
        if (item.Size <= 0 || asks.Count == 0) return null;
        decimal room = decimal.Floor(p.Cargo / item.Size), slip = p.Slip / 100;
        decimal cost = 0, net = 0, purchases = 0, sales = 0;
        long qty = 0, left = asks[0].Qty;
        int i = 0;
        foreach (var bid in bids)
        {
            var before = (i, left, qty, cost, net, purchases, sales);
            long need = bid.Qty;
            while (need > 0 && room > qty && i < asks.Count)
            {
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
            }
            if (qty - before.qty < Math.Min(bid.Qty, bid.Minimum))
                (i, left, qty, cost, net, purchases, sales) = before;
            if (room <= qty || i == asks.Count) break;
        }
        if (qty == 0 || avg > 0 && (sales / qty / avg is < 0.5m or > 2m)) return null;
        return new(item, qty, purchases / qty, sales / qty, cost, net, avg > 0 ? "" : "缺成交历史");
    }
}

