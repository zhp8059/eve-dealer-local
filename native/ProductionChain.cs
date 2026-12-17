using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record ComponentCost(string Name,int Blueprint,string Activity,long Needed,int Runs,long Output,decimal? Make,decimal? Buy)
{
    public long Extra=>Output-Needed;
}
internal record Chain(List<ComponentCost> Steps,List<Material> Purchases,decimal? Direct,string Source)
{
    internal decimal? Cost=>Appraisal.Total(Purchases.Select(m=>m.Value));
}

internal static partial class Materials
{
    internal static Chain Expand(string file,int blueprint,int runs,int me,decimal factor,bool reaction,Holding? instance,string? priceFile=null)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        bool independent=file==Sync.StaticFile || priceFile!=null;
        var prices=independent?PublicPrices.Read(priceFile??Sync.PriceFile):null;
        Batch Load(int id,int count,int efficiency,bool react,Holding? bp)=>
            Recipe(tx,file,id,count,efficiency,factor,react,bp,false,independent,prices);
        var root=Load(blueprint,runs,me,reaction,instance);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.CommandText="""
            SELECT product_type_id,blueprint_type_id,activity FROM (
                SELECT min(product_type_id) product_type_id,blueprint_type_id,activity
                FROM activity_products WHERE activity IN ('manufacturing','reaction')
                GROUP BY blueprint_type_id,activity
                HAVING count(*)=1 AND min(coalesce(probability,1))=1 AND min(quantity)>0
            ) GROUP BY product_type_id HAVING count(*)=1
            """;
        Dictionary<int,(int Id,bool Reaction)> recipes=[];
        using(var r=cmd.ExecuteReader())
            while(r.Read())recipes.Add(r.GetInt32(0),(r.GetInt32(1),r.GetString(2)=="reaction"));

        // Visit dependencies first, then accumulate all parents' demand before rounding runs.
        List<int> order=[];
        Dictionary<int,Batch> batches=[];
        HashSet<int> pending=[];
        void Visit(Material row)
        {
            int id=row.Id;
            if(!recipes.TryGetValue(id,out var recipe)||batches.ContainsKey(id))return;
            if(!pending.Add(id)||pending.Count>64)throw new InvalidOperationException(row.Name+" 配方循环或超过 64 层。");
            var batch=Load(recipe.Id,1,0,recipe.Reaction,null);
            foreach(var child in batch.Rows)Visit(child);
            pending.Remove(id);
            batches.Add(id,batch);
            order.Add(id);
        }
        foreach(var row in root.Rows)Visit(row);
        var need=root.Rows.ToDictionary(m=>m.Id);
        Dictionary<int,int> counts=[];
        for(int i=order.Count-1;i>=0;i--)
        {
            int id=order[i];
            var batch=batches[id];
            int count=checked((int)(1+(need[id].Needed-1)/batch.Output));
            counts[id]=count;
            foreach(var child in batch.Rows)
            {
                long n=Quantity(child.Base,count,0,factor,recipes[id].Reaction);
                need[child.Id]=child with {Needed=checked(n+(need.GetValueOrDefault(child.Id)?.Needed??0))};
            }
        }
        Dictionary<int,decimal?> unit=[];
        List<ComponentCost> steps=[];
        foreach(int id in order)
        {
            var batch=batches[id];
            var recipe=recipes[id];
            long output=checked(batch.Output*counts[id]);
            decimal? cost=Appraisal.Total(batch.Rows.Select(m=>
                unit.GetValueOrDefault(m.Id,m.Reference)*Quantity(m.Base,counts[id],0,factor,recipe.Reaction)));
            unit[id]=cost/output;
            steps.Add(new(need[id].Name,recipe.Id,recipe.Reaction?"反应":"制造",need[id].Needed,counts[id],output,unit[id],need[id].Reference));
        }
        return new(steps,need.Values.Where(m=>!batches.ContainsKey(m.Id)).OrderBy(m=>m.Id).ToList(),
            Appraisal.Total(root.Rows.Select(m=>m.Value)),root.Source);
    }
}

public partial class Shell
{
    internal Window ChainWindow(Window owner,Chain chain)
    {
        string Price(decimal? amount)=>amount?.ToString("N2")??"缺价";
        var panel=new DockPanel{Margin=new Thickness(12)};
        var win=new Window{Owner=owner,Content=panel,Title="多层自产与采购 · 材料成本模拟",Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1050,SystemParameters.WorkArea.Width),Height=Math.Min(630,SystemParameters.WorkArea.Height)};
        var note=new TextBlock{TextWrapping=TextWrapping.Wrap,Text=
            $"{chain.Source} · 直接采购 {Price(chain.Direct)} · 尽量自产 {Price(chain.Cost)} · 节省 {Price(chain.Direct-chain.Cost)} ISK\n"+
            "下级 ME 0，沿用设施材料倍率。仅展开唯一确定的单产物制造或反应配方，不检查下级蓝图和技能。未抵扣库存、未计安装及运输。\n"+
            "按实际产量分摊单价，整批支出不扣除余料价值。负节省表示自产更贵。"};
        DockPanel.SetDock(note,Dock.Top);
        panel.Children.Add(note);
        var copy=new Button{Content="复制底层采购清单",Padding=new Thickness(6)};
        DockPanel.SetDock(copy,Dock.Bottom);
        panel.Children.Add(copy);
        var area=new Grid();
        panel.Children.Add(area);
        DataGrid Section(string title,object[] rows,params (string,string,int,string?)[] columns)
        {
            var table=new DataGrid{ItemsSource=rows,IsReadOnly=true,AutoGenerateColumns=false,Background=Table.Background,
                Foreground=Table.Foreground,RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,
                HeadersVisibility=DataGridHeadersVisibility.Column,RowHeight=Table.RowHeight,
                ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
            foreach(var (label,key,width,format) in columns)
                table.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key){StringFormat=format,TargetNullValue="缺价"}});
            var group=new GroupBox{Header=title,Foreground=Foreground,Content=table};
            Grid.SetRow(group,area.RowDefinitions.Count);
            area.RowDefinitions.Add(new RowDefinition());
            area.Children.Add(group);
            return table;
        }
        Section(chain.Steps.Count==0?"无可展开的中间件":"中间件 · 默认按生产顺序",chain.Steps.ToArray(),
            ("名称","Name",190,null),("蓝图 ID","Blueprint",90,null),("活动","Activity",70,null),("需求","Needed",80,"N0"),
            ("流程","Runs",75,"N0"),("产量","Output",80,"N0"),("剩余","Extra",75,"N0"),("自产单价","Make",135,"N2"),("采购单价","Buy",135,"N2"));
        var cart=Section("底层采购 · 已合并相同材料",chain.Purchases.ToArray(),("材料","Name",250,null),("类型 ID","Id",100,null),
            ("数量","Needed",140,"N0"),("均价","Reference",150,"N2"),("金额 ISK","Value",180,"N2"));
        copy.Click+=(_,_)=>CopyShopping(cart,note);
        return win;
    }
}
