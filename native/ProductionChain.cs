using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record ComponentCost(string Name,int Blueprint,string Activity,long Needed,int Runs,long Output,decimal? Buy,
    int Product,List<Material> Inputs,decimal Fee=0,decimal? Make=null)
{
    public long Extra=>Output-Needed;
}
internal record Chain(List<ComponentCost> Steps,List<Material> Purchases,decimal? Direct,string Source)
{
    internal IEnumerable<(Material Input,string Source)> Dependencies(ComponentCost job)
    {
        var producers=Steps.ToDictionary(s=>s.Product);
        foreach(var input in job.Inputs)
            yield return (input,producers.TryGetValue(input.Id,out var previous)
                ?$"{previous.Activity} · 蓝图 {previous.Blueprint}":"采购");
    }

    internal decimal Installation=>Steps.Sum(s=>s.Fee);
    internal decimal? Cost=>Appraisal.Total(Purchases.Select(m=>m.Value))+Installation;

    internal Chain Reprice(int? product=null,decimal fee=0)
    {
        if(fee<0)throw new ArgumentException("安装费不能为负。");
        Dictionary<int,decimal?> unit=[];
        List<ComponentCost> updated=[];
        foreach(var step in Steps)
        {
            decimal installation=step.Product==product?fee:step.Fee;
            decimal? subtotal=Appraisal.Total(step.Inputs.Select(m=>unit.GetValueOrDefault(m.Id,m.Reference)*m.Needed));
            unit[step.Product]=(subtotal+installation)/step.Output;
            updated.Add(step with {Fee=installation,Make=unit[step.Product]});
        }
        return this with {Steps=updated};
    }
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
        List<ComponentCost> steps=[];
        foreach(int id in order)
        {
            var batch=batches[id];
            var recipe=recipes[id];
            long output=checked(batch.Output*counts[id]);
            var inputs=batch.Rows.Select(m=>m with {Needed=Quantity(m.Base,counts[id],0,factor,recipe.Reaction)}).ToList();
            steps.Add(new(need[id].Name,recipe.Id,recipe.Reaction?"反应":"制造",need[id].Needed,counts[id],output,need[id].Reference,id,inputs));
        }
        return new Chain(steps,need.Values.Where(m=>!batches.ContainsKey(m.Id)).OrderBy(m=>m.Id).ToList(),
            Appraisal.Total(root.Rows.Select(m=>m.Value)),root.Source).Reprice();
    }
}

public partial class Shell
{
    internal Window ChainWindow(Window owner,Chain chain,decimal installation=0,decimal freight=0)
    {
        string Price(decimal? amount)=>amount?.ToString("N2")??"缺价";
        var panel=new DockPanel{Margin=new Thickness(12)};
        var win=new Window{Owner=owner,Content=panel,Title="多层自产与采购 · 整批成本模拟",Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1050,SystemParameters.WorkArea.Width),Height=Math.Min(630,SystemParameters.WorkArea.Height)};
        string Summary(Chain plan)
        {
            decimal common=installation+freight;
            return $"{plan.Source} · 直接采购 {Price(plan.Direct+common)} · 尽量自产 {Price(plan.Cost+common)} · 节省 {Price(plan.Direct-plan.Cost)} ISK\n"+
                $"两方案均含成品安装 {Price(installation)}、运费 {Price(freight)}，自产另含下级安装 {Price(plan.Installation)}。余料不抵现。\n"+
                "下级 ME 0，沿用设施材料倍率。仅展开唯一确定的单产物配方，未核对下级蓝图、技能或库存。";
        }
        var note=new TextBlock{TextWrapping=TextWrapping.Wrap,Text=Summary(chain)};
        DockPanel.SetDock(note,Dock.Top);
        panel.Children.Add(note);
        var copy=new Button{Content="复制底层采购清单",Padding=new Thickness(6)};
        DockPanel.SetDock(copy,Dock.Bottom);
        panel.Children.Add(copy);
        var bar=new WrapPanel{Visibility=chain.Steps.Count==0?Visibility.Collapsed:Visibility.Visible};
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        var label=new TextBlock{Text="选择中间件填写整单安装费（默认 0）",VerticalAlignment=VerticalAlignment.Center};
        var amount=new TextBox{Width=125,Padding=new Thickness(4),IsEnabled=false};
        var apply=new Button{Content="应用安装费",IsEnabled=false,Padding=new Thickness(5)};
        bar.Children.Add(label);
        bar.Children.Add(amount);
        bar.Children.Add(apply);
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
        var steps=Section(chain.Steps.Count==0?"无可展开的中间件":"中间件 · 默认按生产顺序",chain.Steps.ToArray(),
            ("名称","Name",190,null),("整单安装费","Fee",125,"N2"),("蓝图 ID","Blueprint",90,null),("活动","Activity",70,null),("需求","Needed",80,"N0"),
            ("流程","Runs",75,"N0"),("产量","Output",80,"N0"),("剩余","Extra",75,"N0"),("自产单价","Make",135,"N2"),("采购单价","Buy",135,"N2"));
        steps.SelectionMode=DataGridSelectionMode.Single;
        steps.SelectionChanged+=(_,_)=>{
            var selected=steps.SelectedItem as ComponentCost;
            amount.IsEnabled=apply.IsEnabled=selected!=null;
            label.Text=selected==null?"选择中间件填写整单安装费（默认 0）":$"蓝图 {selected.Blueprint} · {selected.Runs} 流程安装费合计 ISK ";
            amount.Text=selected?.Fee.ToString(CultureInfo.InvariantCulture)??"";
        };
        apply.Click+=(_,_)=>{
            if(steps.SelectedItem is not ComponentCost row)return;
            if(!decimal.TryParse(amount.Text.Trim(),NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var fee)||fee<0)
            {MessageBox.Show(win,"请输入非负安装费，小数使用英文句点。");return;}
            try
            {
                var next=chain.Reprice(row.Product,fee);
                note.Text=Summary(next);
                chain=next;
                steps.ItemsSource=chain.Steps;
                steps.SelectedItem=chain.Steps.Single(x=>x.Product==row.Product);
            }
            catch(OverflowException){MessageBox.Show(win,"金额过大，请检查安装费。");}
        };
        var cart=Section("底层采购 · 已合并相同材料",chain.Purchases.ToArray(),("材料","Name",250,null),("类型 ID","Id",100,null),
            ("数量","Needed",140,"N0"),("均价","Reference",150,"N2"),("金额 ISK","Value",180,"N2"));
        var dependencies=new CheckBox{Content="查看直接依赖",Foreground=Foreground,IsEnabled=false,
            Margin=new Thickness(8,0,0,0),VerticalAlignment=VerticalAlignment.Center};
        bar.Children.Add(dependencies);
        var group=(GroupBox)area.Children[1];
        var originalTitle=group.Header;
        var inputs=new DataGridTextColumn{Header="来源",Binding=new Binding("Source"),Width=185,Visibility=Visibility.Collapsed};
        cart.Columns.Insert(1,inputs);
        void RefreshInputs()
        {
            dependencies.IsEnabled=steps.SelectedItem!=null || dependencies.IsChecked==true;
            bool active=dependencies.IsChecked==true;
            copy.IsEnabled=!active;
            inputs.Visibility=active?Visibility.Visible:Visibility.Collapsed;
            cart.Columns[^1].Visibility=cart.Columns[^2].Visibility=active?Visibility.Collapsed:Visibility.Visible;
            group.Header=originalTitle;
            if(!active){cart.ItemsSource=chain.Purchases;return;}
            cart.ItemsSource=null;
            group.Header="请选择中间件";
            if(steps.SelectedItem is not ComponentCost job)return;
            group.Header=$"直接依赖 · 蓝图 {job.Blueprint} · 本工单用量";
            cart.ItemsSource=chain.Dependencies(job).Select(x=>new {x.Input.Name,x.Input.Id,x.Input.Needed,x.Source}).ToArray();
        }
        dependencies.Click+=(_,_)=>RefreshInputs();
        steps.SelectionChanged+=(_,_)=>RefreshInputs();
        copy.Click+=(_,_)=>CopyShopping(cart,note);
        return win;
    }
}
